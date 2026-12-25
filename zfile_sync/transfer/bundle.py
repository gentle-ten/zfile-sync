"""Git bundle 的打包、校验说明与传输流程。"""

import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from zfile_sync.core.checksum import sha256_file
from zfile_sync.core.errors import SyncError
from zfile_sync.core.projects import validate_project
from zfile_sync.infra.git import create_bundle, import_bundle
from zfile_sync.transfer.common import (
    check_sender, download_verified, find_file, local_device_id, publish_manifest, write_manifest,
)


MANIFEST_FORMAT = "zfile-git-sync-v1"


def sync_prefix(project, ref, side):
    # 兼容旧版长文件名，原有分支摘要仍用于筛选旧包。
    branch_key = hashlib.sha256(ref.encode("utf-8")).hexdigest()[:20]
    return f"{project}-{branch_key}-{side}-"


def read_manifest(zfile, item, path, project):
    """读取独立校验说明，固定文件名不再承担分支、来源和摘要信息。"""
    size = item.get("size")
    if type(size) is not int or not 0 < size <= 64 * 1024:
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
        or not isinstance(manifest.get("ref"), str)
        or not manifest["ref"].startswith("refs/heads/")
        or manifest.get("side") not in ("mac", "windows")
        or type(manifest.get("size")) is not int or manifest["size"] <= 0
        or not isinstance(manifest.get("sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", manifest["sha256"])
    ):
        raise SyncError("同步校验说明格式或项目不匹配，请在发送端重新上传。")
    return manifest


def upload(zfile, path, project, ref, side, *, repository=None, progress=print):
    validate_project(project)
    # 先验证目录访问，避免缺少目录密码时先花时间打包整个提交历史。
    progress("正在检查共享目录访问…")
    zfile.list_files()
    progress("正在打包当前分支已提交的代码…")
    commit = create_bundle(path, ref, repository)
    name = f"{project}.bundle"
    manifest_name = f"{name}.json"
    manifest_path = path.with_name("sync-manifest.json")
    manifest = {
        "format": MANIFEST_FORMAT, "project": project, "ref": ref, "side": side,
        "device_id": local_device_id(), "size": path.stat().st_size, "sha256": sha256_file(path),
    }
    manifest_size = write_manifest(manifest_path, manifest)
    progress(f"正在上传提交 {commit[:12]}…")
    publish_manifest(
        zfile, path, name, manifest_path, manifest_name, manifest, manifest_size,
        project, read_manifest, progress,
    )
    progress(f"已上传 {ref} 的提交 {commit[:12]}，文件名 {name}。")


def receive(zfile, path, project, ref, side, *, repository=None, progress=print):
    validate_project(project)
    progress("正在查找另一台电脑上传的代码…")
    files = zfile.list_files()
    name = f"{project}.bundle"
    manifest_name = f"{name}.json"
    manifest_path = path.with_name("sync-manifest.json")
    manifest_item = find_file(files, manifest_name)
    item = find_file(files, name)
    manifest = None
    if manifest_item is not None:
        manifest = read_manifest(zfile, manifest_item, manifest_path, project)
        if manifest["ref"] != ref:
            raise SyncError("当前共享包属于其他分支。请两端选择同一分支，并由发送端重新上传。")
        check_sender(manifest, side)
        # 用实际发送系统保存对端引用，同系统互传时不能从接收端反推。
        peer = manifest["side"]
        if item is None or item.get("size") != manifest["size"]:
            raise SyncError("共享包尚未发布完整，请等待发送端上传完成后重试。")
        expected_hash = manifest["sha256"]
    else:
        if item is not None:
            raise SyncError("共享包缺少校验说明，请等待发送端上传完成或重新上传。")
        # 新格式不存在时才读取旧包，避免短文件名正在覆盖时退回陈旧的历史包。
        peer = "windows" if side == "mac" else "mac"
        prefix = sync_prefix(project, ref, peer)
        pattern = re.compile(re.escape(prefix) + r"[0-9]{20}-([0-9a-f]{64})\.bundle")
        candidates = []
        for candidate_item in files:
            candidate = candidate_item.get("name")
            if isinstance(candidate, str) and (match := pattern.fullmatch(candidate)):
                candidates.append((candidate, match[1], candidate_item))
        if not candidates:
            if find_file(files, f"{project}.zip") is not None:
                raise SyncError(f"找到文件夹包「{project}.zip」，未找到「{name}」。请核对两端项目类型。")
            raise SyncError(
                f"未找到「{name}」或匹配 {ref} 的旧包。请核对同步名称、共享目录，并在发送端用新版上传。"
            )
        name, expected_hash, item = max(candidates, key=lambda candidate: candidate[0])
    progress(f"正在下载 {name}。")
    download_verified(
        zfile, item, path, expected_hash, manifest, manifest_name, manifest_path, project, read_manifest,
        hash_error="bundle 校验失败。请确认对端上传已完成，再运行导入。",
        changed_error="同步包在下载期间已更新，请重新拉取；本地代码未导入。",
    )
    progress("正在检查提交历史并导入…")
    progress(import_bundle(path, ref, peer, repository))


def transfer(action, zfile, project, ref, side, *, repository=None, progress=print):
    """临时包仅供单次传输使用，成功或失败后都由工具清理。"""
    with TemporaryDirectory(prefix="git-bundle-sync-") as directory:
        path = Path(directory) / "sync.bundle"
        action(zfile, path, project, ref, side, repository=repository, progress=progress)
