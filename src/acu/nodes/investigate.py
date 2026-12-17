import re

from acu.journal import Journal
from acu.model import ModelClient, ToolCall
from acu.nodes.diagnose import code_blocks, problem_block
from acu.prompts import load_prompt
from acu.schemas import Problem, Ticket, ToolRun
from acu.state import TicketState
from acu.style import RULES, is_style_test
from acu.tools import SandboxError, ToolClient

MAX_ROUNDS = 3  # model answers per Problem
MAX_CALLS = 2  # tools per answer
ERROR_KIND = re.compile(r"AddressSanitizer: ([\w-]+)|runtime error: ([^\n]{,60})|(memory leaks)|: (" + "|".join(map(re.escape, RULES)) + ")")
CODE_LINE = re.compile(r"(?<![\w.-])(?!acu_)([\w.-]+\.c):(\d+)")


def describe(run: ToolRun) -> str:
    """One line for the Journal: the tool, the size of its program, its status, the kind of error and the student's line."""
    program = f" (programme de {len(run.test_code.splitlines())} lignes)" if run.test_code else ""
    parts = [f"{run.tool}{program} : {run.status}"]
    if kind := ERROR_KIND.search(run.output):
        parts.append(next(text for text in kind.groups() if text))
    if line := CODE_LINE.search(run.output):
        parts.append(f"{line[1]} ligne {line[2]}")
    return ", ".join(parts)


class Investigator:
    """Runs the student's code in the sandbox, for one Problem at a time. Both methods may raise SandboxError."""

    def __init__(self, client: ModelClient, tools: ToolClient, journal: Journal):
        self.client = client
        self.tools = tools
        self.journal = journal

    def _run_tool(self, number: int, call: ToolCall, ticket: Ticket, call_id: str | None) -> ToolRun:
        """Run one tool and log it. A refused call is a result like another: the model reads it and goes on."""
        test_code = str(call.arguments.get("test_code", ""))
        try:
            result = self.tools.call(call.name, call.arguments, ticket.code_files)
            run = ToolRun(problem=number, tool=call.name, status=result.status, test_code=test_code, output=result.output)
        except (PermissionError, ValueError) as e:
            # The name comes from the model, which may repeat the student's words: keep it short.
            run = ToolRun(problem=number, tool=call.name[:40], status="refused", test_code=test_code, output=str(e)[:200])
        status = "partial" if run.status == "refused" else "ok"
        self.journal.event("investigate", status, call_id, f"problème {number} : {describe(run)}")
        return run

    def compile(self, number: int, ticket: Ticket) -> ToolRun:
        """Compile the student's files, without any model call."""
        return self._run_tool(number, ToolCall("compile_code", {}), ticket, None)

    def check_style(self, number: int, ticket: Ticket) -> ToolRun:
        """Look for broken coding style rules, without any model call."""
        return self._run_tool(number, ToolCall("check_style", {}), ticket, None)

    def test(self, number: int, problem: Problem, ticket: Ticket, compilation: ToolRun) -> list[ToolRun]:
        """Let the model write and run small programs, until the bug is reproduced or the rounds are spent."""
        runs = []
        offered = [tool for tool in self.tools.discover() if tool["function"]["name"] == "run_test"]
        messages = [
            {"role": "system", "content": load_prompt("investigate")},
            {
                "role": "user",
                "content": f"{problem_block(problem)}\n\n{code_blocks(ticket)}\n\n<trace>\n{ticket.trace}\n</trace>\n\n"
                f'<compilation status="{compilation.status}">\n{compilation.output}\n</compilation>',
            },
        ]
        seen = []
        for _ in range(MAX_ROUNDS):
            result = self.client.choose_tools(messages, offered, ticket.id, "investigate")
            if result.status != "ok":
                self.journal.event(
                    "investigate", "error", result.call_id, f"problème {number} : {result.status}, pas de choix d'outil"
                )
                break
            calls = [call for call in result.value[:MAX_CALLS] if call not in seen]
            if not calls:  # the model is done, or asks for the same program again
                self.journal.event("investigate", "ok", result.call_id, f"problème {number} : fin de l'enquête")
                break
            seen += calls
            messages.append(
                {
                    "role": "assistant",
                    "tool_calls": [{"function": {"name": call.name, "arguments": call.arguments}} for call in calls],
                }
            )
            for call in calls:
                run = self._run_tool(number, call, ticket, result.call_id)
                runs.append(run)
                messages.append({"role": "tool", "tool_name": call.name, "content": f"status: {run.status}\n{run.output}"})
        return runs


def make_investigate_node(client: ModelClient, tools: ToolClient, journal: Journal):
    """
    Build the node of the fixed workflow: compile, then test, before the Diagnostic of every Problem.

    For a coding style failure, only the style is checked.
    """
    investigator = Investigator(client, tools, journal)

    def investigate(state: TicketState) -> dict:
        ticket = state["ticket"]
        runs = list(state["tool_runs"])  # not empty when the Assistant asks to treat a Problème annexe
        for number, problem in enumerate(state["problems"], start=1):
            if not problem.needs_diagnostic() or state["diagnostics"][number - 1] or not ticket.code_files:
                continue
            try:
                if is_style_test(problem.failed_test, ticket.trace):  # the behaviour of the code is not in question
                    runs.append(investigator.check_style(number, ticket))
                    continue
                # The compilation is always useful: the code decides it, not the model.
                compilation = investigator.compile(number, ticket)
                runs.append(compilation)
                runs += investigator.test(number, problem, ticket, compilation)
            except SandboxError as e:
                # The Diagnostic can still read the code, as in the base variant.
                journal.event("investigate", "error", summary=str(e))
                return {"tool_runs": [*runs, ToolRun(problem=number, tool="sandbox", status="unreachable")]}
        return {"tool_runs": runs}

    return investigate
