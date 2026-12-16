"""MCP server of the sandbox: the only door to the execution of the student's code."""

import os
from pathlib import Path
from typing import Annotated

import uvicorn
from mcp.server import MCPServer
from pydantic import Field

from acu import sandbox
from acu.sandbox import Execution

SOCKET = Path(os.environ.get("ACU_SANDBOX_SOCKET", "/run/acu/sandbox.sock"))
server = MCPServer("acu-sandbox")

Files = Annotated[dict[str, str], Field(description="The student's .c files: name and content.")]
TestCode = Annotated[
    str,
    Field(
        description="A complete C program with its #include lines and a main(). "
        "The student's files are already included before it: call their functions, never copy or redefine them."
    ),
]


@server.tool()
def compile_code(files: Files) -> Execution:
    """Compile the student's files with gcc -Wall -Wextra -Werror -std=c99 and return the errors."""
    return sandbox.compile_code(files)


@server.tool()
def run_test(files: Files, test_code: TestCode) -> Execution:
    """
    Run a small C program that calls the student's functions, and return what it prints.

    Invalid memory accesses, memory leaks and integer overflows are detected, with their line in the student's file.
    """
    return sandbox.run_test(files, test_code)


def main() -> None:
    SOCKET.unlink(missing_ok=True)  # left by a container that was killed
    # A Unix socket in a shared volume: this container needs no network at all.
    uvicorn.run(server.streamable_http_app(json_response=True, stateless_http=True), uds=str(SOCKET), log_level="warning")


if __name__ == "__main__":
    main()
