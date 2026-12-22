"""识别项目目录：Git 工作区定位、当前分支校验与普通文件夹检查。"""

from pathlib import Path

from zfile_sync.core.errors import SyncError
from zfile_sync.infra.git import current_ref, run_git


def find_repository(directory):
    """允许从仓库子目录添加项目，并统一保存解析后的工作区根路径。"""
    if not Path(directory).is_dir():
        raise SyncError("请先选择一个本地文件夹。")
    result = run_git("rev-parse", "--show-toplevel", check=False, repository=directory)
    if result.returncode:
        raise SyncError("所选文件夹不在 Git 工作区内，请选择已有的项目仓库。")
    return Path(result.stdout.rstrip("\r\n")).resolve()


def inspect_folder(directory):
    """普通文件夹项目不依赖 Git，只需要一个可访问的本地目录。"""
    path = Path(directory)
    if not path.is_dir():
        raise SyncError("所选文件夹已不存在，请重新核对项目目录。")
    return path.resolve()


def inspect_repository(directory):
    """返回所选文件夹所在 Git 工作区的根路径和当前分支。"""
    repository = find_repository(directory)
    ref = current_ref(repository)
    if not ref.startswith("refs/heads/"):
        raise SyncError("当前未检出分支。请先在 Git 中切换到要同步的分支。")
    result = run_git("show-ref", "--verify", "--hash", ref, check=False, repository=repository)
    if result.returncode:
        raise SyncError("当前分支还没有提交。请先提交代码，或选择已有提交的项目。")
    return repository, ref.removeprefix("refs/heads/")
