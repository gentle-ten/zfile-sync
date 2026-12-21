"""命令行和桌面工具共用的 Git bundle 传输流程。"""

import argparse
import hashlib
import json
import os
import re
import sys
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory

from bundle_git import SyncError, branch_ref, create_bundle, import_bundle, run_git
from zfile import ZFile


MANIFEST_FORMAT = "zfile-git-sync-v1"
# 项目类型：Git 仓库只传已提交历史，普通文件夹打包现有文件。
KIND_GIT = "git"
KIND_FOLDER = "folder"
PROJECT_KINDS = (KIND_GIT, KIND_FOLDER)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
        "size": path.stat().st_size, "sha256": sha256_file(path),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_size = manifest_path.stat().st_size
    progress(f"正在上传提交 {commit[:12]}…")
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
    progress(f"已上传 {ref} 的提交 {commit[:12]}，文件名 {name}。")


def receive(zfile, path, project, ref, side, *, repository=None, progress=print):
    validate_project(project)
    peer = "windows" if side == "mac" else "mac"
    progress("正在查找另一台电脑上传的代码…")
    files = zfile.list_files()
    name = f"{project}.bundle"
    manifest_name = f"{name}.json"
    manifest_item = next((item for item in files if item.get("name") == manifest_name), None)
    item = next((item for item in files if item.get("name") == name), None)
    manifest = None
    if manifest_item is not None:
        manifest_path = path.with_name("sync-manifest.json")
        manifest = read_manifest(zfile, manifest_item, manifest_path, project)
        if manifest["ref"] != ref:
            raise SyncError("当前共享包属于其他分支。请两端选择同一分支，并由发送端重新上传。")
        if manifest["side"] != peer:
            raise SyncError(f"当前共享包来自本机系统，尚未收到 {peer} 上传的最新包。")
        if item is None or item.get("size") != manifest["size"]:
            raise SyncError("共享包尚未发布完整，请等待发送端上传完成后重试。")
        expected_hash = manifest["sha256"]
    else:
        if item is not None:
            raise SyncError("共享包缺少校验说明，请等待发送端上传完成或重新上传。")
        # 新格式不存在时才读取旧包，避免短文件名正在覆盖时退回陈旧的历史包。
        prefix = sync_prefix(project, ref, peer)
        pattern = re.compile(re.escape(prefix) + r"[0-9]{20}-([0-9a-f]{64})\.bundle")
        candidates = []
        for item in files:
            candidate = item.get("name")
            if isinstance(candidate, str) and (match := pattern.fullmatch(candidate)):
                candidates.append((candidate, match[1], item))
        if not candidates:
            raise SyncError(f"目录中还没有来自 {peer} 的 {ref} bundle。")
        name, expected_hash, item = max(candidates, key=lambda candidate: candidate[0])
    progress(f"正在下载 {name}。")
    zfile.download(item, path)
    # 部分上传、截断下载或错误响应都不能进入 Git 导入流程。
    if sha256_file(path) != expected_hash:
        raise SyncError("bundle 校验失败。请确认对端上传已完成，再运行导入。")
    if manifest is not None:
        latest = next((item for item in zfile.list_files() if item.get("name") == manifest_name), None)
        # 固定文件名可被覆盖，导入前重新确认说明，防止读到跨次上传混合的数据。
        if (
            path.stat().st_size != manifest["size"] or latest is None
            or read_manifest(zfile, latest, manifest_path, project) != manifest
        ):
            raise SyncError("同步包在下载期间已更新，请重新拉取；本地代码未导入。")
    progress("正在检查提交历史并导入…")
    progress(import_bundle(path, ref, peer, repository))


def validate_project(project):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", project):
        raise SyncError("项目名称需为 1 至 64 位字母、数字、点、下划线或短横线。")


def transfer(action, zfile, project, ref, side, *, repository=None, progress=print):
    """临时包仅供单次传输使用，成功或失败后都由工具清理。"""
    with TemporaryDirectory(prefix="git-bundle-sync-") as directory:
        path = Path(directory) / "sync.bundle"
        action(zfile, path, project, ref, side, repository=repository, progress=progress)


def main(action):
    parser = argparse.ArgumentParser(description="通过 ZFile 上传或导入单分支 Git bundle。")
    parser.add_argument("--branch", help="Git 分支，默认使用当前检出的分支")
    parser.add_argument("--side", choices=("mac", "windows"), default="windows" if os.name == "nt" else "mac")
    parser.add_argument("--project", default=os.environ.get("BUNDLE_SYNC_PROJECT"), help="两端一致的项目名称")
    args = parser.parse_args()
    try:
        ref = branch_ref(args.branch)
        root = run_git("rev-parse", "--show-toplevel").stdout.strip()
        project = args.project or Path(root).name
        validate_project(project)
        transfer(action, ZFile.from_environment(), project, ref, args.side)
        return 0
    except (SyncError, HTTPException, OSError, ValueError) as error:
        print(f"同步失败。{error}", file=sys.stderr)
        return 1
