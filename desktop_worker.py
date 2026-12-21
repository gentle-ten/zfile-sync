"""用独立进程执行同步，停止时一并终止网络请求和 Git 子进程。"""

import json
import os
import signal
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

sys.dont_write_bytecode = True

from bundle_git import SyncError, checkout_local_branch
from desktop_settings import Connection, CredentialStore
from desktop_sync import run_sync


class SyncWorker:
    """每次操作使用独立的事件队列和临时目录，避免旧任务污染下一次重试。"""

    def __init__(self, action, project, branch, connection):
        self.events = Queue()
        self.directory = TemporaryDirectory(prefix="git-bundle-sync-worker-")
        env = os.environ.copy()
        # 临时包由窗口进程持有，即使同步进程被终止也能清理。
        env.update(TMPDIR=self.directory.name, TMP=self.directory.name, TEMP=self.directory.name)
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).resolve())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", env=env,
                start_new_session=os.name != "nt",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self.directory.cleanup()
            raise
        payload = {
            "action": action, "repository": project.path, "project": project.name, "kind": project.kind,
            "branch": branch, "connection": asdict(connection),
        }
        try:
            with self.process.stdin as stream:
                json.dump(payload, stream, ensure_ascii=False)
        except OSError:
            self.process.kill()
            self.process.wait()
            self.process.stdout.close()
            self.directory.cleanup()
            raise
        Thread(target=self.read_results, daemon=True).start()

    def read_results(self):
        """只把结构化进度送回窗口；结束事件需等进程真正退出后再交付。"""
        result = None
        with self.process.stdout as stream:
            for line in stream:
                try:
                    event, message = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if event not in ("progress", "done", "error") or not isinstance(message, str):
                    continue
                if event == "progress":
                    self.events.put((event, message))
                else:
                    result = (event, message)
        code = self.process.wait()
        if result is None or code not in (0, 1):
            result = ("error", "同步进程意外退出，请点击重试。")
        self.events.put(result)

    def stop(self):
        """取消在后台执行，不让窗口等待连接超时或阻塞在进程回收上。"""
        Thread(target=self.terminate, daemon=True).start()

    def terminate(self):
        """终止整个进程树，避免打包或导入用的 Git 在窗口恢复后继续执行。"""
        try:
            if self.process.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=3, check=True,
                    )
                else:
                    # 先给 Git 清理自身锁文件的机会；整个同步进程组都会收到终止信号。
                    os.killpg(self.process.pid, signal.SIGTERM)
                    deadline = monotonic() + 0.3
                    try:
                        self.process.wait(timeout=0.3)
                    except subprocess.TimeoutExpired:
                        pass
                    # Python 可能先退出，仍需让尚在退出的 Git 完成锁文件清理。
                    while monotonic() < deadline:
                        os.killpg(self.process.pid, 0)
                        sleep(0.01)
                    os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except (OSError, subprocess.SubprocessError):
            if self.process.poll() is None:
                self.events.put(("stop_error", "未能停止同步，请再次点击停止。"))
                return
        self.process.wait()
        self.events.put(("stopped", ""))

    def cleanup(self):
        """仅在任务已退出后清理这次操作的临时包。"""
        self.directory.cleanup()


def main():
    """连接参数通过管道传入；密码与令牌均只在子进程中访问本机凭据库。"""
    def emit(event, message=""):
        print(json.dumps((event, message), ensure_ascii=False), flush=True)

    try:
        payload = json.load(sys.stdin)
        connection = Connection(**payload.pop("connection"))
        if payload.get("action") == "switch":
            if payload.get("kind") != "git":
                raise SyncError("只有 Git 仓库项目可以切换分支。")
            emit("progress", f"正在切换到分支 {payload['branch']}…")
            checkout_local_branch(Path(payload["repository"]), payload["branch"])
            emit("progress", f"已切换到分支 {payload['branch']}。")
            emit("done")
            return 0
        credentials = CredentialStore()
        password, folder_password = credentials.read(connection)
        token = credentials.read_token(connection)
        run_sync(
            **payload, site=connection.site, storage=connection.storage, folder=connection.folder,
            username=connection.username, password=password, folder_password=folder_password,
            token=token, token_changed=lambda value: credentials.save_token(connection, value),
            progress=lambda message: emit("progress", message),
        )
    except (SyncError, OSError, ValueError) as error:
        emit("error", str(error))
        return 1
    except Exception:
        emit("error", "同步遇到意外错误，请点击重试。")
        return 1
    emit("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
