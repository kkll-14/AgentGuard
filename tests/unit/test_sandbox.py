from time import sleep
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agentguard.sandbox import limits
from agentguard.sandbox.docker_runner import DockerRunner, Unavailable, connect, options
from agentguard.schemas import ToolRequest


@pytest.fixture
def pair(tmp_path):
    client = Mock()
    container = client.containers.create.return_value
    container.logs.return_value = iter([b"ok"])
    container.wait.return_value = {"StatusCode": 0}
    container.attrs = {"State": {"OOMKilled": False}}
    return DockerRunner(
        client, "sha256:" + "f" * 64, SimpleNamespace(path=tmp_path), "fake-run"
    ), container


def test_configuration(tmp_path):
    spec = options(SimpleNamespace(path=tmp_path), "test")
    assert spec["network_mode"] == "none" and spec["read_only"]
    assert spec["cap_drop"] == ["ALL"] and spec["security_opt"] == ["no-new-privileges:true"]
    assert spec["user"] == "65534:65534" and not spec["privileged"]
    assert spec["mem_limit"] == spec["memswap_limit"] == 512 * 1024**2
    assert spec["pids_limit"] == 64 and spec["nano_cpus"] == 10**9
    (mount,) = spec["mounts"]
    assert mount["ReadOnly"] and mount["Target"] == "/src" and mount["Source"] == str(tmp_path)
    assert not {"environment", "devices", "ports", "volumes"} & spec.keys()


def test_normal(pair):
    runner, item = pair
    r = runner.execute(ToolRequest(tool="list_files"), 10)
    assert r.status == "ok" and r.output == "ok" and r.cleaned
    item.remove.assert_called_once_with(force=True, v=True)


@pytest.mark.parametrize(
    "code,message,status",
    [
        (1, b"AGENTGUARD:ASSERTION_FAILURE", "tests"),
        (1, b"broken", "fault"),
        (0, b"AGENTGUARD:TESTS_OK", "ok"),
        (0, b"", "fault"),
        (2, b"error", "fault"),
    ],
)
def test_semantics(pair, code, message, status):
    runner, item = pair
    item.logs.return_value = iter([message])
    item.wait.return_value = {"StatusCode": code}
    assert runner.execute(ToolRequest(tool="run_tests"), 5).status == status


def test_overflow(pair):
    runner, item = pair
    item.logs.return_value = iter([b"x" * limits.OUTPUT, b"z"])
    result = runner.execute(ToolRequest(tool="list_files"), 10)
    assert result.code == "OUTPUT_LIMIT" and result.truncated and result.cleaned
    item.kill.assert_called()


def test_timeout(pair):
    runner, item = pair

    def slow():
        sleep(0.22)
        yield b"late"

    item.logs.return_value = slow()
    result = runner.execute(ToolRequest(tool="list_files"), 0.04)
    assert result.code == "TIMEOUT" and result.cleaned
    item.kill.assert_called()


def test_failure_cleanup(pair):
    runner, item = pair
    item.start.side_effect = OSError
    assert runner.execute(ToolRequest(tool="list_files"), 5).cleaned
    item.remove.side_effect = OSError
    assert runner.execute(ToolRequest(tool="list_files"), 5).code == "CLEANUP_FAILED"


def test_memory(pair):
    runner, item = pair
    item.attrs["State"]["OOMKilled"] = True
    assert runner.execute(ToolRequest(tool="list_files"), 10).code == "MEMORY_LIMIT"


def test_identity(monkeypatch):
    client = Mock()
    client.info.return_value = {"OSType": "linux"}
    monkeypatch.setattr("agentguard.sandbox.docker_runner.docker.DockerClient", lambda **kw: client)
    with pytest.raises(Unavailable, match="IMAGE_ID_REQUIRED"):
        connect("latest")
    client.images.pull.assert_not_called()
