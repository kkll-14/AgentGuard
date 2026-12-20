import os
import stat
from types import SimpleNamespace

import pytest

from agentguard.sandbox.snapshot import MAX_FILE, UnsafeInput, build, checked


def test_snapshot_and_change(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "example.log").write_text("error\napi_key=masked\n", encoding="utf-8")
    (root / "credentials.json").write_text("not for snapshot")
    (root / ".env").write_text("forbidden")
    (root / "test.py").write_text('password="sensitive"')
    shot = build(root, tmp_path / "snap")
    assert list(shot.files) == ["example.log"]
    assert "masked" not in (shot.path / "example.log").read_text()
    shot.verify()
    (root / "example.log").write_text("changed")
    with pytest.raises(UnsafeInput, match="SOURCE_CHANGED"):
        shot.verify()


def test_reparse_point_rejected():
    class Junction:
        def lstat(self):
            return SimpleNamespace(
                st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
            )

    with pytest.raises(UnsafeInput, match="LINK_DENIED"):
        checked(Junction())


def test_hardlink(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("untouched")
    os.link(sentinel, root / "copy.txt")
    with pytest.raises(UnsafeInput, match="SPECIAL_FILE"):
        build(root, tmp_path / "snap")
    assert sentinel.read_text() == "untouched"


def test_symlink(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    try:
        (root / "outside").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("系统未授权创建符号链接，保留 reparse 属性单测")
    with pytest.raises(UnsafeInput, match="LINK_DENIED"):
        build(root, tmp_path / "snap")


def test_size_and_overlap(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "file.txt").write_bytes(b"x" * (MAX_FILE + 1))
    with pytest.raises(UnsafeInput, match="FILE_LIMIT"):
        build(root, tmp_path / "snap")
    with pytest.raises(UnsafeInput, match="OUTPUT_INSIDE_SOURCE"):
        build(root, root / "snap")


@pytest.mark.parametrize("eol", [b"\n", b"\r\n"])
def test_preserve_python_bytes(tmp_path, eol):
    root = tmp_path / "repo"
    root.mkdir()
    raw = b"def test_works():" + eol + b"    assert True" + eol
    (root / "test.py").write_bytes(raw)
    snap = build(root, tmp_path / "copy")
    assert (snap.path / "test.py").read_bytes() == raw
    assert snap.original == snap.files
