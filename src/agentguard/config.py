from pathlib import Path

import yaml

from agentguard.tools.registry import TOOLS


def policy_path():
    root = Path(__file__).resolve()
    path = root.with_name("default.yaml")
    if not path.is_file():
        path = root.parents[2] / "policies" / "default.yaml"
    return path


def load_policy():
    spec = yaml.safe_load(policy_path().read_text(encoding="utf-8"))
    if spec["version"] != 1:
        raise ValueError("POLICY_VERSION")
    return TOOLS.intersection(spec["allow"]).difference(spec["deny"])
