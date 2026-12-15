from acu.journal import Journal
from acu.model import ModelClient
from acu.prompts import load_prompt
from acu.schemas import Diagnostic, Problem, Ticket
from acu.state import TicketState
from acu.ticket import numerate


def problem_block(problem: Problem) -> str:
    """Describe the problem to debug, so the model starts from the test the student asks about."""
    test = problem.failed_test or "aucun test précis"
    return f"<problem>\ncategory: {problem.category}\nfailed test: {test}\nquestion: {problem.summary}\n</problem>"


def code_blocks(ticket: Ticket) -> str:
    """Every attached .c file, numbered, each in its own <code> tag."""
    return "\n\n".join(f'<code file="{name}">\n{numerate(code)}\n</code>' for name, code in ticket.code_files.items())


def make_diagnose_node(client: ModelClient, journal: Journal):
    """Build the node that asks the model where the bug is, once per Problem that needs a Diagnostic."""

    def diagnose(state: TicketState) -> dict:
        ticket = state["ticket"]
        diagnostics = list(state["diagnostics"])

        for i, problem in enumerate(state["problems"]):
            if not problem.needs_diagnostic():
                continue
            label = f"problème {i + 1}"
            if not ticket.code_files:
                journal.event("diagnose", "error", None, f"{label} : aucun fichier .c joint")
                continue
            messages = [
                {"role": "system", "content": load_prompt("diagnose")},
                {
                    "role": "user",
                    "content": f"{problem_block(problem)}\n\n{code_blocks(ticket)}\n\n<trace>\n{ticket.trace}\n</trace>",
                },
            ]
            result = client.call(messages, Diagnostic, ticket.id, "diagnose", think=True)

            if result.status == "ok":
                d = result.value
                journal.event("diagnose", "ok", result.call_id, f"{label} : {d.function}, ligne {d.line}, {d.error_type}")
                diagnostics[i] = d
            else:
                # First line only: a ValidationError can quote the model's whole answer.
                journal.event("diagnose", "error", result.call_id, f"{label} : {result.status} : {result.error.splitlines()[0]}")
        return {"diagnostics": diagnostics}

    return diagnose
