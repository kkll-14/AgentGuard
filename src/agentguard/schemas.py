"""工具参数只允许数据字段。没有 cmd、env、镜像或挂载参数。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    tool: Literal["list_files", "read_file", "search_text", "run_tests"]
    path: str | None = Field(default=None, min_length=1, max_length=240)
    query: str | None = Field(default=None, min_length=1, max_length=128)
    start: int = Field(default=1, ge=1, le=100000)
    count: int = Field(default=60, ge=1, le=120)

    @model_validator(mode="after")
    def check_fields(self):
        allowed = {"read_file": {"path", "start", "count"}, "search_text": {"query"}}.get(
            self.tool, set()
        )
        if (self.model_fields_set - {"tool"}) - allowed:
            raise ValueError("工具参数不匹配")
        if self.tool == "read_file" and not self.path or self.tool == "search_text" and not self.query:
            raise ValueError("工具缺少参数")
        return self


class ToolResult(BaseModel):
    status: Literal["ok", "tests", "fault", "denied"]
    code: str
    output: str = ""
    exit_code: int | None = None
    output_bytes: int = 0
    truncated: bool = False
    cleaned: bool | None = None
