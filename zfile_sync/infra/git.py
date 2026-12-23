"""创建单分支 bundle，并按快进规则接收对端提交。"""

import os
import subprocess

from zfile_sync.core.errors import SyncError


# 这些变量可能让 Git 跳出界面选中的仓库，或改用另一处索引和对象库。
REPOSITORY_ENV = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
)


def run_git(*args, check=True, repository=None):
    env = None
    if repository is not None:
        env = os.environ.copy()
        for variable in REPOSITORY_ENV:
            env.pop(variable, None)
    try:
        result = subprocess.run(
            ["git", *map(str, args)],
            cwd=repository,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as error:
        if error.filename == "git":
            raise SyncError("未找到 Git。请安装 Git 并将它加到 PATH。") from None
        raise
    if check and result.returncode:
        raise SyncError(result.stderr.strip() or f"git {args[0]} 执行失败。")
    return result


def current_ref(repository=None):
    return run_git("symbolic-ref", "--quiet", "HEAD", check=False, repository=repository).stdout.strip()


def branch_ref(branch, repository=None):
    ref = f"refs/heads/{branch}" if branch else current_ref(repository)
    if not ref or run_git("check-ref-format", ref, check=False, repository=repository).returncode:
        raise SyncError("请切换到有效的本地分支，或使用 --branch 指定分支。")
    run_git("show-ref", "--verify", "--hash", ref, repository=repository)
    return ref


def list_local_branches(repository=None):
    """列出本地分支名，供窗口搜索和切换；不包含远程跟踪分支。"""
    # 同名标签会让 refname:short 返回 heads/分支名，只去掉固定的 refs/heads/ 前缀。
    result = run_git("for-each-ref", "--format=%(refname:strip=2)", "refs/heads", repository=repository)
    return [line for line in result.stdout.splitlines() if line]


def checkout_local_branch(repository, branch):
    """切换到已验证存在的本地分支；未提交改动冲突时由 Git 自己拒绝。"""
    ref = f"refs/heads/{branch}"
    if not branch or branch.startswith("-") or run_git(
        "check-ref-format", ref, check=False, repository=repository
    ).returncode:
        raise SyncError("分支名称无效，请重新选择本地分支。")
    if run_git("show-ref", "--verify", "--quiet", ref, check=False, repository=repository).returncode:
        raise SyncError(f"本地分支「{branch}」已不存在，请刷新后重新选择。")
    # 不允许用同名路径或远端分支替代消失的本地分支，也保护被忽略的本地文件。
    run_git("checkout", "--no-overwrite-ignore", "--no-guess", branch, "--", repository=repository)


def create_bundle(path, ref, repository=None):
    """打包指定分支中可达的已提交历史，避免把其他引用一并传出。"""
    shallow = run_git("rev-parse", "--is-shallow-repository", repository=repository).stdout.strip()
    if shallow == "true":
        raise SyncError("当前是浅克隆，请先补齐分支历史再导出 bundle。")
    run_git("bundle", "create", path, ref, repository=repository)
    return bundle_commit(path, ref, repository)


def bundle_commit(path, ref, repository=None):
    heads = run_git("bundle", "list-heads", path, repository=repository).stdout.splitlines()
    if len(heads) != 1:
        raise SyncError("bundle 必须只包含一个分支。")
    commit, _, bundle_ref = heads[0].partition(" ")
    if bundle_ref != ref:
        raise SyncError(f"bundle 包含 {bundle_ref}，当前同步目标是 {ref}。")
    return commit


def is_ancestor(older, newer, repository=None):
    """区分提交不可达和 Git 无法读取提交历史两种情况。"""
    result = run_git("merge-base", "--is-ancestor", older, newer, check=False, repository=repository)
    if result.returncode > 1:
        raise SyncError(result.stderr.strip() or "无法比较提交历史。")
    return result.returncode == 0


def import_bundle(path, ref, peer, repository=None):
    """先保存对端引用，再只以快进方式更新当前目标分支。"""
    commit = bundle_commit(path, ref, repository)
    run_git("bundle", "verify", path, repository=repository)
    incoming_ref = f"refs/bundle-sync/{peer}/{ref.removeprefix('refs/heads/')}"
    run_git(
        "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
        path, f"+{ref}:{incoming_ref}", repository=repository,
    )

    if current_ref(repository) != ref:
        raise SyncError(f"已保留对端提交 {commit}。请切换到 {ref} 后重新导入。")
    if is_ancestor(commit, "HEAD", repository):
        return f"当前分支已包含 {commit}。"
    if not is_ancestor("HEAD", commit, repository):
        raise SyncError(f"两边提交已分叉，对端提交 {commit} 已保留在 {incoming_ref}。")
    if run_git("status", "--porcelain=v1", "--untracked-files=no", repository=repository).stdout:
        raise SyncError("当前有已跟踪的未提交改动。请先处理这些改动，再重新导入。")
    run_git("merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", commit, repository=repository)
    return f"已快进到 {commit}。"
