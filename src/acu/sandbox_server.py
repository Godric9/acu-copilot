"""MCP server of the sandbox: the only door to the execution of the student's code."""

from typing import Annotated

import uvicorn
from mcp.server import MCPServer
from pydantic import Field

from acu import sandbox, style
from acu.sandbox import SOCKET, Execution

MAX_VIOLATIONS = 30  # given back to the Agent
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


@server.tool()
def check_style(files: Files) -> Execution:
    """Check 4 rules of the coding style (fun.length, fun.arg.count, decl.single, file.trailing), without running the code."""
    violations = style.check_style(files)
    output = "\n".join(str(v) for v in violations[:MAX_VIOLATIONS])
    return Execution(status="failed" if violations else "ok", output=output)


def main() -> None:
    SOCKET.unlink(missing_ok=True)  # left by a container that was killed
    # A Unix socket in a shared volume: this container needs no network at all.
    uvicorn.run(server.streamable_http_app(json_response=True, stateless_http=True), uds=str(SOCKET), log_level="warning")


if __name__ == "__main__":
    main()
