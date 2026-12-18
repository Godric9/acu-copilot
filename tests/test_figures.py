"""Cost tables and figures, from small campaign files written by hand."""

import csv
import json

import pytest

from acu.figures import compare_variants, cost_per_ticket, main, read_campaign, sign_test, variants_of


def call(variant, run, ticket, tokens, ms, status="ok", step="diagnose"):
    return {"scenario_id": ticket, "total_tokens": tokens, "latency_ms": ms, "status": status, "notes": f"step={step} think=true", "variant": variant, "run": run}


def result(variant, run, ticket, success, tokens, compute_s, calls):
    found = 1 if success else 0
    return {
        "variant": variant, "run": run, "ticket_id": ticket, "success": success, "tokens": tokens, "compute_s": compute_s, "calls": calls,
        "bugs_found": found, "error_types_found": found,
    }  # fmt: skip


CALLS = [
    call("base", 1, "T-1", 999, 1000),  # interrupted, then processed again: the next line is the one that counts
    call("base", 1, "T-1", 100, 2000, step="classify"),
    call("base", 1, "T-2", 0, 300000, "timeout"),
    call("base", 1, "T-2", 400, 10000),
    call("base", 2, "T-1", 300, 4000),
    call("base", 2, "T-2", 200, 10000),
    call("tools", 1, "T-1", 500, 5000),
    call("tools", 1, "T-2", 100, 1000),
    call("tools", 2, "T-1", 777, 7000),  # run 2 is not finished: no line in results.csv
]
RESULTS = [
    result("tools", 1, "T-1", True, 500, 5, 1), result("tools", 1, "T-2", True, 100, 1, 1), result("tools", 1, "T-3", True, 0, 0, 0),
    result("base", 1, "T-1", True, 100, 2, 1), result("base", 1, "T-2", False, 400, 310, 2), result("base", 1, "T-3", True, 0, 0, 0),
    result("base", 2, "T-1", False, 300, 4, 1), result("base", 2, "T-2", False, 200, 10, 1), result("base", 2, "T-3", True, 0, 0, 0),
]  # fmt: skip


def write(folder, calls=CALLS):
    for name, lines in (("costs.csv", calls), ("results.csv", RESULTS)):
        with (folder / name).open("w", newline="") as f:
            writer = csv.DictWriter(f, list(lines[0]))
            writer.writeheader()
            writer.writerows(lines)
    names = ("success_rate", "tokens_per_ticket", "compute_s_per_ticket", "tokens_per_success")
    metrics = {"base": {n: {"mean": 0.5, "std": 0.1} for n in names}, "tools": {n: {"mean": 1, "std": None} for n in names}}
    metrics["base"]["tokens_per_success"] = {"mean": None, "std": None}
    (folder / "metrics.json").write_text(json.dumps(metrics))
    return folder


def test_only_the_calls_of_the_results_count(tmp_path):
    rows, calls = read_campaign(write(tmp_path))
    assert sum(int(c["total_tokens"]) for c in calls) == sum(int(r["tokens"]) for r in rows) == 1600
    assert variants_of(rows) == {"base": 2, "tools": 1}


def test_costs_are_means_per_run_and_sorted_by_tokens(tmp_path):
    table = cost_per_ticket(*read_campaign(write(tmp_path)), "base")
    assert [(t["ticket"], t["tokens"], t["compute_s"]) for t in table] == [("T-2", 300, 160), ("T-1", 200, 3), ("T-3", 0, 0)]
    assert (table[0]["timeouts"], table[0]["successes"], table[0]["runs"]) == (1, 0, 2)


def test_one_command_writes_every_table_and_figure(tmp_path):
    main([str(write(tmp_path))])
    out = tmp_path / "figures"
    assert {p.name for p in out.iterdir()} == {"couts.md", "succes.png", "boxplots.png", "histogrammes.png", "cumul.png"}
    text = (out / "couts.md").read_text()
    assert "| base | 2 | 50.0 ± 10.0 |" in text and "non défini" in text
    assert "| T-2 | 300 | 160 | 1.5 | 1 | 0/2 |" in text
    assert "| diagnose | 2.0 | 0.5 | 450 | 2.7 | 99 |" in text


def test_missing_calls_are_refused(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main([str(write(tmp_path, CALLS[:4]))])
    assert "costs.csv ne contient pas" in capsys.readouterr().err


def test_sign_test_is_exact_and_ignores_ties():
    assert sign_test(0, 0) == 1.0
    assert sign_test(5, 0) == sign_test(0, 5) == 2 / 32
    assert sign_test(3, 3) == 1.0


def test_variants_compare_ticket_by_ticket(tmp_path):
    table = compare_variants(read_campaign(write(tmp_path))[0])
    # T-1 succeeds in 1 run of 2 with base, in 1 of 1 with tools: better. T-2 better too, T-3 equal.
    assert "| base → tools | Succès | 2 | 0 | 1 | 0.50 |" in table
