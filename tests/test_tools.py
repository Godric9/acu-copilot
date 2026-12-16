"""The MCP client: what the Agent may call, and with which files."""

import pytest
from mcp.server import MCPServer

from acu.sandbox import Execution
from acu.tools import SandboxError, ToolClient

FILES = {"a.c": "int f(void);\n"}


class FakeSandbox:
    """An MCP server in this process: replays scripted results, records the calls, and offers one tool too many."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []
        self.server = MCPServer("fake-sandbox")

        @self.server.tool()
        def compile_code(files: dict[str, str]) -> Execution:
            """Compile."""
            return self.answer("compile_code", files)

        @self.server.tool()
        def run_test(files: dict[str, str], test_code: str) -> Execution:
            """Run."""
            return self.answer("run_test", files, test_code)

        @self.server.tool()
        def delete_files(path: str) -> Execution:
            """Not for the Agent."""
            return self.answer("delete_files", path)

    def answer(self, *call):
        self.calls.append(call)
        return Execution(**self.results.pop(0))


def test_model_only_sees_the_allowed_tools_and_never_the_files():
    tools = [t["function"] for t in ToolClient(FakeSandbox().server).discover()]
    assert [t["name"] for t in tools] == ["compile_code", "run_test"]
    assert [list(t["parameters"]["properties"]) for t in tools] == [[], ["test_code"]]
    assert tools[1]["parameters"]["required"] == ["test_code"]


def test_student_files_replace_those_of_the_model():
    sandbox = FakeSandbox({"status": "ok", "output": "1"})
    result = ToolClient(sandbox.server).call("run_test", {"test_code": "x", "files": {"a.c": "forged"}}, FILES)
    assert result.status == "ok" and sandbox.calls == [("run_test", FILES, "x")]


def test_tool_out_of_the_list_is_never_sent():
    sandbox = FakeSandbox()
    with pytest.raises(PermissionError, match="delete_files"):
        ToolClient(sandbox.server).call("delete_files", {"path": "/"}, FILES)
    assert sandbox.calls == []


def test_missing_argument_is_refused():
    with pytest.raises(ValueError, match="refused"):
        ToolClient(FakeSandbox().server).call("run_test", {}, FILES)


def test_missing_sandbox_is_named(monkeypatch, tmp_path):
    monkeypatch.setattr("acu.tools.SOCKET", tmp_path / "nothing.sock")
    with pytest.raises(SandboxError, match="ne répond pas"):
        ToolClient().discover()
