"""从 ZFile 下载对端 bundle，并在可快进时更新当前分支。"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from zfile_sync.cli import main
from zfile_sync.transfer.bundle import receive


if __name__ == "__main__":
    sys.exit(main(receive))
