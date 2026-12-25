"""窗口侧的后台同步进程管理：独立进程、事件队列、进程树终止与临时目录清理。"""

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

from zfile_sync.core.paths import PROJECT_ROOT
from zfile_sync.services.protocol import (
    EVENT_DONE, EVENT_ERROR, EVENT_PROGRESS, EVENT_STOPPED, EVENT_STOP_ERROR,
)


class SyncWorker:
    """每次操作使用独立的事件队列和临时目录，避免旧任务污染下一次重试。"""

    def __init__(self, action, project, branch, connection):
        self.events = Queue()
        self.directory = TemporaryDirectory(prefix="git-bundle-sync-worker-")
        env = os.environ.copy()
        # 临时包由窗口进程持有，即使同步进程被终止也能清理。
        env.update(TMPDIR=self.directory.name, TMP=self.directory.name, TEMP=self.directory.name)
        # Popen 的 encoding 只约束窗口端，子进程在 Windows 上可能默认按本地代码页读写。
        env["PYTHONIOENCODING"] = "utf-8"
        # 工作进程按包内模块路径启动，需要显式把工程根目录放进模块搜索路径。
        env["PYTHONPATH"] = os.pathsep.join(
            part for part in (str(PROJECT_ROOT), env.get("PYTHONPATH", "")) if part
        )
        try:
            # 同目录的 worker.py 是子进程入口；本模块只负责窗口侧的进程管理。
            worker_entry = Path(__file__).resolve().with_name("worker.py")
            # Windows 内置 Python 的 ._pth 会忽略 PYTHONIOENCODING，管道仍须按 UTF-8 收发中文。
            self.process = subprocess.Popen(
                [sys.executable, "-B", "-X", "utf8", str(worker_entry)],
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
        try:
            with self.process.stdout as stream:
                for line in stream:
                    try:
                        payload = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(payload, list) or len(payload) != 2:
                        continue
                    event, message = payload
                    if event not in (EVENT_PROGRESS, EVENT_DONE, EVENT_ERROR) or not isinstance(message, str):
                        continue
                    if event == EVENT_PROGRESS:
                        self.events.put((event, message))
                    else:
                        result = (event, message)
        except (OSError, UnicodeError):
            # 管道损坏也必须回收进程、通知窗口，避免按钮一直处于忙碌状态。
            result = None
        code = self.process.wait()
        if result is None or code not in (0, 1) or (code and result[0] == EVENT_DONE):
            result = (EVENT_ERROR, "同步进程意外退出，请点击重试。")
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
                self.events.put((EVENT_STOP_ERROR, "未能停止同步，请再次点击停止。"))
                return
        self.process.wait()
        self.events.put((EVENT_STOPPED, ""))

    def cleanup(self):
        """仅在任务已退出后清理这次操作的临时包。"""
        self.directory.cleanup()
