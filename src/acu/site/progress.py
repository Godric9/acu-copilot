"""The Agent drawn as a graph, and what each moment of a processing looks like on it."""

from datetime import datetime
from functools import cache
from html import escape

from acu.graph import build_graph
from acu.journal import RARE_STEPS, STEPS
from acu.process import CONFIGURATIONS

LABELS = {
    "read": "Lecture", "netiquette": "Nétiquette", "netiquette_review": "Politesse", "classify": "Tri", "plan": "Plan", "execute": "Exécution",
    "investigate": "Sandbox", "diagnose": "Diagnostic", "recall": "Mémoire", "draft": "Brouillon", "critique": "Critique", "prepare": "Dossier", "validate": "Assistant",
    "write": "Réponse", "reject": "Rejet",
}  # fmt: skip
CODE = ("read", "netiquette", "recall", "prepare", "write", "reject")  # no model call in these
STEP, WIDTH, HEIGHT, MIDDLE = 112, 88, 36, 66  # the drawing, in SVG units


def agent_graph(configuration: str, saver=None):
    """The graph of a configuration, to look at it: without a model it cannot run."""
    level = CONFIGURATIONS.index(configuration)
    return build_graph(
        None, None, checkpointer=saver, tools=object() if level >= 1 else None, critique=level >= 2, planner=level >= 3, memory=level >= 4
    )


@cache
def shape(configuration: str) -> tuple[list[str], list[tuple[str, str]]]:
    """The nodes and the edges of the real graph: the drawing cannot show an Agent that does not exist."""
    graph = agent_graph(configuration).get_graph()
    nodes = [step for step in (*STEPS, "reject") if step in graph.nodes]
    return nodes, sorted((e.source, e.target) for e in graph.edges if e.source in nodes and e.target in nodes)


def node_of(step: str, configuration: str) -> str:
    """The node that logged this step. The planner investigates and diagnoses inside "execute"."""
    if step == "side":
        return "validate"
    return step if step in shape(configuration)[0] else "execute"


def node_states(events: list[dict], configuration: str, active: str | None) -> dict[str, str]:
    """
    The state of every node after these events: ok, partial, error, retry, active, skipped or todo.

    Of several events on a node, the worst one counts, except a retry that ended well.
    """
    nodes, _ = shape(configuration)
    order = {"ok": 0, "partial": 1, "error": 2}
    states: dict[str, str] = {}
    for e in events:
        node = node_of(e["step"], configuration)
        if e["step"] == "side":  # the steps after the Classification start again
            states = {n: s for n, s in states.items() if nodes.index(n) <= nodes.index("classify")}
            continue
        if e["status"] == "retry" or states.get(node) in (None, "retry") or order[e["status"]] > order[states[node]]:
            states[node] = e["status"]
    last = len(nodes) if states.keys() & {"reject", "write"} else max(map(nodes.index, states), default=-1)
    if active:
        states[active] = "active"
    passed = "netiquette_review" in states  # the Rejet comes last in the list, but it can no longer happen
    return {n: states.get(n, "skipped" if i < last or "reject" in states or (n == "reject" and passed) else "todo") for i, n in enumerate(nodes)}


def walked_edges(events: list[dict], configuration: str, active: str | None) -> list[str]:
    """The edges already followed, as "source-target"."""
    nodes, edges = shape(configuration)
    path = [e["step"] if e["step"] != "side" else "validate" for e in events]
    path = [step for step in path if step in nodes] + ([active] if active else [])
    return sorted({f"{a}-{b}" for a, b in zip(path, path[1:]) if (a, b) in edges})


def step_name(step: str) -> str:
    return STEPS.get(step) or RARE_STEPS[step]


def moment(events: list[dict], configuration: str, active: str | None) -> dict:
    """What the page shows after these events. The browser only copies it: the same data serves the live view and the replay."""
    said = f"{step_name(events[-1]['step'])} : {events[-1]['summary'] or 'fait'}" if events else ""
    return {
        "nodes": node_states(events, configuration, active),
        "walked": walked_edges(events, configuration, active),
        "doing": step_name(active) if active else "",
        "said": said,
        "count": len(events),
    }


def replay(events: list[dict], configuration: str, waiting: bool = False) -> list[dict]:
    """
    Every moment of a past processing, with its time in seconds since the first event.

    The time that the Assistant took to decide is left out: it says nothing about the Agent.
    """
    moments, clock, previous = [], 0.0, None
    for i, e in enumerate(events):
        time = datetime.fromisoformat(e["timestamp"])
        if previous and e["step"] not in ("validate", "side"):
            clock += (time - previous).total_seconds()
        previous = time
        following = node_of(events[i + 1]["step"], configuration) if i + 1 < len(events) else "validate" if waiting else None
        moments.append({"at": round(clock, 2), **moment(events[: i + 1], configuration, following)})
    return moments


def edge_svg(source: str, target: str, x: dict[str, float], order: list[str], walked: bool) -> str:
    """A straight line to the next node, an arc above to skip nodes, an arc below to come back."""
    top, bottom = MIDDLE - HEIGHT / 2, MIDDLE + HEIGHT / 2
    a, b = x[source], x[target]
    gap = order.index(target) - order.index(source) if target != "reject" else None
    if gap is None:
        line, head = f"M{a} {bottom}V{bottom + 27}", (a, bottom + 34, 90)
    elif gap == 1:
        line, head = f"M{a + WIDTH / 2} {MIDDLE}H{b - WIDTH / 2 - 7}", (b - WIDTH / 2, MIDDLE, 0)
    elif gap == 0:
        line, head = f"M{a + 14} {top}C{a + 26} {top - 30} {a - 26} {top - 30} {a - 14} {top - 7}", (a - 14, top, 90)
    elif gap > 1:
        rise = min(22 + 6 * gap, 44)
        line, head = f"M{a + 20} {top}C{a + 32} {top - rise} {b - 32} {top - rise} {b - 20} {top - 7}", (b - 20, top, 90)
    else:
        fall = min(22 + 8 * -gap, 58)
        line, head = f"M{a - 20} {bottom}C{a - 32} {bottom + fall} {b + 32} {bottom + fall} {b + 20} {bottom + 7}", (b + 20, bottom, -90)
    hx, hy, turn = head
    return (
        f'<g class="edge{" walked" if walked else ""}" data-edge="{source}-{target}"><path class="line" d="{line}"/>'
        f'<path class="head" d="M0 0L-8 -4.5L-8 4.5Z" transform="translate({hx} {hy}) rotate({turn})"/></g>'
    )


def graph_svg(configuration: str, now: dict, reopened: bool) -> str:
    """The whole graph. The way back from the Assistant only exists in a Réouverture: it is drawn there only."""
    nodes, edges = shape(configuration)
    order = [n for n in nodes if n != "reject"]
    x = {n: WIDTH / 2 + 2 + i * STEP for i, n in enumerate(order)}
    x["reject"] = x["netiquette"]
    drawn = [(a, b) for a, b in edges if reopened or a != "validate" or b == "write"]
    parts = [edge_svg(a, b, x, order, f"{a}-{b}" in now["walked"]) for a, b in drawn]
    for node in nodes:
        y = MIDDLE + HEIGHT + 34 if node == "reject" else MIDDLE
        kind = "code" if node in CODE else "human" if node == "validate" else "model"
        radius = {"code": 4, "human": 4, "model": HEIGHT / 2}[kind]
        parts.append(
            f'<g class="node {kind}" data-node="{node}" data-state="{now["nodes"][node]}" transform="translate({x[node]} {y})">'
            f'<rect x="{-WIDTH / 2}" y="{-HEIGHT / 2}" width="{WIDTH}" height="{HEIGHT}" rx="{radius}"/>'
            f'<text text-anchor="middle" y="4.5">{escape(LABELS[node])}</text></g>'
        )
    width = len(order) * STEP - (STEP - WIDTH) + 4
    return f'<svg class="graph" viewBox="0 0 {width} 158" width="{width}" height="158" role="img" aria-label="Étapes de l\'agent {configuration}">{"".join(parts)}</svg>'
