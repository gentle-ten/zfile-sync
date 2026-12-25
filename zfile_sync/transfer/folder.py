"""把普通文件夹打包为 zip，经 ZFile 上传并按远端内容覆盖接收。"""

import json
import os
import re
import shutil
import stat
import sys
from itertools import chain
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory, mkdtemp
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from zfile_sync.core.checksum import sha256_file
from zfile_sync.core.errors import SyncError
from zfile_sync.core.paths import device_id_path, mac_credentials_dir
from zfile_sync.core.projects import check_folder_names, validate_project
from zfile_sync.transfer.common import (
    check_sender, download_verified, find_file, local_device_id, publish_manifest, write_manifest,
)


MANIFEST_FORMAT = "zfile-folder-sync-v1"
# 校验说明只包含元数据，限制大小避免把异常响应当成说明文件。
MANIFEST_LIMIT = 64 * 1024


def human_size(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if unit == "GB" or value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


def archive_names(project):
    name = f"{project}.zip"
    return name, f"{name}.json"


def _raise_walk_error(error):
    # os.walk 默认跳过无法读取的子目录，不能把漏传的文件夹报告为完整同步。
    raise error


def _is_link(path):
    """Windows 目录联接和符号链接都可能把读写引到所选目录外。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or (
        os.name == "nt" and info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    )


def _check_private_paths(directory):
    """普通文件夹不能上传或覆盖本机凭据和设备标识。"""
    root = directory.resolve()
    # 选择配置目录或其上级时，不能上传本机密码，也不能让远端包覆盖它们。
    if sys.platform == "darwin":
        # macOS 常用卷不区分大小写，resolve() 仍可能保留用户输入的大小写。
        private = Path(str(mac_credentials_dir().resolve()).casefold())
        root = Path(str(root).casefold())
        if private.is_relative_to(root) or root.is_relative_to(private):
            raise SyncError("所选文件夹与本机凭据目录重叠，请选择其他文件夹。")
    elif device_id_path().resolve().is_relative_to(root):
        # Mac 的标识与 private 目录同级，已由上面的重叠检查保护。
        raise SyncError("所选文件夹包含本机设备标识路径，请选择其他文件夹。")


def check_folder_tree(directory):
    """在后台排查嵌套仓库，不进入链接指向的其他目录。"""
    directory = Path(directory)
    check_folder_names(directory.parts)
    try:
        _check_private_paths(directory)
        for root, dirnames, filenames in os.walk(directory, onerror=_raise_walk_error):
            check_folder_names(chain(dirnames, filenames))
            if os.name == "nt":
                dirnames[:] = [name for name in dirnames if not _is_link(Path(root) / name)]
    except OSError:
        raise SyncError("无法完整检查所选文件夹，请检查目录读取权限后重试。") from None


def create_archive(directory, path):
    """按相对路径打包普通文件与空目录，不跟随符号链接，避免读到文件夹外内容。"""
    count = total = 0
    try:
        directory = Path(directory)
        if _is_link(directory):
            raise SyncError("上传目录是链接，请核对本地文件夹后重新添加项目。")
        directory = directory.resolve()
        check_folder_names(directory.parts)
        _check_private_paths(directory)
        archive_path = Path(path).resolve()
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            for root, dirnames, filenames in os.walk(directory, onerror=_raise_walk_error):
                root_path = Path(root)
                # 预检和实际打包之间也可能新建仓库。
                check_folder_names(chain(dirnames, filenames))
                dirnames[:] = sorted(name for name in dirnames if not _is_link(root_path / name))
                for dirname in dirnames:
                    entry = root_path / dirname
                    archive.write(entry, entry.relative_to(directory).as_posix())
                for filename in sorted(filenames):
                    entry = root_path / filename
                    # 如果所选目录包含系统临时目录，不能把正在写入的包也打包进去。
                    if entry == archive_path or not stat.S_ISREG(entry.lstat().st_mode):
                        continue
                    archive.write(entry, entry.relative_to(directory).as_posix())
                    count += 1
                    total += entry.stat().st_size
    except OSError as error:
        raise SyncError(f"读取文件夹内容失败：{error.filename or directory}。请检查文件权限后重试。") from None
    if count == 0:
        raise SyncError("所选文件夹中没有可上传的普通文件。")
    return count, total


def read_manifest(zfile, item, path, project):
    """校验说明由发送端最后上传，项目、来源和摘要必须与当前操作一致。"""
    size = item.get("size")
    if type(size) is not int or not 0 < size <= MANIFEST_LIMIT:
        raise SyncError("同步校验说明大小无效，请在发送端重新上传。")
    zfile.download(item, path)
    if path.stat().st_size != size:
        raise SyncError("同步校验说明下载不完整，请重新拉取。")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SyncError("同步校验说明无法读取，请等待上传完成后重试。") from None
    if (
        not isinstance(manifest, dict) or manifest.get("format") != MANIFEST_FORMAT
        or manifest.get("project") != project
        or manifest.get("side") not in ("mac", "windows")
        or type(manifest.get("size")) is not int or manifest["size"] <= 0
        or type(manifest.get("files")) is not int or manifest["files"] <= 0
        or not isinstance(manifest.get("sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", manifest["sha256"])
    ):
        raise SyncError("同步校验说明格式或项目不匹配，请在发送端重新上传。")
    return manifest


def upload(zfile, path, project, side, *, directory=None, progress=print):
    validate_project(project)
    directory = Path(directory) if directory is not None else None
    if directory is None or not directory.is_dir():
        raise SyncError("本地文件夹不存在，请核对项目目录后重试。")
    # 先验证目录访问，避免缺少目录密码时先花时间打包整个文件夹。
    progress("正在检查共享目录访问…")
    zfile.list_files()
    progress("正在打包文件夹内容…")
    count, total = create_archive(directory, path)
    name, manifest_name = archive_names(project)
    manifest_path = path.with_name("sync-manifest.json")
    manifest = {
        "format": MANIFEST_FORMAT, "project": project, "side": side, "device_id": local_device_id(),
        "size": path.stat().st_size, "sha256": sha256_file(path), "files": count,
    }
    manifest_size = write_manifest(manifest_path, manifest)
    progress(f"正在上传 {count} 个文件（{human_size(total)}）…")
    publish_manifest(
        zfile, path, name, manifest_path, manifest_name, manifest, manifest_size,
        project, read_manifest, progress,
    )
    progress(f"已上传 {count} 个文件（{human_size(total)}），文件名 {name}。")


def _check_member(name):
    """检查 ZIP 原始名称，拒绝越界路径和解压时会被改名的条目。"""
    parts = name.removesuffix("/").split("/")
    check_folder_names(parts)
    if "\x00" in name or "\\" in name or any(
        part in ("", ".", "..") or re.match(r"^[A-Za-z]:", part) for part in parts
    ):
        raise SyncError(f"文件夹包包含可疑路径「{name}」，已停止拉取，本地文件未改动。")
    if os.name == "nt":
        for part in parts:
            if hasattr(os.path, "isreserved"):
                invalid = os.path.isreserved(part)
            else:
                invalid = (
                    re.search(r'[<>:"|?*\x00-\x1f]', part) or part.endswith((" ", "."))
                    or PureWindowsPath(part).is_reserved()
                )
            if invalid:
                raise SyncError(f"Windows 无法保留文件名「{name}」。请在发送端改名后重新上传。")


def _restore_modes(entries, staging):
    if os.name == "nt":
        return
    for info in entries:
        mode = info.external_attr >> 16
        # 临时目录必须保持可遍历、可移出文件，不能提前套用发送端只读目录的权限。
        if info.is_dir() or info.create_system != 3 or not mode:
            continue
        target = staging / info.filename
        try:
            os.chmod(target, mode & 0o777)
        except OSError:
            pass


def _check_conflicts(staging, directory, file_count):
    """先确认没有文件与文件夹互相冲突，避免覆盖到一半才失败。"""
    extracted = 0
    for root, dirnames, filenames in os.walk(staging, onerror=_raise_walk_error):
        target_root = directory / Path(root).relative_to(staging)
        extracted += len(filenames)
        folders = set(dirnames)
        writable = not target_root.exists() or os.access(target_root, os.W_OK)
        for name in chain(dirnames, filenames):
            target = target_root / name
            if _is_link(target):
                raise SyncError(f"本地「{target}」是链接，与远端内容冲突。请先处理后再拉取；本次未覆盖任何文件。")
            exists = target.exists()
            wants_directory = name in folders
            if exists and target.is_dir() != wants_directory:
                local = "文件夹" if not wants_directory else "文件"
                remote = "文件夹" if wants_directory else "文件"
                raise SyncError(f"本地「{target.name}」是{local}，远端是{remote}。请先处理后再拉取；本次未覆盖任何文件。")
            if exists and wants_directory:
                continue
            # 提前发现已知的只读冲突。POSIX 替换文件需要父目录可写，Windows 还要检查文件属性。
            if not writable:
                raise SyncError(f"无法写入「{target_root}」。请检查目录权限后再拉取，本次未覆盖任何文件。")
            if os.name == "nt" and exists and not os.access(target, os.W_OK):
                raise SyncError(f"「{target.name}」是只读文件。请检查文件权限后再拉取，本次未覆盖任何文件。")
    # 在大小写不敏感的磁盘上，两个 ZIP 条目可能解压成同一个文件。
    if extracted != file_count:
        raise SyncError("解压后的文件数不符。请检查重名或仅大小写不同的文件后重新上传，本地文件未改动。")


def _merge(staging, directory):
    """逐项替换同名文件；本地多出的文件保留，不做删除。"""
    added = replaced = 0
    for root, dirnames, filenames in os.walk(staging, onerror=_raise_walk_error):
        relative = Path(root).relative_to(staging)
        target_root = directory / relative
        target_root.mkdir(parents=True, exist_ok=True)
        for name in dirnames:
            (target_root / name).mkdir(exist_ok=True)
        for name in sorted(filenames):
            source = Path(root) / name
            target = target_root / name
            if target.exists():
                replaced += 1
            else:
                added += 1
            try:
                os.replace(source, target)
            except OSError as error:
                raise SyncError(
                    f"写入「{target}」失败：{error.strerror or error}。请检查文件是否被占用后重试。"
                ) from None
    return added, replaced


def extract_archive(archive, directory, *, expected_files=None):
    """解压到目标同级的临时目录并校验，再覆盖本地同名文件。"""
    directory = Path(directory)
    if _is_link(directory):
        raise SyncError("接收目录是链接，请核对本地文件夹后重新添加项目。")
    if directory.exists() and not directory.is_dir():
        raise SyncError(f"本地「{directory}」不是文件夹，无法接收内容。")
    # 下载期间本地目录可能已经变化，覆盖前复核，旧版上传的包也要逐项检查。
    if directory.exists():
        check_folder_tree(directory)
    else:
        _check_private_paths(directory)
    directory.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(mkdtemp(prefix=".zfile-folder-sync-", dir=directory.parent))
    try:
        try:
            with ZipFile(archive) as source:
                entries = source.infolist()
                for info in entries:
                    _check_member(info.orig_filename)
                file_count = sum(not info.is_dir() for info in entries)
                if not file_count or (expected_files is not None and file_count != expected_files):
                    raise SyncError("文件夹包为空或文件数与校验说明不符，请在发送端重新上传。")
                source.extractall(staging)
        except BadZipFile:
            raise SyncError("文件夹包无法解压，可能没有完整上传。请让发送端重新上传后再拉取。") from None
        _check_conflicts(staging, directory, file_count)
        _restore_modes(entries, staging)
        return _merge(staging, directory)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def receive(zfile, path, project, side, *, directory=None, progress=print):
    validate_project(project)
    directory = Path(directory) if directory is not None else None
    if directory is None:
        raise SyncError("请先选择用于接收内容的本地文件夹。")
    progress("正在查找另一台电脑上传的文件夹包…")
    files = zfile.list_files()
    name, manifest_name = archive_names(project)
    manifest_item = find_file(files, manifest_name)
    item = find_file(files, name)
    if manifest_item is None:
        if item is not None:
            raise SyncError("共享包缺少校验说明，请等待发送端上传完成或重新上传。")
        if find_file(files, f"{project}.bundle") is not None:
            raise SyncError(f"找到 Git 包「{project}.bundle」，未找到「{name}」。请核对两端项目类型。")
        raise SyncError(
            f"共享目录中未找到「{name}」和「{manifest_name}」。请核对同步名称、共享目录和发送端上传结果。"
        )
    manifest_path = path.with_name("sync-manifest.json")
    manifest = read_manifest(zfile, manifest_item, manifest_path, project)
    check_sender(manifest, side)
    if item is None or item.get("size") != manifest["size"]:
        raise SyncError("共享包尚未发布完整，请等待发送端上传完成后重试。")
    progress(f"正在下载 {name}（{human_size(manifest['size'])}）。")
    download_verified(
        zfile, item, path, manifest["sha256"], manifest, manifest_name, manifest_path, project, read_manifest,
        hash_error="文件夹包校验失败。请确认对端上传已完成，再重新拉取。",
        changed_error="同步包在下载期间已更新，请重新拉取；本地文件未改动。",
    )
    progress(f"正在解压并覆盖 {manifest['files']} 个文件…")
    added, replaced = extract_archive(path, directory, expected_files=manifest["files"])
    progress(f"已拉取 {manifest['files']} 个文件：新增 {added} 个，覆盖 {replaced} 个；本地其他文件保留。")


def transfer(action, zfile, project, side, *, directory, progress=print):
    """临时包仅供单次传输使用，成功或失败后都由临时目录清理。"""
    with TemporaryDirectory(prefix="zfile-folder-sync-") as temp:
        path = Path(temp) / "sync.zip"
        action(zfile, path, project, side, directory=directory, progress=progress)
