"""Seam 2: the tools as an MCP client sees them, with real gcc."""

import os

import anyio
import pytest
from mcp import Client

from acu.sandbox_server import server


def call(name, arguments):
    async def run():
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return anyio.run(run)


def test_client_discovers_the_tools():
    async def run():
        async with Client(server) as client:
            return (await client.list_tools()).tools

    tools = {tool.name: tool for tool in anyio.run(run)}
    assert set(tools) == {"compile_code", "run_test"}
    assert all(tool.description for tool in tools.values())
    assert tools["run_test"].input_schema["required"] == ["files", "test_code"]


@pytest.mark.skipif("ACU_IN_SANDBOX" not in os.environ, reason="docker compose run --rm test-sandbox")
def test_call_returns_a_structured_result():
    result = call("run_test", {"files": {"a.c": "int f(void) { return 0; }\n"}, "test_code": "int main(void) { return f(); }"})
    assert not result.is_error and result.structured_content == {"status": "ok", "output": ""}


def test_wrong_call_is_an_error_and_not_a_crash():
    assert call("run_test", {"files": {"../a.c": ""}, "test_code": ""}).is_error
    assert call("delete_everything", {}).is_error
