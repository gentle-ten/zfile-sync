"""识别项目目录：Git 工作区定位、当前分支校验与普通文件夹检查。"""

from pathlib import Path

from zfile_sync.core.constants import KIND_FOLDER, KIND_GIT
from zfile_sync.core.errors import SyncError
from zfile_sync.core.projects import check_folder_names
from zfile_sync.infra.git import current_ref, run_git


def find_repository(directory):
    """定位 Git 工作区根路径，命令行也可以从仓库子目录调用。"""
    if not Path(directory).is_dir():
        raise SyncError("请先选择一个本地文件夹。")
    result = run_git("rev-parse", "--show-toplevel", check=False, repository=directory)
    if result.returncode:
        raise SyncError("所选文件夹不在 Git 工作区内，请选择已有的项目仓库。")
    return Path(result.stdout.rstrip("\r\n")).resolve()


def detect_project(directory, *, saved=False):
    """只认所选目录自身的 .git 文件或目录，普通文件夹无需安装 Git。"""
    path = Path(directory)
    if not path.is_dir():
        raise SyncError("所选文件夹已不存在，请重新核对项目目录。")
    resolved = path.resolve()
    if saved and resolved != path:
        raise SyncError("保存的文件夹位置已经变更。请核对目录后重新添加项目。")
    check_folder_names(resolved.parts)
    # 普通仓库的标记是目录，worktree 的标记是文件。只有明确不存在时才允许按 ZIP 处理。
    try:
        (resolved / ".git").lstat()
    except FileNotFoundError:
        return resolved, KIND_FOLDER
    except OSError:
        raise SyncError("无法识别项目类型，请检查所选目录的读取权限。") from None
    return resolved, KIND_GIT


def inspect_folder(directory, *, saved=False):
    """任务启动后禁止切换传输格式，避免用旧按钮发起另一种同步。"""
    path, kind = detect_project(directory, saved=saved)
    if kind != KIND_FOLDER:
        raise SyncError("目录中已出现 .git，请刷新项目并核对 Git 分支后再同步。")
    return path


def require_repository_root(directory):
    """已保存的路径必须仍是仓库根，防止子仓库失效后 Git 自动选中父仓库。"""
    repository = find_repository(directory)
    if repository != Path(directory):
        raise SyncError("保存的仓库位置已经变更。请重新添加正确的 Git 仓库。")
    return repository


def inspect_repository(directory):
    """复核已保存的工作区根目录，再读取有提交历史的当前分支。"""
    repository = require_repository_root(directory)
    ref = current_ref(repository)
    if not ref.startswith("refs/heads/"):
        raise SyncError("当前未检出分支。请先在 Git 中切换到要同步的分支。")
    result = run_git("show-ref", "--verify", "--hash", ref, check=False, repository=repository)
    if result.returncode:
        raise SyncError("当前分支还没有提交。请先提交代码，或选择已有提交的项目。")
    return repository, ref.removeprefix("refs/heads/")


def inspect_project(path, kind):
    """只读检查保存的目录。路径不可读时保留原类型，Git 检查失败也不能退回 ZIP。"""
    try:
        _, kind = detect_project(path, saved=True)
        if kind == KIND_GIT:
            _, branch = inspect_repository(path)
            return kind, branch, ""
        return kind, "", ""
    except (SyncError, OSError, ValueError, RuntimeError) as error:
        return kind, "", str(error) or "无法检查项目目录。"
