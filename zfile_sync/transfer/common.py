"""Git 包与文件夹包共用的远端查找、校验说明发布和下载核对。"""

import json

from zfile_sync.core.checksum import sha256_file
from zfile_sync.core.errors import SyncError


def find_file(files, name):
    """按固定文件名在远端目录列表中定位条目。"""
    return next((item for item in files if item.get("name") == name), None)


def write_manifest(path, manifest):
    """把校验说明写入临时目录，返回字节数供上传后核对远端大小。"""
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path.stat().st_size


def publish_manifest(zfile, path, name, manifest_path, manifest_name, manifest, manifest_size,
                     project, read_manifest, progress):
    """先传数据再发布说明，并确认远端可见、大小和说明内容与本次上传一致。"""
    zfile.upload(path, name)
    # 数据先传完，再发布对应摘要；中断或并发覆盖时，拉取校验会拒绝不一致的文件。
    zfile.upload(manifest_path, manifest_name)
    # 远端目录实际可见且大小一致后才报告完成，防止误把空响应当成上传成功。
    progress("正在确认远端文件…")
    files = zfile.list_files()
    uploaded = find_file(files, name)
    published = find_file(files, manifest_name)
    if (
        uploaded is None or uploaded.get("size") != manifest["size"]
        or published is None or published.get("size") != manifest_size
    ):
        raise SyncError("文件已发送，但远端目录尚未确认文件和大小。请刷新 ZFile 目录核对后再操作。")
    if read_manifest(zfile, published, manifest_path, project) != manifest:
        raise SyncError("远端同步包已被其他上传更新，请重新核对后操作。")


def download_verified(zfile, item, path, expected_hash, manifest, manifest_name, manifest_path,
                      project, read_manifest, *, hash_error, changed_error):
    """下载后核对摘要；固定文件名可被覆盖，导入或解压前重新确认校验说明未变。

    manifest 为空表示兼容旧长名包，该格式没有说明文件，只核对 bundle 摘要。
    """
    zfile.download(item, path)
    # 部分上传、截断下载或错误响应都不能进入导入或解压流程。
    if sha256_file(path) != expected_hash:
        raise SyncError(hash_error)
    if manifest is None:
        return
    latest = find_file(zfile.list_files(), manifest_name)
    if (
        path.stat().st_size != manifest["size"] or latest is None
        or read_manifest(zfile, latest, manifest_path, project) != manifest
    ):
        raise SyncError(changed_error)
