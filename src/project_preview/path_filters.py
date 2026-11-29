"""Bounded, root-relative call filters; never override filesystem ignores."""
from __future__ import annotations

from pathspec import GitIgnoreSpec

MAX_PATH_PATTERNS = 32
MAX_PATH_PATTERN_CHARS = 256


def compile_patterns(value: list[str] | None) -> tuple[list[str], GitIgnoreSpec]:
    if value is None:
        value = []
    if not isinstance(value, list) or len(value) > MAX_PATH_PATTERNS:
        raise ValueError(f"路径模式必须是列表，最多 {MAX_PATH_PATTERNS} 项。")
    normalized = []
    for pattern in value:
        if not isinstance(pattern, str) or not pattern or pattern != pattern.strip():
            raise ValueError("路径模式必须是非空字符串，且不能有首尾空白。")
        if len(pattern) > MAX_PATH_PATTERN_CHARS:
            raise ValueError(f"每条路径模式最多 {MAX_PATH_PATTERN_CHARS} 个字符。")
        try:
            pattern.encode("utf-8", "strict")
        except UnicodeEncodeError as exc:
            raise ValueError("路径模式必须是有效 Unicode。") from exc
        pattern = pattern.replace("\\", "/")
        if (any(char in pattern for char in "\x00\r\n:") or pattern.startswith(("!", "#", "/"))
                or any(part in {".", ".."} for part in pattern.split("/")) or "//" in pattern):
            raise ValueError("路径模式必须相对项目根目录；不接受绝对路径、否定规则、注释或越界组件。")
        normalized.append(pattern)
    try:
        # Anchor every pattern to the project root. No gitignore negation is accepted.
        return normalized, GitIgnoreSpec.from_lines("/" + pattern for pattern in normalized)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"非法路径模式：{exc}") from exc
