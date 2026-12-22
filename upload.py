"""将当前分支的已提交历史打包并上传到 ZFile。"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from zfile_sync.cli import main
from zfile_sync.transfer.bundle import upload


if __name__ == "__main__":
    sys.exit(main(upload))
