from __future__ import annotations

import hashlib
import os
import stat
import ctypes
from pathlib import Path
from typing import Iterable


MAX_DISPLAY_NAME_CHARS = 120
MAX_EXCLUDES = 64
MAX_EXCLUDE_CHARS = 256


class RegistrationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def canonical_workspace_root(value: str | Path) -> Path:
    """Validate an explicit local absolute root and reject links in every path component."""
    if isinstance(value, Path):
        supplied = value
    elif isinstance(value, str) and value:
        supplied = Path(value)
    else:
        raise RegistrationError("invalid_path", "workspace_path 必须是非空的绝对本地路径。")
    if not supplied.is_absolute():
        raise RegistrationError("invalid_path", "workspace_path 必须是绝对路径。")
    if "\x00" in str(supplied):
        raise RegistrationError("invalid_path", "workspace_path 不能包含 NUL 字符。")
    if ".." in supplied.parts:
        raise RegistrationError("invalid_path", "workspace_path 不能包含 .. 路径段。")
    anchor_text = supplied.anchor
    if os.name == "nt" and anchor_text.startswith("\\\\"):
        raise RegistrationError("invalid_path", "workspace_path 必须位于本地磁盘；不接受 UNC 或设备路径。")
    if os.name == "nt":
        try:
            if ctypes.windll.kernel32.GetDriveTypeW(anchor_text) == 4:
                raise RegistrationError("invalid_path", "workspace_path 必须位于本地磁盘；不接受映射网络驱动器。")
        except RegistrationError:
            raise
        except (AttributeError, OSError):
            # If the platform probe is unavailable, component validation below still applies.
            pass

    current = Path(supplied.anchor)
    try:
        anchor_info = current.lstat()
        attrs = getattr(anchor_info, "st_file_attributes", 0)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if stat.S_ISLNK(anchor_info.st_mode) or attrs & reparse:
            raise RegistrationError(
                "link_disallowed",
                "项目根目录的磁盘锚点不能是符号链接、目录联接或其他 reparse point。",
            )
        for part in supplied.parts[1:]:
            current = current / part
            info = current.lstat()
            attrs = getattr(info, "st_file_attributes", 0)
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if stat.S_ISLNK(info.st_mode) or attrs & reparse:
                raise RegistrationError(
                    "link_disallowed",
                    "项目根目录及其祖先路径不能包含符号链接、目录联接或其他 reparse point。",
                )
        resolved = supplied.resolve(strict=True)
    except RegistrationError:
        raise
    except FileNotFoundError as exc:
        raise RegistrationError("not_found", "项目根目录或其路径组件不存在。") from exc
    except PermissionError as exc:
        raise RegistrationError("unreadable", "项目根目录不可读取。") from exc
    except OSError as exc:
        raise RegistrationError("invalid_path", f"无法检查项目根目录：{exc}") from exc

    if not resolved.is_dir():
        raise RegistrationError("not_directory", "workspace_path 必须指向一个目录。")
    try:
        with os.scandir(resolved):
            pass
    except OSError as exc:
        raise RegistrationError("unreadable", "项目根目录不可读取。") from exc
    return resolved


def root_key(root: Path) -> str:
    return os.path.normcase(os.path.normpath(str(root)))


def project_id_for_root(root: Path) -> str:
    digest = hashlib.sha256(root_key(root).encode("utf-8")).hexdigest()[:32]
    return f"path-{digest}"


def validate_display_name(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RegistrationError("invalid_name", "name 必须是非空显示名称。")
    if len(value) > MAX_DISPLAY_NAME_CHARS or "\x00" in value:
        raise RegistrationError(
            "invalid_name", f"name 不能超过 {MAX_DISPLAY_NAME_CHARS} 个字符或包含 NUL。"
        )
    return value.strip()


def validate_excludes(values: Iterable[str] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)):
        raise RegistrationError("invalid_excludes", "excludes 必须是字符串数组。")
    items = list(values)
    if len(items) > MAX_EXCLUDES:
        raise RegistrationError("invalid_excludes", f"excludes 最多接受 {MAX_EXCLUDES} 项。")
    for item in items:
        if not isinstance(item, str) or not item or len(item) > MAX_EXCLUDE_CHARS:
            raise RegistrationError("invalid_excludes", "每条 exclude 必须是非空字符串且不能过长。")
    return items


def paths_overlap(first: Path, second: Path) -> bool:
    """Return true when either canonical path contains the other."""
    try:
        first.relative_to(second)
        return True
    except ValueError:
        pass
    try:
        second.relative_to(first)
        return True
    except ValueError:
        return False


def is_within(path: Path, allowed_root: Path) -> bool:
    try:
        path.relative_to(allowed_root)
        return True
    except ValueError:
        return False
