"""受信 Skills 目录的渐进加载。

只从显式传入的受信根目录读取白名单技能：
- 构造时仅逐行解析 SKILL.md 的 YAML frontmatter（遇到第二个 --- 立即停止）；
- 正文只在调用 load() 时读取并校验，且限制长度；
- 拒绝符号链接、目录联接、路径越界和非白名单条目；
- 不扫描被审仓库，也不执行任何技能内容。
"""

from __future__ import annotations

import re
import stat
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path

import yaml

ALLOWED_SKILLS: tuple[str, ...] = ("security", "dependencies", "unit-test")
_ALLOWED_SET = frozenset(ALLOWED_SKILLS)
_ALLOWED_DISPLAY = ", ".join(ALLOWED_SKILLS)
SKILL_FILENAME = "SKILL.md"
REQUIRED_METADATA = ("name", "description", "version")

MAX_FRONTMATTER_BYTES = 8 * 1024
MAX_SKILL_BYTES = 64 * 1024

_DEPENDENCY_MANIFESTS = frozenset(
    {
        "requirements.txt",
        "requirements.in",
        "constraints.txt",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "pipfile",
        "pipfile.lock",
        "poetry.lock",
        "uv.lock",
        "pdm.lock",
        "environment.yml",
        "environment.yaml",
        "conda.yml",
        "conda.yaml",
        "package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lock",
        "bun.lockb",
        "go.mod",
        "go.sum",
        "cargo.toml",
        "cargo.lock",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "settings.gradle",
        "settings.gradle.kts",
        "gradle.lockfile",
        "gemfile",
        "gemfile.lock",
        "composer.json",
        "composer.lock",
        "package.swift",
        "package.resolved",
        "pubspec.yaml",
        "pubspec.lock",
        "mix.exs",
        "mix.lock",
        "deno.json",
        "deno.jsonc",
        "deno.lock",
        "flake.nix",
        "flake.lock",
    }
)
_REQUIREMENTS_RE = re.compile(r"^requirements(?:[-_.][a-z0-9._-]+)?\.txt$", re.IGNORECASE)
_TEST_FILE_RE = re.compile(r"(?:^|/)tests/test_[^/]*\.py$")


class SkillCatalogError(ValueError):
    """技能目录、元数据或调用参数违反白名单或安全约束。"""


def _is_link(path: Path) -> bool:
    """检测符号链接、目录联接（junction）及其它重解析点。"""
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True

    if stat.S_ISLNK(st.st_mode):
        return True

    attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if attrs & reparse_flag:
        return True

    junction_check = getattr(path, "is_junction", None)
    if junction_check is not None:
        try:
            if junction_check():
                return True
        except OSError:
            return True
    return False


def _assert_not_link(path: Path, label: str) -> None:
    if _is_link(path):
        raise SkillCatalogError(f"{label} 不允许是符号链接或目录联接: {path}")


def _validate_metadata(data: object, path: Path) -> dict[str, str]:
    if not isinstance(data, dict):
        raise SkillCatalogError(f"frontmatter 必须是 YAML 映射: {path}")
    metadata: dict[str, str] = {}
    for key in REQUIRED_METADATA:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise SkillCatalogError(f"元数据 {key} 必须是非空字符串: {path}")
        metadata[key] = value
    return metadata


def _read_frontmatter(path: Path) -> dict[str, str]:
    """逐行读取 frontmatter，遇到第二个 --- 立即停止，不触碰正文。"""
    lines: list[str] = []
    total_bytes = 0
    try:
        with path.open("rb", buffering=0) as fh:
            first = fh.readline(MAX_FRONTMATTER_BYTES + 1).decode("utf-8-sig")
            total_bytes += len(first.encode("utf-8", errors="replace"))
            if first.strip() != "---":
                raise SkillCatalogError(f"缺少 YAML frontmatter 起始分隔线: {path}")
            if total_bytes > MAX_FRONTMATTER_BYTES:
                raise SkillCatalogError(f"frontmatter 超过长度上限: {path}")

            while True:
                line = fh.readline(MAX_FRONTMATTER_BYTES + 1).decode("utf-8")
                if not line:
                    raise SkillCatalogError(f"frontmatter 未以 --- 结束: {path}")
                total_bytes += len(line.encode("utf-8", errors="replace"))
                if total_bytes > MAX_FRONTMATTER_BYTES:
                    raise SkillCatalogError(f"frontmatter 超过长度上限: {path}")
                if line.strip() == "---":
                    break
                lines.append(line)
    except UnicodeDecodeError as exc:
        raise SkillCatalogError(f"frontmatter 不是合法 UTF-8: {path}") from exc
    except OSError as exc:
        raise SkillCatalogError(f"无法读取 frontmatter: {path}") from exc

    try:
        parsed = yaml.safe_load("".join(lines))
    except yaml.YAMLError as exc:
        raise SkillCatalogError(f"frontmatter 不是合法 YAML: {path}") from exc
    return _validate_metadata(parsed, path)


def _split_frontmatter_text(text: str, path: Path) -> tuple[dict[str, str], str]:
    """解析已读取的完整文本，校验 frontmatter 并返回 (元数据, 正文)。"""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise SkillCatalogError(f"缺少 YAML frontmatter 起始分隔线: {path}")

    for index in range(1, len(lines)):
        if lines[index].strip() != "---":
            continue
        frontmatter_text = "".join(lines[1:index])
        if len(frontmatter_text.encode("utf-8", errors="replace")) > MAX_FRONTMATTER_BYTES:
            raise SkillCatalogError(f"frontmatter 超过长度上限: {path}")
        try:
            parsed = yaml.safe_load(frontmatter_text)
        except yaml.YAMLError as exc:
            raise SkillCatalogError(f"frontmatter 不是合法 YAML: {path}") from exc
        metadata = _validate_metadata(parsed, path)
        body = "".join(lines[index + 1 :]).lstrip("\r\n")
        return metadata, body

    raise SkillCatalogError(f"frontmatter 未以 --- 结束: {path}")


def _safe_skill_file(root: Path, name: str) -> Path:
    """在受信根目录内解析并校验白名单技能文件。"""
    if not isinstance(name, str) or name not in _ALLOWED_SET:
        raise SkillCatalogError(f"非白名单技能: {name!r}（允许: {_ALLOWED_DISPLAY}）")

    skill_dir = root / name
    _assert_not_link(skill_dir, f"技能目录 {name}")
    try:
        resolved_dir = skill_dir.resolve(strict=True)
    except OSError as exc:
        raise SkillCatalogError(f"白名单技能目录不存在或不可访问: {name}") from exc
    if not resolved_dir.is_dir():
        raise SkillCatalogError(f"技能路径不是目录: {name}")
    if resolved_dir.parent != root or resolved_dir.name != name:
        raise SkillCatalogError(f"技能目录越出受信根目录: {name}")

    skill_file = resolved_dir / SKILL_FILENAME
    _assert_not_link(skill_file, f"{name}/{SKILL_FILENAME}")
    if not skill_file.is_file() or skill_file.stat().st_nlink != 1:
        raise SkillCatalogError(f"缺少技能文件: {name}/{SKILL_FILENAME}")
    try:
        resolved_file = skill_file.resolve(strict=True)
    except OSError as exc:
        raise SkillCatalogError(f"技能文件不存在或不可访问: {name}/{SKILL_FILENAME}") from exc
    if resolved_file.parent != resolved_dir or resolved_file.name != SKILL_FILENAME:
        raise SkillCatalogError(f"技能文件越出受信目录: {name}/{SKILL_FILENAME}")
    return resolved_file


class SkillCatalog:
    """受信 Skills 目录的渐进加载目录。"""

    def __init__(self, root: Path) -> None:
        root = Path(root)
        _assert_not_link(root, "Skills 根目录")
        try:
            resolved_root = root.resolve(strict=True)
        except OSError as exc:
            raise SkillCatalogError(f"Skills 根目录不存在或不可访问: {root}") from exc
        if not resolved_root.is_dir():
            raise SkillCatalogError(f"Skills 根目录不是目录: {root}")
        self._root = resolved_root
        self._metadata: dict[str, dict[str, str]] = {}

        try:
            entries = list(self._root.iterdir())
        except OSError as exc:
            raise SkillCatalogError(f"无法读取 Skills 根目录: {root}") from exc
        for entry in entries:
            if entry.name not in _ALLOWED_SET:
                raise SkillCatalogError(f"Skills 根目录包含非白名单条目: {entry.name}")

        for name in ALLOWED_SKILLS:
            skill_file = _safe_skill_file(self._root, name)
            metadata = _read_frontmatter(skill_file)
            if metadata["name"] != name:
                raise SkillCatalogError(
                    f"元数据 name 与目录名不一致: 期望 {name!r}，实际 {metadata['name']!r}"
                )
            self._metadata[name] = metadata

    def metadata(self, name: str) -> dict[str, str]:
        """返回已加载的只读元数据副本。"""
        if not isinstance(name, str) or name not in _ALLOWED_SET:
            raise SkillCatalogError(f"非白名单技能: {name!r}（允许: {_ALLOWED_DISPLAY}）")
        return dict(self._metadata[name])

    def select(self, files: Iterable[str | Path] | None) -> list[str]:
        """按相对文件名集合选择技能，不访问文件系统，默认启用 security。"""
        normalized: list[str] = []
        if files is not None:
            for item in files:
                raw = item.as_posix() if isinstance(item, Path) else str(item)
                raw = raw.strip().replace("\\", "/")
                while raw.startswith("./"):
                    raw = raw[2:]
                if not raw or raw.startswith("/") or ":" in raw:
                    continue
                parts = [part for part in raw.split("/") if part not in ("", ".")]
                if not parts or any(part == ".." for part in parts):
                    continue
                if ":" in parts[0]:
                    continue
                normalized.append("/".join(parts))

        selected = ["security"]

        needs_dependencies = False
        for rel_path in normalized:
            basename = rel_path.rsplit("/", 1)[-1]
            lower = basename.lower()
            if lower in _DEPENDENCY_MANIFESTS or _REQUIREMENTS_RE.match(basename):
                needs_dependencies = True
                break
        if needs_dependencies:
            selected.append("dependencies")

        if any(_TEST_FILE_RE.search(rel_path) for rel_path in normalized):
            selected.append("unit-test")

        return selected

    def load(self, name: str) -> str:
        """在调用时读取并校验技能正文（不含 frontmatter），不执行任何内容。"""
        skill_file = _safe_skill_file(self._root, name)
        try:
            st = skill_file.stat()
        except OSError as exc:
            raise SkillCatalogError(f"无法读取技能文件状态: {name}") from exc
        if not stat.S_ISREG(st.st_mode):
            raise SkillCatalogError(f"技能文件不是普通文件: {name}")
        if st.st_size > MAX_SKILL_BYTES:
            raise SkillCatalogError(f"技能文件超过长度上限: {name}")

        try:
            with skill_file.open("rb") as fh:
                raw = fh.read(MAX_SKILL_BYTES + 1)
        except OSError as exc:
            raise SkillCatalogError(f"无法读取技能文件: {name}") from exc
        if len(raw) > MAX_SKILL_BYTES:
            raise SkillCatalogError(f"技能文件超过长度上限: {name}")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise SkillCatalogError(f"技能文件不是合法 UTF-8: {name}") from exc

        metadata, body = _split_frontmatter_text(text, skill_file)
        if metadata["name"] != name:
            raise SkillCatalogError(
                f"元数据 name 与目录名不一致: 期望 {name!r}，实际 {metadata['name']!r}"
            )
        if metadata != self._metadata.get(name):
            raise SkillCatalogError(f"技能元数据在加载后发生变化: {name}")
        if not body.strip():
            raise SkillCatalogError(f"技能正文为空: {name}")
        return body.replace("\r\n", "\n")


def activate(files):
    # 只能从本包资源或开发仓库的固定目录加载。被审输入不能指定技能根路径。
    root = Path(__file__).resolve()
    directory = root.with_name("trusted_skills")
    if not directory.exists() and (root.parents[2] / "pyproject.toml").is_file():
        directory = root.parents[2] / "skills"
    catalog = SkillCatalog(directory)
    texts = []
    loaded = {}
    for name in catalog.select(files):
        body = catalog.load(name)
        if len(body.encode()) > 3072:
            raise SkillCatalogError("技能正文超过注入限额")
        loaded[name] = {**catalog.metadata(name), "sha256": sha256(body.encode()).hexdigest()}
        texts.append(body)
    return loaded, "\n".join(texts)
