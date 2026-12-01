from __future__ import annotations

import os
import stat
from pathlib import Path


def _file_signature(info: os.stat_result) -> tuple[int, int, int, int]:
    return (
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(getattr(info, "st_mtime_ns", int(info.st_mtime * 1_000_000_000))),
    )


def _is_reparse_or_symlink(path: Path, info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    if hasattr(path, "is_junction") and path.is_junction():
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def capture_file_signature(path: Path) -> tuple[int, int, int, int, int] | None:
    try:
        info = path.lstat()
        if _is_reparse_or_symlink(path, info) or not stat.S_ISREG(info.st_mode):
            return None
        return (*_file_signature(info), int(getattr(info, "st_ctime_ns", int(info.st_ctime * 1_000_000_000))))
    except OSError:
        return None
