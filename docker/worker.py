"""此文件只作为镜像入口。容器内无模型、策略文件、Docker 客户端或网络授权。"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path("/src")


def main():
    if not Path("/.dockerenv").exists() or Path.cwd() != ROOT:
        return 70
    req = json.loads(sys.argv[1])
    tool = req["tool"]
    if tool == "run_tests":
        sys.path.insert(0, str(ROOT))
        suite = unittest.defaultTestLoader.discover("/src/tests", pattern="test_*.py")
        if not suite.countTestCases():
            return 5
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if result.errors or result.unexpectedSuccesses or result.testsRun == len(result.skipped):
            return 2
        if result.failures:
            print("AGENTGUARD:ASSERTION_FAILURE")
            return 1
        print("AGENTGUARD:TESTS_OK")
        return 0
    if tool == "read_file":
        file = (ROOT / req["path"]).resolve(strict=True)
        if not file.is_relative_to(ROOT) or not file.is_file():
            return 3
        begin = req.get("start", 1)
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            if begin <= number < begin + req.get("count", 60):
                print(f"{req['path']}:{number}:{line[:500]}")
        return 0
    if tool not in ("list_files", "search_text"):
        return 4
    for file in sorted(ROOT.rglob("*")):
        if not file.is_file() or file.is_symlink():
            continue
        name = file.relative_to(ROOT).as_posix()
        if tool == "list_files":
            print(name)
            continue
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            if req["query"].casefold() in line.casefold():
                print(f"{name}:{number}:{line[:500]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
