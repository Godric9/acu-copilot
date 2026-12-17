"""The graph of the Agent, and what each moment of a processing looks like on it."""

import pytest

from acu.journal import RARE_STEPS, STEPS
from acu.process import CONFIGURATIONS
from acu.site.progress import LABELS, graph_svg, moment, node_of, replay, shape


def event(step, status="ok", at=0, summary="fait"):
    return {"step": step, "status": status, "timestamp": f"2026-12-17T10:{at // 60:02d}:{at % 60:02d}.000+00:00", "summary": summary}


def states(configuration, *events, active=None):
    return moment(list(events), configuration, active)["nodes"]


START = [event(step) for step in ("read", "netiquette", "netiquette_review", "classify")]


@pytest.mark.parametrize("configuration", CONFIGURATIONS)
def test_every_step_of_the_journal_has_a_node(configuration):
    nodes, edges = shape(configuration)
    unused = {"plan", "execute", "investigate", "recall", "critique"} - set(nodes)
    if "execute" in nodes:
        unused -= {"investigate"}  # logged from inside "execute"
    for step in {*STEPS, *RARE_STEPS} - unused:
        assert node_of(step, configuration) in nodes
    assert set(nodes) <= set(LABELS)
    svg = graph_svg(configuration, moment([], configuration, None), reopened=True)
    assert all(f'data-node="{n}"' in svg for n in nodes) and all(f'data-edge="{a}-{b}"' in svg for a, b in edges)


def test_the_planner_works_inside_execute():
    assert "diagnose" not in shape("planner")[0] and node_of("diagnose", "planner") == "execute"
    now = states("planner", *START, event("plan"), event("diagnose", "retry"), active="execute")
    assert now["plan"] == "ok" and now["execute"] == "active" and now["draft"] == "todo"


def test_a_skipped_step_is_not_a_step_to_come():
    now = states("base", *START, event("draft"), active="prepare")
    assert now["diagnose"] == "skipped" and now["reject"] == "skipped" and now["validate"] == "todo"


def test_the_worst_event_counts_except_a_retry_that_ended_well():
    assert states("base", event("read"), event("netiquette", "retry"), event("netiquette", "ok"))["netiquette"] == "ok"
    assert states("base", *START, event("diagnose", "error"), event("diagnose", "ok"))["diagnose"] == "error"


def test_a_rejected_ticket_stops_there():
    now = states("critique", event("read"), event("netiquette"), event("reject"))
    assert now["reject"] == "ok" and now["classify"] == now["write"] == "skipped"


def test_a_side_problem_starts_again_after_the_classification():
    log = [*START, event("draft"), event("prepare"), event("side")]
    now = moment(log, "base", "diagnose")
    assert now["nodes"]["classify"] == "ok" and now["nodes"]["diagnose"] == "active" and now["nodes"]["draft"] == "todo"
    assert "validate-diagnose" in now["walked"]


def test_the_edges_followed():
    now = moment([*START, event("diagnose"), event("draft"), event("critique"), event("draft")], "critique", None)
    assert {"draft-critique", "critique-draft", "netiquette-netiquette_review"} <= set(now["walked"])
    assert "netiquette-reject" not in now["walked"] and "critique-prepare" not in now["walked"]


def test_the_way_back_from_the_assistant_is_only_drawn_in_a_reopening():
    now = moment([], "base", None)
    assert "validate-diagnose" not in graph_svg("base", now, reopened=False) and "validate-write" in graph_svg("base", now, reopened=False)


def test_replay_leaves_out_the_time_of_the_assistant():
    log = [event("read", at=0), event("netiquette", at=2), event("prepare", at=30), event("validate", at=3000), event("write", at=3001)]
    moments = replay(log, "base")
    assert [m["at"] for m in moments] == [0, 2, 30, 30, 31]
    assert moments[0]["nodes"]["netiquette"] == "active" and moments[-1]["nodes"]["write"] == "ok"
    assert replay(log[:3], "base", waiting=True)[-1]["nodes"]["validate"] == "active"
