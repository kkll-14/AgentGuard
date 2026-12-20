from agentguard.schemas import ToolRequest

TOOLS = frozenset({"list_files", "read_file", "search_text", "run_tests"})


def worker_args(request: ToolRequest) -> list[str]:
    return [request.model_dump_json(exclude_unset=True)]
