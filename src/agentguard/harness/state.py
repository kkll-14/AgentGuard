from dataclasses import dataclass, field


@dataclass
class RunState:
    status: str = "running"
    test_status: str = "not_run"
    findings: list[str] = field(default_factory=list)
    advice: str = ""
    reason: str = ""
    source_verified: bool = False
    containers_cleaned: bool = False

    review: str = "not_reviewed"
