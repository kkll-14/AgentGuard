import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from agentguard.hooks.pre_tool import safe_path
from agentguard.tools.files import redact

MAX_FILES = 512
MAX_BYTES = 16 * 1024 * 1024
MAX_FILE = 1024 * 1024
TEXT = {
    ".py",
    ".txt",
    ".log",
    ".md",
    ".json",
    ".jsonl",
    ".toml",
    ".yaml",
    ".yml",
    ".js",
    ".ts",
    ".vue",
    ".java",
    ".go",
    ".rs",
    ".ini",
    ".csv",
}
IGNORE = {
    "node_modules",
    "__pycache__",
    "venv",
    "dist",
    "build",
    "runs",
    "vendor",
    "secrets",
    "credentials",
}


class UnsafeInput(ValueError):
    pass


def checked(path):
    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise UnsafeInput("LINK_DENIED")
    if not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise UnsafeInput("SPECIAL_FILE")
    return info


def root_dir(path):
    if str(path).startswith(("\\\\", "//")) or ".." in Path(path).parts:
        raise UnsafeInput("ROOT_DENIED")
    root = Path(path).absolute()
    for p in [*reversed(root.parents), root]:
        checked(p)
    if not root.is_dir() or root.parent == root:
        raise UnsafeInput("ROOT_DENIED")
    return root.resolve(strict=True)


def read_bounded(file):
    initial = checked(file)
    if initial.st_size > MAX_FILE:
        raise UnsafeInput("FILE_LIMIT")
    with file.open("rb") as stream:
        if not os.path.samestat(initial, os.fstat(stream.fileno())):
            raise UnsafeInput("INPUT_CHANGED")
        raw = stream.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE or len(raw) != initial.st_size:
        raise UnsafeInput("INPUT_CHANGED")
    return raw


def digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Snapshot:
    source: Path
    path: Path
    files: dict[str, str]
    original: dict[str, str]
    skipped: int

    def verify(self):
        for name, expected in self.original.items():
            for parent in Path(name).parents:
                checked(self.source / parent)
            if digest(read_bounded(self.source / name)) != expected:
                raise UnsafeInput("SOURCE_CHANGED")
            if digest(read_bounded(self.path / name)) != self.files[name]:
                raise UnsafeInput("SNAPSHOT_CHANGED")


def build(source, destination):
    root = root_dir(source)
    target = destination.resolve()
    if target.is_relative_to(root):
        raise UnsafeInput("OUTPUT_INSIDE_SOURCE")
    target.mkdir(mode=0o700)
    files, original = {}, {}
    visited = total = skipped = 0
    stack = [root]
    while stack:
        folder = stack.pop()
        checked(folder)
        if not folder.resolve().is_relative_to(root):
            raise UnsafeInput("PATH_DENIED")
        for entry in folder.iterdir():
            visited += 1
            if visited > 4096:
                raise UnsafeInput("ENTRY_LIMIT")
            info = checked(entry)
            name = entry.relative_to(root).as_posix()
            lower = entry.name.lower()
            if (
                not safe_path(name)
                or lower in IGNORE
                or any(
                    p in lower
                    for p in (
                        "secret",
                        "credential",
                        "password",
                        "private_key",
                        "id_rsa",
                        ".env",
                        "access_token",
                    )
                )
            ):
                skipped += 1
                continue
            if stat.S_ISDIR(info.st_mode):
                stack.append(entry)
                continue
            if entry.suffix.lower() not in TEXT:
                skipped += 1
                continue
            if len(files) >= MAX_FILES:
                raise UnsafeInput("FILE_COUNT_LIMIT")
            raw = read_bounded(entry)
            total += len(raw)
            if total > MAX_BYTES:
                raise UnsafeInput("SNAPSHOT_LIMIT")
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                skipped += 1
                continue
            if "\0" in content:
                skipped += 1
                continue
            cleaned = redact(content).encode()
            if cleaned != content.encode() and entry.suffix.lower() == ".py":
                # 不将被脱敏改变语义的源码当成原程序执行。
                skipped += 1
                continue
            if len(cleaned) > MAX_FILE:
                raise UnsafeInput("FILE_LIMIT")
            out = target / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as stream:
                stream.write(cleaned)
            files[name] = digest(cleaned)
            original[name] = digest(raw)
    if not files:
        raise UnsafeInput("NO_SUPPORTED_INPUT")
    # 仅在宿主私有临时父目录下开放挂载子树给容器的非 root UID。
    if os.name == "posix":
        for item in target.rglob("*"):
            item.chmod(0o755 if item.is_dir() else 0o444)
        target.chmod(0o755)
    return Snapshot(root, target, files, original, skipped)
