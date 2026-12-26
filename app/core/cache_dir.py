"""v1.2.2：TEMP 下的 CXPurePlayer 专属缓存目录。

所有运行时缓存都集中放在 ``<TEMP>/CXPurePlayer/``，不再散落在系统 TEMP 根目录：
- 主题生成的 PNG（星空图、勾选/单选图标、清理弹窗描边图标）；
- 缩略图 / 连续截图的临时帧目录；
- PyInstaller onefile 的 ``_MEI*`` 解压目录（构建 spec 的 runtime_tmpdir 指向此处）。

本模块只依赖标准库，避免 theme -> cleanup -> settings -> theme 的循环导入。
"""
from __future__ import annotations

import os
import tempfile

CACHE_DIR_NAME = "CXPurePlayer"


def cache_root() -> str:
    """返回 TEMP 下的专属缓存目录路径（不自动创建）。"""
    return os.path.join(tempfile.gettempdir(), CACHE_DIR_NAME)


def ensure_cache_root() -> str:
    """确保专属缓存目录存在，返回其路径；创建失败时仍返回路径由调用方处理。"""
    root = cache_root()
    try:
        os.makedirs(root, exist_ok=True)
    except OSError:
        pass
    return root


def cache_file(name: str) -> str:
    """专属缓存目录内某个缓存文件的完整路径。"""
    return os.path.join(ensure_cache_root(), name)


class cache_tempdir:
    """在专属缓存目录内创建临时目录的上下文管理器，用法同 TemporaryDirectory。"""

    def __init__(self, prefix: str = "cxp_") -> None:
        self._prefix = prefix
        self._ctx = None

    def __enter__(self) -> str:
        self._ctx = tempfile.TemporaryDirectory(
            prefix=self._prefix, dir=ensure_cache_root()
        )
        return self._ctx.__enter__()

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if self._ctx is not None:
            self._ctx.__exit__(exc_type, exc_value, traceback)
            self._ctx = None
