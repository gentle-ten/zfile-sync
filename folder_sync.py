"""把普通文件夹打包为 zip，经 ZFile 上传并按远端内容覆盖接收。"""

import json
import os
import re
import shutil
import stat
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from bundle_git import SyncError
from sync_bundle import sha256_file, validate_project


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


def _member_name(path, directory):
    return path.relative_to(directory).as_posix()


def create_archive(directory, path):
    """按相对路径打包普通文件与空目录，不跟随符号链接，避免读到文件夹外内容。"""
    count = total = 0
    try:
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            for root, dirnames, filenames in os.walk(directory):
                root_path = Path(root)
                dirnames[:] = sorted(name for name in dirnames if not (root_path / name).is_symlink())
                for dirname in dirnames:
                    archive.write(root_path / dirname, _member_name(root_path / dirname, directory))
                for filename in sorted(filenames):
                    entry = root_path / filename
                    # 设备、管道和符号链接不作为文件内容传输。
                    if entry.is_symlink() or not entry.is_file():
                        continue
                    archive.write(entry, _member_name(entry, directory))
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
        or type(manifest.get("files")) is not int or manifest["files"] < 0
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
        "format": MANIFEST_FORMAT, "project": project, "side": side,
        "size": path.stat().st_size, "sha256": sha256_file(path), "files": count,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_size = manifest_path.stat().st_size
    progress(f"正在上传 {count} 个文件（{human_size(total)}）…")
    zfile.upload(path, name)
    # 数据先传完，再发布对应摘要；中断或并发覆盖时，拉取校验会拒绝不一致的文件。
    zfile.upload(manifest_path, manifest_name)
    # 远端目录实际可见且大小一致后才报告完成，防止误把空响应当成上传成功。
    progress("正在确认远端文件…")
    files = zfile.list_files()
    uploaded = next((item for item in files if item.get("name") == name), None)
    published = next((item for item in files if item.get("name") == manifest_name), None)
    if (
        uploaded is None or uploaded.get("size") != manifest["size"]
        or published is None or published.get("size") != manifest_size
    ):
        raise SyncError("文件已发送，但远端目录尚未确认文件和大小。请刷新 ZFile 目录核对后再操作。")
    if read_manifest(zfile, published, manifest_path, project) != manifest:
        raise SyncError("远端同步包已被其他上传更新，请重新核对后操作。")
    progress(f"已上传 {count} 个文件（{human_size(total)}），文件名 {name}。")


def _check_member(name):
    """拒绝绝对路径、盘符和 .. 片段，防止解压写到目标文件夹之外。"""
    parts = name.split("/")
    if (
        not name or name.startswith("/") or "\\" in name or re.match(r"^[A-Za-z]:", name)
        or any(part in ("", "..") for part in parts[:-1])
        or parts[-1] == ".."
    ):
        raise SyncError(f"文件夹包包含可疑路径「{name}」，已停止拉取，本地文件未改动。")


def _restore_modes(entries, staging):
    if os.name == "nt":
        return
    for info in entries:
        mode = info.external_attr >> 16
        if info.create_system != 3 or not mode:
            continue
        target = staging.joinpath(*info.filename.rstrip("/").split("/"))
        try:
            os.chmod(target, stat.S_IMODE(mode))
        except OSError:
            pass


def _check_conflicts(staging, directory):
    """先确认没有文件与文件夹互相冲突，避免覆盖到一半才失败。"""
    for root, dirnames, filenames in os.walk(staging):
        relative = Path(root).relative_to(staging)
        for name in dirnames + filenames:
            target = directory / relative / name
            wants_directory = name in dirnames
            if target.is_symlink():
                raise SyncError(f"本地「{target}」是链接，与远端内容冲突。请先处理后再拉取；本次未覆盖任何文件。")
            if target.exists() and target.is_dir() != wants_directory:
                local = "文件夹" if target.is_dir() else "文件"
                remote = "文件夹" if wants_directory else "文件"
                raise SyncError(f"本地「{target.name}」是{local}，远端是{remote}。请先处理后再拉取；本次未覆盖任何文件。")


def _merge(staging, directory):
    """逐项替换同名文件；本地多出的文件保留，不做删除。"""
    added = replaced = 0
    for root, dirnames, filenames in os.walk(staging):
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


def extract_archive(archive, directory):
    """解压到目标同级的临时目录并校验，再覆盖本地同名文件。"""
    directory = Path(directory)
    if directory.exists() and not directory.is_dir():
        raise SyncError(f"本地「{directory}」不是文件夹，无法接收内容。")
    directory.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(mkdtemp(prefix=".zfile-folder-sync-", dir=directory.parent))
    try:
        try:
            with ZipFile(archive) as source:
                entries = source.infolist()
                for info in entries:
                    _check_member(info.filename)
                source.extractall(staging)
        except BadZipFile:
            raise SyncError("文件夹包无法解压，可能没有完整上传。请让发送端重新上传后再拉取。") from None
        _restore_modes(entries, staging)
        _check_conflicts(staging, directory)
        return _merge(staging, directory)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def receive(zfile, path, project, side, *, directory=None, progress=print):
    validate_project(project)
    directory = Path(directory) if directory is not None else None
    if directory is None:
        raise SyncError("请先选择用于接收内容的本地文件夹。")
    peer = "windows" if side == "mac" else "mac"
    progress("正在查找另一台电脑上传的文件夹包…")
    files = zfile.list_files()
    name, manifest_name = archive_names(project)
    manifest_item = next((item for item in files if item.get("name") == manifest_name), None)
    item = next((item for item in files if item.get("name") == name), None)
    if manifest_item is None:
        if item is not None:
            raise SyncError("共享包缺少校验说明，请等待发送端上传完成或重新上传。")
        raise SyncError(f"目录中还没有来自 {peer} 的文件夹包。")
    manifest_path = path.with_name("sync-manifest.json")
    manifest = read_manifest(zfile, manifest_item, manifest_path, project)
    if manifest["side"] != peer:
        raise SyncError(f"当前共享包来自本机系统，尚未收到 {peer} 上传的最新包。")
    if item is None or item.get("size") != manifest["size"]:
        raise SyncError("共享包尚未发布完整，请等待发送端上传完成后重试。")
    progress(f"正在下载 {name}（{human_size(manifest['size'])}）。")
    zfile.download(item, path)
    # 部分上传、截断下载或错误响应都不能进入解压流程。
    if sha256_file(path) != manifest["sha256"]:
        raise SyncError("文件夹包校验失败。请确认对端上传已完成，再重新拉取。")
    latest = next((item for item in zfile.list_files() if item.get("name") == manifest_name), None)
    # 固定文件名可被覆盖，解压前重新确认说明，防止读到跨次上传混合的数据。
    if (
        path.stat().st_size != manifest["size"] or latest is None
        or read_manifest(zfile, latest, manifest_path, project) != manifest
    ):
        raise SyncError("同步包在下载期间已更新，请重新拉取；本地文件未改动。")
    progress(f"正在解压并覆盖 {manifest['files']} 个文件…")
    added, replaced = extract_archive(path, directory)
    progress(f"已拉取 {manifest['files']} 个文件：新增 {added} 个，覆盖 {replaced} 个；本地其他文件保留。")


def transfer(action, zfile, project, side, *, directory, progress=print):
    """临时包仅供单次传输使用，成功或失败后都由临时目录清理。"""
    with TemporaryDirectory(prefix="zfile-folder-sync-") as temp:
        path = Path(temp) / "sync.zip"
        action(zfile, path, project, side, directory=directory, progress=progress)