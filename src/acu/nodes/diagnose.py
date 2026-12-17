from acu.history import earlier_answer
from acu.journal import Journal
from acu.model import ModelClient
from acu.prompts import load_prompt
from acu.schemas import Diagnostic, Problem, Ticket, ToolRun
from acu.state import TicketState
from acu.style import Violation
from acu.ticket import numerate


def problem_block(problem: Problem) -> str:
    """Describe the problem to debug, so the model starts from the test the student asks about."""
    test = problem.failed_test or "aucun test précis"
    return f"<problem>\ncategory: {problem.category}\nfailed test: {test}\nquestion: {problem.summary}\n</problem>"


def code_blocks(ticket: Ticket) -> str:
    """Every attached .c file, numbered, each in its own <code> tag."""
    return "\n\n".join(f'<code file="{name}">\n{numerate(code)}\n</code>' for name, code in ticket.code_files.items())


def execution_blocks(runs: list[ToolRun]) -> str:
    """What the sandbox showed about one Problem: nothing when the code was not run."""
    blocks = []
    for run in runs:
        test = f"<test_program>\n{run.test_code}\n</test_program>\n" if run.test_code else ""
        blocks.append(f'<execution tool="{run.tool}" status="{run.status}">\n{test}{run.output}\n</execution>')
    return "\n\n".join(blocks)


def useful_runs(runs: list[ToolRun], number: int) -> list[ToolRun]:
    """The executions of one Problem that say something about the student's code."""
    return [
        run
        for run in runs
        if run.problem == number
        and run.status not in ("refused", "unreachable")
        # An error in the model's own program: the student's errors are in the result of compile_code.
        and (run.tool, run.status) != ("run_test", "compile_error")
    ]


def style_violations(runs: list[ToolRun], number: int) -> list[Violation]:
    """The broken coding style rules found for one Problem. Empty when its test is not about the style."""
    return [v for run in runs if (run.problem, run.tool) == (number, "check_style") for v in Violation.parse(run.output)]


def make_diagnoser(client: ModelClient, journal: Journal):
    """Build the function that asks the model where the bug of one Problem is."""

    def diagnose_problem(state: TicketState, number: int) -> Diagnostic | None:
        """Return the Diagnostic of the Problem at this position, from 1. None when there is no code or no valid answer."""
        ticket, problem = state["ticket"], state["problems"][number - 1]
        label = f"problème {number}"
        if not ticket.code_files:
            journal.event("diagnose", "error", None, f"{label} : aucun fichier .c joint")
            return None
        if violations := style_violations(state["tool_runs"], number):
            first = violations[0]  # the Draft cites them all
            journal.event("diagnose", "ok", None, f"{label} : {first.rule}, {first.file} ligne {first.line}, sans appel au modèle")
            return Diagnostic(
                file=first.file, function=first.function, line=first.line, error_type="coding-style",
                explanation=f"Règles enfreintes : {', '.join(sorted({v.rule for v in violations}))}.",
            )
        system = load_prompt("diagnose")
        question = f"{problem_block(problem)}\n\n{code_blocks(ticket)}\n\n<trace>\n{ticket.trace}\n</trace>"
        if runs := useful_runs(state["tool_runs"], number):
            system += load_prompt("diagnose_tools")
            question += f"\n\n{execution_blocks(runs)}"
        if earlier := earlier_answer(state["history"], problem):
            system += load_prompt("diagnose_reopened")
            question += earlier
        messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
        result = client.call(messages, Diagnostic, ticket.id, "diagnose", think=True)

        if result.status == "ok":
            d = result.value
            journal.event("diagnose", "ok", result.call_id, f"{label} : {d.function}, ligne {d.line}, {d.error_type}")
            return d
        # First line only: a ValidationError can quote the model's whole answer.
        journal.event("diagnose", "error", result.call_id, f"{label} : {result.status} : {result.error.splitlines()[0]}")
        return None

    return diagnose_problem


def make_diagnose_node(client: ModelClient, journal: Journal):
    """Build the node of the fixed workflow: one Diagnostic per Problem that needs it."""
    diagnose_problem = make_diagnoser(client, journal)

    def diagnose(state: TicketState) -> dict:
        return {
            "diagnostics": [
                # Already done when the Assistant asks to treat a Problème annexe.
                done or (diagnose_problem(state, i) if p.needs_diagnostic() else None)
                for i, (p, done) in enumerate(zip(state["problems"], state["diagnostics"]), start=1)
            ]
        }

    return diagnose
