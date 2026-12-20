import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from agentguard.tools.files import redact


class RunLog:
    def __init__(self, base: Path):
        self.run_id = "ag_" + uuid4().hex
        self.path = base / self.run_id
        (self.path / "evidence").mkdir(parents=True, mode=0o700)
        self.history = []
        self.offset = 0
        self.origin = "simulation"
        self.snapshot_id = ""

    @classmethod
    def reopen(cls, folder, rows, origin, snapshot_id):
        obj = cls.__new__(cls)
        obj.path = folder
        obj.run_id = folder.name
        obj.history = rows
        obj.offset = len(rows)
        obj.origin = origin
        obj.snapshot_id = snapshot_id
        return obj

    def save(self, name, data):
        dest = self.path / name
        tmp = dest.with_suffix(".tmp")
        with tmp.open("x", encoding="utf-8") as out:
            out.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        tmp.replace(dest)

    def emit(self, event, **fields):
        row = dict(run_id=self.run_id, time=datetime.now(UTC).isoformat(), event=event, **fields)
        row = {key: redact(v)[:300] if isinstance(v, str) else v for key, v in row.items()}
        with (self.path / "events.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.history.append(row)
        if event == "finish" and self.origin == "docker":
            from .exporter import enqueue

            enqueue(self.history[self.offset :])
