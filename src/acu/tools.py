"""MCP client of the sandbox. The only way for the Agent to run the student's code."""

from collections.abc import Callable
from contextlib import asynccontextmanager

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from acu.sandbox import COMPILE_TIMEOUT_S, RUN_TIMEOUT_S, SOCKET, Execution

ALLOWED = ("compile_code", "run_test", "check_style")
URL = "http://localhost:8000/mcp"  # only for the Host header: the requests go through the Unix socket
TIMEOUT_S = 3 * (COMPILE_TIMEOUT_S + RUN_TIMEOUT_S)  # the sandbox runs one program at a time


class SandboxError(ConnectionError):
    """The sandbox does not answer."""


class ToolClient:
    """
    Discovers the tools of the sandbox and calls them.

    Two limits hold whatever the model answers: only the tools of ALLOWED can be
    called, and the student's files are added here, so the model cannot change them.
    """

    def __init__(self, server=None):
        self.server = server  # an MCP server in this process, for the tests; None for the real sandbox

    @asynccontextmanager
    async def _connect(self):
        if self.server:
            async with Client(self.server) as client:
                yield client
            return
        transport = httpx2.AsyncHTTPTransport(uds=str(SOCKET))
        async with httpx2.AsyncClient(transport=transport, timeout=TIMEOUT_S) as http:
            async with Client(streamable_http_client(URL, http_client=http)) as client:
                yield client

    def _run(self, action: Callable):
        """Open a session, run the action and close it: the graph is synchronous."""

        async def run():
            async with self._connect() as client:
                return await action(client)

        try:
            return anyio.run(run)
        except Exception as e:
            raise SandboxError(f"la sandbox ne répond pas ({type(e).__name__})") from e

    def discover(self) -> list[dict]:
        """Return the allowed tools in the format of Ollama, without the files argument: the model never sends them."""
        tools = self._run(lambda client: client.list_tools()).tools
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": {
                        "type": "object",
                        "properties": {k: v for k, v in tool.input_schema["properties"].items() if k != "files"},
                        "required": [k for k in tool.input_schema.get("required", []) if k != "files"],
                    },
                },
            }
            for tool in tools
            if tool.name in ALLOWED
        ]

    def call(self, name: str, arguments: dict, files: dict[str, str]) -> Execution:
        """
        Call one tool on the student's files.

        Raises:
            PermissionError: the tool is not in ALLOWED. Nothing is sent.
            ValueError: the sandbox refused the arguments.
            SandboxError: the sandbox does not answer.
        """
        if name not in ALLOWED:
            raise PermissionError(f"tool not allowed: {name}")
        result = self._run(lambda client: client.call_tool(name, {**arguments, "files": files}))
        if result.is_error:
            raise ValueError("the sandbox refused the arguments")
        return Execution.model_validate(result.structured_content)
