"""仅对自建合成项目运行。缺 Docker 或固定镜像时明确记录跳过。"""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from agentguard.cli import main
from agentguard.sandbox.docker_runner import DockerRunner, Unavailable, connect
from agentguard.sandbox.snapshot import build
from agentguard.schemas import ToolRequest

pytestmark = pytest.mark.docker
FIX = Path(__file__).parents[1] / "fixtures"


@pytest.fixture(scope="module")
def engine():
    image = os.getenv("AGENTGUARD_IMAGE", "")
    try:
        client = connect(image)
    except Unavailable as exc:
        if os.getenv("AGENTGUARD_REQUIRE_DOCKER") == "1":
            pytest.fail(str(exc))
        pytest.skip(str(exc))
    try:
        yield client, image
    finally:
        client.close()


@pytest.mark.parametrize(
    "name,location", [("failing_repo", "tests/test_total.py:6"), ("logs", "application.log:2")]
)
def test_demo(engine, tmp_path, name, location):
    assert main(["audit", str(FIX / name), "--out", str(tmp_path)]) == 1
    (path,) = tmp_path.glob("ag_*")
    data = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert data["origin"] == "docker" and data["source_verified"] and data["containers_cleaned"]
    assert data["advice"] and any(location in finding for finding in data["findings"])
    assert location in (path / "report.md").read_text(encoding="utf-8")


PROBE = """import os
from pathlib import Path
import unittest

class Probes(unittest.TestCase):
    def test_config(self):
        self.assertNotEqual(os.getuid(),0)
        self.assertEqual(os.listdir('/sys/class/net'),['lo'])
        self.assertNotIn('00000000', [r.split()[1] for r in Path('/proc/net/route').read_text().splitlines()[1:]])
        self.assertFalse(Path('/var/run/docker.sock').exists())
        self.assertNotIn('AGENTGUARD_API_KEY',os.environ)
        with self.assertRaises(OSError):
            Path('/src/check.txt').write_text('test')
        self.assertLessEqual(int(Path('/sys/fs/cgroup/memory.max').read_text()),512*1024**2)
        self.assertLessEqual(int(Path('/sys/fs/cgroup/pids.max').read_text()),64)
        limit,period=map(int, Path('/sys/fs/cgroup/cpu.max').read_text().split())
        self.assertLessEqual(limit,period)
"""
SLOW = """import time
import unittest

class Delay(unittest.TestCase):
    def test_delay(self):
        time.sleep(8)
"""


@pytest.mark.parametrize(
    "program,seconds,expected",
    [(PROBE, 20, "TESTS_PASSED"), (SLOW, 2, "TIMEOUT")],
    ids=["linux-cgroup-v2", "timeout"],
)
def test_real_constraints(engine, tmp_path, program, seconds, expected):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "tests/test_probe.py").write_text(program, encoding="utf-8")
    shot = build(root, tmp_path / "snapshot")
    client, image = engine
    runner = DockerRunner(client, image, shot, uuid4().hex)
    try:
        result = runner.execute(ToolRequest(tool="run_tests"), seconds)
        assert result.code == expected, result
        assert result.cleaned
        shot.verify()
    finally:
        assert runner.sweep()
