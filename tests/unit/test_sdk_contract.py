from types import SimpleNamespace
from unittest.mock import Mock

from docker.models.containers import ContainerCollection

from agentguard.sandbox.docker_runner import options


def test_docker_sdk_serializes_hard_limits(tmp_path):
    client = Mock()
    client.api._version = "1.45"
    client.api.create_container.return_value = {"Id": "fixture"}
    collection = ContainerCollection(client)
    collection.get = Mock()
    collection.create(
        "sha256:" + "a" * 64, command=["{}"], **options(SimpleNamespace(path=tmp_path), "unit")
    )
    payload = client.api.create_container.call_args.kwargs
    host = payload["host_config"]
    assert host["NetworkMode"] == "none"
    assert host["ReadonlyRootfs"] is True
    assert host["Memory"] == 512 * 1024 * 1024
    assert host["NanoCpus"] == 10**9
    assert host["PidsLimit"] == 64
    assert host["Mounts"][0]["ReadOnly"]
