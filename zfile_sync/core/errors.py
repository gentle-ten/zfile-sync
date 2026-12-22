"""各层共用的同步失败原因，不依赖任何其他模块。"""


class SyncError(Exception):
    """可直接展示的同步失败原因。"""
