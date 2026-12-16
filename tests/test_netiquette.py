"""Seam 1: every formal Netiquette rule, with a compliant and a non-compliant Ticket."""

import json
from pathlib import Path

import pytest

from acu.cli import process_ticket
from acu.netiquette import review_facts
from acu.ticket import read_ticket

COMPLIANT = (Path(__file__).parent.parent / "data" / "exemples" / "T-001.eml").read_text(encoding="utf-8")
SUBJECT = "Subject: [MY_STRREV][MOULINETTE] Sortie vide sur trois tests"
GREETING = "Bonjour,\n\n"
REPLY = "Ma fonction my_strrev renvoie une chaîne vide"
SIGNATURE = "\n-- \nXavier Login\nING1 - PSC\n"
QUOTE = "Un assistant a écrit :\n> Que renvoie ta fonction sur abc ?\n\n"
BODY = COMPLIANT.split("8bit\n\n", 1)[1].split("\n--acu-boundary", 1)[0]


def edit(old: str, new: str, text: str = COMPLIANT) -> str:
    assert old in text, old
    return text.replace(old, new, 1)


WITH_QUOTE = edit(GREETING, GREETING + QUOTE)

COMPLIANT_TICKETS = {
    "example": COMPLIANT,
    "reply prefix": edit("Subject: ", "Subject: Re: "),
    "subject of 80 chars": edit(SUBJECT, "Subject: [MY_STRREV][MOULINETTE] " + "x" * 56),
    "quote answered below": WITH_QUOTE,
    "nested quote": edit(QUOTE, "Un assistant a écrit :\n> Tu as lu la trace ?\n>> Oui.\n>\n> Et alors ?\n\n", WITH_QUOTE),
    "login as sender": edit("From: Xavier Login <xavier.login@epita.fr>", "From: xavier.login@mail.example"),
    "name as sender": edit("From: Xavier Login <xavier.login@epita.fr>", "From: Xavier Login <x9@mail.example>"),
    "signed mail": edit("multipart/mixed;", "multipart/signed;"),
}

NON_COMPLIANT_TICKETS = {
    "N01": edit(SUBJECT, "Subject: [MY_STRREV] Sortie vide sur trois tests"),
    "N02": edit(SUBJECT, "Subject: [MY_STRREV][MOULINETTE] " + "x" * 57),
    "N03": edit(REPLY, REPLY + " " + "x" * 50),
    "N04": edit("Bonjour,\n", "Bonjour, \n"),
    "N05": edit("\n" + SIGNATURE, SIGNATURE),
    "N06": edit(SIGNATURE, "\n-- \nXavier Login\n" + SIGNATURE),
    "N07": edit(SIGNATURE, SIGNATURE + "ING1\nPSC\nBureau 2\n"),
    "N08": edit("> Que", ">Que", WITH_QUOTE),
    "N09": edit("abc ?\n\n", "abc ?\n", WITH_QUOTE),
    "N10": edit(SIGNATURE, "\n" + QUOTE.rstrip("\n") + "\n" + SIGNATURE),
    "N11": edit("text/plain", "text/html"),
    "N12": edit("From: Xavier Login <xavier.login@epita.fr>", "From: <x9@mail.example>"),
}


def model_down(**request):
    raise ConnectionError("no model server in these tests")


def process(tmp_path, mail: str):
    path = tmp_path / "T-100.eml"
    path.write_text(mail, encoding="utf-8")
    state = process_ticket(read_ticket(path), tmp_path / "runs", chat=model_down, auto_approve=True)
    out_dir = tmp_path / "runs" / "base" / "run1" / "T-100"
    events = [json.loads(line) for line in (out_dir / "journal.jsonl").read_text().splitlines()]
    return state, out_dir, events


@pytest.mark.parametrize("mail", COMPLIANT_TICKETS.values(), ids=COMPLIANT_TICKETS.keys())
def test_compliant_ticket_goes_on(tmp_path, mail):
    state, out_dir, events = process(tmp_path, mail)

    assert state["violations"] == []
    assert not (out_dir / "rejection.md").exists()
    steps = [e["step"] for e in events if e["status"] != "retry"]
    assert steps == ["read", "netiquette", "netiquette_review", "classify", "diagnose", "draft", "prepare", "validate", "write"]


@pytest.mark.parametrize("rule, mail", NON_COMPLIANT_TICKETS.items(), ids=NON_COMPLIANT_TICKETS.keys())
def test_non_compliant_ticket_is_rejected(tmp_path, rule, mail):
    state, out_dir, events = process(tmp_path, mail)

    # Exactly the broken rule, cited with its reason in the Rejet
    assert [v.rule for v in state["violations"]] == [rule]
    rejection = (out_dir / "rejection.md").read_text()
    assert f"- {rule} : " in rejection and "Ici : " in rejection

    # The Journal shows the stop; no model call, so no cost row and no Draft
    assert [(e["step"], e["status"]) for e in events] == [("read", "ok"), ("netiquette", "ok"), ("reject", "ok")]
    assert events[1]["summary"] == f"rejet : {rule}"
    assert not (tmp_path / "runs" / "costs.csv").exists()
    assert not (out_dir / "draft.md").exists()


def test_rejection_follows_the_netiquette(tmp_path):
    """The Rejet itself must pass the line and signature rules it enforces."""
    _, out_dir, _ = process(tmp_path, NON_COMPLIANT_TICKETS["N03"])
    rejection = (out_dir / "rejection.md").read_text(encoding="utf-8").rstrip("\n")

    state, _, _ = process(tmp_path, edit(BODY, rejection))
    assert state["violations"] == []


def test_review_facts_leave_out_the_signature_and_the_quote():
    body = GREETING + QUOTE + "Une chaîne vide.\n\nMerci.\n" + SIGNATURE
    assert review_facts(body) == {
        "first_line": "Bonjour,",
        "last_line": "Merci.",
        "paragraphs": "4",
        "quoted_text": "> Que renvoie ta fonction sur abc ?",
    }
    assert review_facts("")["paragraphs"] == "0"
