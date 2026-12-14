"""将当前分支的已提交历史打包并上传到 ZFile。"""

import sys

sys.dont_write_bytecode = True

from sync_bundle import main, upload


if __name__ == "__main__":
    sys.exit(main(upload))
