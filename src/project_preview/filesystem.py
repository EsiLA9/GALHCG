from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from pathspec import GitIgnoreSpec


DEFAULT_EXCLUDES = (
    "**/.git/",
    "**/.hg/",
    "**/.svn/",
    "**/.project-preview-mcp/",
    "**/.galhcg-codegraph/",
    "**/node_modules/",
    "**/.venv/",
    "**/venv/",
    "**/__pycache__/",
    "**/.pytest_cache/",
    "**/.mypy_cache/",
    "**/.ruff_cache/",
    "**/dist/",
    "**/build/",
    "**/target/",
    "**/.next/",
    "**/.nuxt/",
    "**/coverage/",
)
MAX_BROWSE_SCAN = 10_000
MAX_GITIGNORE_BYTES = 256_000
MAX_RELATIVE_PATH_CHARS = 4_096


class ProjectSetupError(ValueError):
    """The configured project root or exclusion rules are invalid."""


@dataclass
class ToolFailure(Exception):
    code: str
    message: str


@dataclass(frozen=True)
class IgnoreRules:
    spec: GitIgnoreSpec
    basedir: Path


class ProjectFiles:
    def __init__(self, root: Path, extra_excludes: list[str] | None = None) -> None:
        if not root.is_absolute():
            raise ProjectSetupError("--root 必须是绝对路径；服务不会依赖当前工作目录。")
        try:
            resolved_root = root.resolve(strict=True)
        except FileNotFoundError as exc:
            raise ProjectSetupError("项目根目录不存在。") from exc
        except OSError as exc:
            raise ProjectSetupError(f"无法解析项目根目录：{exc}") from exc
        if not resolved_root.is_dir():
            raise ProjectSetupError("--root 必须指向一个目录。")
        try:
            with os.scandir(resolved_root):
                pass
        except OSError as exc:
            raise ProjectSetupError(f"项目根目录不可读取：{exc}") from exc

        self.root = resolved_root
        self._ignore_cache: dict[Path, IgnoreRules] = {}
        self._extra_excludes = self._compile_extra_excludes(extra_excludes or [])
        self._default_excludes = GitIgnoreSpec.from_lines(DEFAULT_EXCLUDES)

    @staticmethod
    def _compile_extra_excludes(patterns: list[str]) -> GitIgnoreSpec:
        for pattern in patterns:
            if not pattern or pattern.startswith("!"):
                raise ProjectSetupError("--exclude 必须是非空排除规则，不能以 ! 开始。")
            if "\x00" in pattern or ":" in pattern:
                raise ProjectSetupError("--exclude 规则不能包含 NUL 或冒号。")
            normalized = pattern.replace("\\", "/")
            if normalized.startswith("/") or ".." in PurePosixPath(normalized).parts:
                raise ProjectSetupError("--exclude 规则必须限制在项目根目录内。")
        try:
            return GitIgnoreSpec.from_lines(patterns)
        except Exception as exc:
            raise ProjectSetupError(f"无法解析 --exclude 规则：{exc}") from exc

    @staticmethod
    def _normalise_relative(value: str, *, allow_root: bool) -> str:
        if not isinstance(value, str):
            raise ToolFailure("invalid_path", "路径必须是字符串。")
        if "\x00" in value:
            raise ToolFailure("invalid_path", "路径不能包含 NUL 字符。")
        if value == "" and allow_root:
            return ""
        if value == "." and allow_root:
            return ""
        win_path = PureWindowsPath(value)
        if win_path.drive or win_path.root or value.startswith(("/", "\\")):
            raise ToolFailure("invalid_path", "只接受项目根目录下的相对路径。")
        normalized = value.replace("\\", "/")
        parts = normalized.split("/")
        if any(part == ".." for part in parts):
            raise ToolFailure("invalid_path", "路径不能包含 ..。")
        if any(":" in part for part in parts):
            raise ToolFailure("invalid_path", "路径不能包含 Windows 驱动器或 ADS 冒号。")
        if any(part == "" for part in parts):
            raise ToolFailure("invalid_path", "路径不能包含空路径段。")
        if any(part == "." for part in parts):
            raise ToolFailure("invalid_path", "路径不能包含 . 路径段。")
        if len(normalized) > MAX_RELATIVE_PATH_CHARS:
            raise ToolFailure("invalid_path", f"相对路径不能超过 {MAX_RELATIVE_PATH_CHARS} 个字符。")
        if os.name == "nt":
            reserved = {"CON", "PRN", "AUX", "NUL", "CLOCK$", "CONIN$", "CONOUT$"}
            for part in parts:
                if part.endswith((" ", ".")):
                    raise ToolFailure("invalid_path", "Windows 路径段不能以空格或点结尾。")
                stem = part.split(".", 1)[0].upper()
                if stem in reserved or re.fullmatch(r"(?:COM|LPT)[1-9¹²³]", stem):
                    raise ToolFailure("invalid_path", "Windows 设备名不能作为项目文件路径。")
        return PurePosixPath(*parts).as_posix()

    def _path_for(self, relative: str, *, allow_root: bool = False) -> tuple[str, Path]:
        normal = self._normalise_relative(relative, allow_root=allow_root)
        candidate = self.root.joinpath(*normal.split("/")) if normal else self.root

        # Never traverse symbolic links, junctions, or any other Windows reparse point.
        current = self.root
        if normal:
            for part in normal.split("/"):
                current = current / part
                try:
                    info = current.lstat()
                except FileNotFoundError as exc:
                    raise ToolFailure("not_found", f"路径不存在：{normal}") from exc
                except PermissionError as exc:
                    raise ToolFailure("unreadable", f"路径不可读取：{normal}") from exc
                except OSError as exc:
                    raise ToolFailure("unreadable", f"无法检查路径：{normal}（{exc}）") from exc
                if self._is_reparse_or_symlink(info, current):
                    raise ToolFailure("link_disallowed", f"路径包含符号链接或目录联接，已拒绝访问：{normal}")

        try:
            resolved = candidate.resolve(strict=True)
        except FileNotFoundError as exc:
            raise ToolFailure("not_found", f"路径不存在：{normal or '.'}") from exc
        except PermissionError as exc:
            raise ToolFailure("unreadable", f"路径不可读取：{normal or '.'}") from exc
        except OSError as exc:
            raise ToolFailure("unreadable", f"无法解析路径：{normal or '.'}（{exc}）") from exc
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise ToolFailure("path_escape", "解析后的路径越出项目根目录。") from exc
        canonical = resolved.relative_to(self.root).as_posix()
        if canonical == ".":
            canonical = ""
        if os.name == "nt" and normal:
            supplied_parts = normal.split("/")
            canonical_parts = canonical.split("/")
            if len(supplied_parts) != len(canonical_parts) or any(
                supplied.casefold() != actual.casefold()
                for supplied, actual in zip(supplied_parts, canonical_parts)
            ):
                raise ToolFailure(
                    "path_alias_disallowed",
                    "路径使用了 Windows 短文件名或其他名称别名；请从 browse 复制规范路径。",
                )
        return canonical, resolved

    @staticmethod
    def _is_reparse_or_symlink(info: os.stat_result, path: Path) -> bool:
        if stat.S_ISLNK(info.st_mode):
            return True
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        attributes = getattr(info, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        return bool(attributes & reparse_flag)

    def _load_ignore_rules(self, directory: Path) -> IgnoreRules:
        cached = self._ignore_cache.get(directory)
        if cached is not None:
            return cached
        ignore_file = directory / ".gitignore"
        lines: list[str] = []
        try:
            info = ignore_file.lstat()
        except FileNotFoundError:
            pass
        except PermissionError as exc:
            raise ToolFailure("ignore_rules_unreadable", "无法读取目录忽略规则。") from exc
        except OSError as exc:
            raise ToolFailure("ignore_rules_unreadable", f"无法检查目录忽略规则：{exc}") from exc
        else:
            if not self._is_reparse_or_symlink(info, ignore_file) and stat.S_ISREG(info.st_mode):
                try:
                    with ignore_file.open("rb") as stream:
                        content = stream.read(MAX_GITIGNORE_BYTES + 1)
                    if len(content) > MAX_GITIGNORE_BYTES:
                        raise ToolFailure(
                            "ignore_rules_too_large",
                            f"忽略规则文件超过 {MAX_GITIGNORE_BYTES} 字节上限：{self._rel_from_absolute(ignore_file)}",
                        )
                    lines = content.decode("utf-8-sig", errors="strict").splitlines()
                except UnicodeDecodeError as exc:
                    raise ToolFailure(
                        "ignore_rules_invalid_encoding",
                        f"忽略规则文件不是 UTF-8：{self._rel_from_absolute(ignore_file)}",
                    ) from exc
                except PermissionError as exc:
                    raise ToolFailure(
                        "ignore_rules_unreadable",
                        f"无法读取忽略规则文件：{self._rel_from_absolute(ignore_file)}",
                    ) from exc
                except OSError as exc:
                    raise ToolFailure(
                        "ignore_rules_unreadable",
                        f"读取忽略规则文件失败：{self._rel_from_absolute(ignore_file)}（{exc}）",
                    ) from exc
        try:
            rules = IgnoreRules(GitIgnoreSpec.from_lines(lines), directory)
        except Exception as exc:
            raise ToolFailure(
                "ignore_rules_invalid",
                f"忽略规则语法无效：{self._rel_from_absolute(ignore_file)}（{exc}）",
            ) from exc
        self._ignore_cache[directory] = rules
        return rules

    def _rel_from_absolute(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return ".gitignore"

    @staticmethod
    def _matched(spec: GitIgnoreSpec, relative: str, is_dir: bool) -> bool | None:
        candidate = f"{relative}/" if is_dir and relative else relative
        checked = spec.check_file(candidate)
        return checked.include

    def _is_ignored(self, relative: str, *, is_dir: bool, use_gitignore: bool = True) -> bool:
        if not relative:
            return False
        parts = relative.split("/")
        current = ""
        inherited: list[Path] = [self.root]
        for index, part in enumerate(parts):
            current = f"{current}/{part}" if current else part
            component_is_dir = index < len(parts) - 1 or is_dir
            state = False
            for base in inherited:
                base_relative = base.relative_to(self.root).as_posix()
                match_path = current if base == self.root else current.removeprefix(f"{base_relative}/")
                if use_gitignore:
                    rules = self._load_ignore_rules(base)
                    matched = self._matched(rules.spec, match_path, component_is_dir)
                    if matched is not None:
                        state = matched
                if base == self.root:
                    matched = self._matched(self._default_excludes, current, component_is_dir)
                    if matched:
                        state = True
            # Extra excludes are independent of .gitignore negation.
            matched_extra = self._matched(self._extra_excludes, current, component_is_dir)
            if matched_extra:
                state = True
            if state and component_is_dir:
                return True
            if state:
                return True
            if component_is_dir:
                inherited.append(self.root.joinpath(*current.split("/")))
        return False

    def list_directory(self, relative: str, path: Path) -> list[dict[str, str]]:
        entries = []
        try:
            with os.scandir(path) as listing:
                for index, entry in enumerate(listing):
                    if index >= MAX_BROWSE_SCAN:
                        raise ToolFailure("scope_too_large", "目录项超过单层浏览上限，请缩小目录。")
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except (FileNotFoundError, PermissionError):
                        continue
                    if self._is_reparse_or_symlink(info, Path(entry.path)):
                        continue
                    is_directory = stat.S_ISDIR(info.st_mode)
                    if not is_directory and not stat.S_ISREG(info.st_mode):
                        continue
                    child = f"{relative}/{entry.name}" if relative else entry.name
                    try:
                        if self._normalise_relative(child, allow_root=False) != child:
                            continue
                        child.encode("utf-8")
                    except (ToolFailure, UnicodeEncodeError):
                        continue
                    if not self._is_ignored(child, is_dir=is_directory):
                        entries.append({"path": child, "type": "directory" if is_directory else "file"})
        except OSError as exc:
            raise ToolFailure("unreadable", "目录不可读取。") from exc
        return sorted(entries, key=lambda entry: (entry["path"].casefold(), entry["path"]))
