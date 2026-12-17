from acu.journal import Journal
from acu.model import ModelClient
from acu.nodes.diagnose import make_diagnoser, problem_block
from acu.nodes.investigate import Investigator
from acu.prompts import load_prompt
from acu.schemas import ExecutionPlan, Plan, PlanStep, Problem, Ticket, ToolRun
from acu.state import TicketState
from acu.style import is_style_test
from acu.tools import SandboxError, ToolClient

MAX_PLANS = 3  # plans asked to the model before the fixed one


def fixed_plan(numbers: list[int], actions: tuple[str, ...], reason: str) -> Plan:
    """The same actions for every Problem to debug: no choice left to the model."""
    return Plan(reason=reason, steps=[PlanStep(action=a, problem=n) for n in numbers for a in actions])


def with_diagnoses(plan: ExecutionPlan, numbers: list[int]) -> Plan:
    """Add the diagnose step of every Problem, right after its last execution. The Problems that need none come first."""
    last = {step.problem: i for i, step in enumerate(plan.steps)}
    steps = [PlanStep(action="diagnose", problem=n) for n in numbers if n not in last]
    for i, step in enumerate(plan.steps):
        steps.append(PlanStep(action=step.action, problem=step.problem))
        if last[step.problem] == i:
            steps.append(PlanStep(action="diagnose", problem=step.problem))
    return Plan(reason=plan.reason, steps=steps)


def check_plan(plan: ExecutionPlan, numbers: list[int]) -> list[str]:
    """
    Return every reason to refuse the plan, precise enough for the model to fix it. Empty when the plan can run.

    The schema has already refused the actions out of the list. This checks what a schema cannot: known Problems,
    no repeated step, and a compilation before the tests.
    """
    errors = []
    done = set()
    for position, step in enumerate(plan.steps, start=1):
        label = f"étape {position} ({step.action}, problème {step.problem})"
        if step.problem not in numbers:
            errors.append(f"{label} : problème inconnu ou sans bug à chercher, choisis parmi {numbers}")
        elif (step.action, step.problem) in done:
            errors.append(f"{label} : déjà dans le plan")
        elif step.action == "run_tests" and ("compile_code", step.problem) not in done:
            errors.append(f"{label} : demande compile_code avant, pour le même problème")
        done.add((step.action, step.problem))
    return errors


def step_label(position: int, step: PlanStep) -> str:
    """The same text when a step is planned and when it is done: the Journal pairs them."""
    return f"étape {position} : {step.action}, problème {step.problem}"


def make_plan_node(client: ModelClient, journal: Journal):
    """Build the node that asks the model for a plan, and lets only a valid one through."""

    def choose(ticket: Ticket, problems: list[Problem], numbers: list[int]) -> tuple[Plan | None, str | None, int]:
        """
        Ask for a plan until it is valid, at most MAX_PLANS times.

        Return it (None without a valid plan) with the id of its model call and the number of refused plans.
        """
        blocks = "\n\n".join(f"Problème {n}\n{problem_block(problems[n - 1])}" for n in numbers)
        files = ", ".join(f"{name} ({len(code.splitlines())} lignes)" for name, code in ticket.code_files.items())
        question = f"{blocks}\n\n<files>{files}</files>\n\n<trace>\n{ticket.trace}\n</trace>"
        errors = []
        refused = 0
        for _ in range(MAX_PLANS):
            content = question + (f"\n\n<errors>\n{'\n'.join(errors)}\n</errors>" if errors else "")
            messages = [{"role": "system", "content": load_prompt("plan")}, {"role": "user", "content": content}]
            result = client.call(messages, ExecutionPlan, ticket.id, "plan", think=False)
            if result.status != "ok":
                journal.event("plan", "error", result.call_id, f"{result.status}, pas de plan du modèle")
                break
            errors = check_plan(result.value, numbers)
            if not errors:
                return with_diagnoses(result.value, numbers), result.call_id, refused
            refused += 1
            journal.event("plan", "retry", result.call_id, f"plan refusé, rien n'est exécuté : {' ; '.join(errors)}")
        journal.event("plan", "partial", None, "plan fixe à la place")
        return None, None, refused

    def plan(state: TicketState) -> dict:
        ticket, problems = state["ticket"], state["problems"]
        # A Problem already has its Diagnostic when the Assistant asks to treat a Problème annexe.
        numbers = [i for i, p in enumerate(problems, start=1) if p.needs_diagnostic() and not state["diagnostics"][i - 1]]
        # A coding style failure leaves nothing to choose: its steps are added by the code.
        style = [n for n in numbers if ticket.code_files and is_style_test(problems[n - 1].failed_test, ticket.trace)]
        numbers = [n for n in numbers if n not in style]
        source, call_id, refused = "code", None, 0
        if not numbers:
            chosen = fixed_plan([], (), "Aucun bug à chercher.")
            if not style:
                journal.event("plan", "ok", None, "rien à déboguer, aucune étape")
        elif not ticket.code_files:  # nothing to run: the Diagnostic will say so
            chosen = fixed_plan(numbers, ("diagnose",), "Aucun fichier .c joint.")
        else:
            chosen, call_id, refused = choose(ticket, problems, numbers)
            source = "model" if chosen else "fixed"
            chosen = chosen or fixed_plan(numbers, ("compile_code", "run_tests", "diagnose"), "Plan fixe : aucun plan valide du modèle.")
        style_steps = [PlanStep(action=a, problem=n) for n in style for a in ("check_style", "diagnose")]
        chosen = chosen.model_copy(update={"steps": [*style_steps, *chosen.steps]})
        for position, step in enumerate(chosen.steps, start=1):
            journal.event("plan", "ok", call_id, step_label(position, step))
        return {"plan": chosen, "plan_source": source, "plans_refused": refused, "steps_done": 0}

    return plan


def make_execute_node(client: ModelClient, tools: ToolClient, journal: Journal):
    """Build the node that runs the next step of the plan. The graph comes back to it until the plan is done."""
    investigator = Investigator(client, tools, journal)
    diagnose = make_diagnoser(client, journal)

    def investigate(state: TicketState, step: PlanStep) -> list[ToolRun]:
        """Run one step in the sandbox and return its results."""
        number = step.problem
        if any(run.status == "unreachable" for run in state["tool_runs"]):
            return []  # already known: do not wait for it again
        try:
            if step.action == "check_style":
                return [investigator.check_style(number, state["ticket"])]
            if step.action == "compile_code":
                return [investigator.compile(number, state["ticket"])]
            # check_plan guarantees this compilation
            compilation = next(r for r in state["tool_runs"] if (r.problem, r.tool) == (number, "compile_code"))
            return investigator.test(number, state["problems"][number - 1], state["ticket"], compilation)
        except SandboxError as e:
            # The Diagnostic can still read the code, as in the base variant.
            journal.event("investigate", "error", summary=str(e))
            return [ToolRun(problem=number, tool="sandbox", status="unreachable")]

    def execute(state: TicketState) -> dict:
        position = state["steps_done"] + 1
        step = state["plan"].steps[position - 1]
        if step.action == "diagnose":
            diagnostics = list(state["diagnostics"])
            diagnostics[step.problem - 1] = diagnose(state, step.problem)
            failed = diagnostics[step.problem - 1] is None
            update = {"diagnostics": diagnostics}
        else:
            runs = [*state["tool_runs"], *investigate(state, step)]
            failed = any(run.status == "unreachable" for run in runs)
            update = {"tool_runs": runs}
        journal.event("execute", "error" if failed else "ok", None, step_label(position, step))
        return {**update, "steps_done": position}

    return execute


def after_plan(state: TicketState) -> str:
    """Go to the next step of the plan, or to the Draft when the plan is done."""
    return "execute" if state["steps_done"] < len(state["plan"].steps) else "draft"
