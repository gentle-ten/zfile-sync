"""从 ZFile 下载对端 bundle，并在可快进时更新当前分支。"""

import sys

sys.dont_write_bytecode = True

from sync_bundle import main, receive


if __name__ == "__main__":
    sys.exit(main(receive))
