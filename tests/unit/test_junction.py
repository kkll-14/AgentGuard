import sys

import pytest

from agentguard.sandbox.snapshot import UnsafeInput, build


@pytest.mark.skipif(sys.platform != "win32", reason="仅在 Windows 验证目录联接")
def test_windows_junction(tmp_path):
    import _winapi

    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    sentinel = outside / "sentinel.txt"
    sentinel.write_text("intact")
    _winapi.CreateJunction(str(outside), str(repo / "linked"))
    with pytest.raises(UnsafeInput, match="LINK_DENIED"):
        build(repo, tmp_path / "snapshot")
    assert sentinel.read_text() == "intact"
    assert not (tmp_path / "snapshot" / "linked" / "sentinel.txt").exists()
