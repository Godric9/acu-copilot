"""
The Dossier du Ticket: every file the Agent leaves after processing one Ticket, for one variant and one run.

Only this module knows the names and the formats of these files. The graph writes through it,
and the CLI, the campaign, the history of a Réouverture, the site and Langfuse read through it.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from acu.journal import Journal, render_journal
from acu.schemas import Critique, Decision, Diagnostic, NetiquetteReview, Problem, ReopenedProblem

# "T-001-R2" is the second Réouverture of T-001. Its folder sits next to the one of T-001.
REOPENING = re.compile(r"(.+)-R([1-9]\d*)")
FILES = [
    "checkpoint.sqlite", "checkpoint.sqlite-wal", "checkpoint.sqlite-shm", "journal.jsonl", "journal.md",
    "netiquette_review.json", "problems.json", "proposal.md", "decision.json", "draft.md", "rejection.md", "observation.json",
]  # fmt: skip
Status = Literal["new", "stopped", "waiting", "decided", "rejected"]


@dataclass(frozen=True)
class ProblemRecord:
    """One line of problems.json: a Problem with its Diagnostic and its critique, None when not needed or failed."""

    problem: Problem
    diagnostic: Diagnostic | None = None
    critique: Critique | None = None

    @classmethod
    def from_line(cls, line: dict) -> "ProblemRecord":
        """Read one line. Older runs have no "critique" key; only the Problems of a Réouverture have "origin"."""
        fields = {k: v for k, v in line.items() if k not in ("diagnostic", "critique")}
        problem = ReopenedProblem(**fields) if "origin" in fields else Problem(**fields)
        diagnostic, critique = line.get("diagnostic"), line.get("critique")
        return cls(problem, Diagnostic(**diagnostic) if diagnostic else None, Critique(**critique) if critique else None)

    def line(self) -> dict:
        """The flat line written in problems.json and in observation.json: every run has the same keys."""
        return {
            **self.problem.model_dump(),
            "diagnostic": self.diagnostic.model_dump() if self.diagnostic else None,
            "critique": self.critique.model_dump() if self.critique else None,
        }


@dataclass(frozen=True)
class Contents:
    """What the folder holds at one moment. Empty text and None stand for a file not written yet."""

    status: Status
    review: NetiquetteReview | None = None
    problems: list[ProblemRecord] = field(default_factory=list)
    proposal: str = ""
    decision: Decision | None = None
    draft: str = ""
    rejection: str = ""


@dataclass(frozen=True)
class TicketFolder:
    """The Dossier du Ticket at <out>/<variant>/run<run>/<ticket id>. Equal folders have equal paths."""

    path: Path

    @classmethod
    def at(cls, out: Path, variant: str, run: int, ticket_id: str) -> "TicketFolder":
        """Each variant and each run has its own folder, so they never overwrite each other."""
        return cls(out / variant / f"run{run}" / ticket_id)

    @property
    def ticket_id(self) -> str:
        return self.path.name

    @property
    def checkpoint(self) -> Path:
        """The saved state of LangGraph. Its contents belong to the graph, not to this module."""
        return self.path / "checkpoint.sqlite"

    # --- writing, one method per moment of the processing ---

    def clear(self) -> None:
        """Remove the outputs of an earlier processing: an old draft.md would look validated."""
        self.path.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            (self.path / name).unlink(missing_ok=True)

    def journal(self) -> Journal:
        """The Journal de traitement, written event by event in this folder."""
        return Journal(self.path / "journal.jsonl", self.ticket_id)

    def write_journal_markdown(self) -> None:
        """Write journal.md, the Journal for a human, from the events logged so far."""
        (self.path / "journal.md").write_text(render_journal(self.ticket_id, self.events()), encoding="utf-8")

    def write_rejection(self, text: str) -> None:
        """The Rejet nétiquette ends the processing: nothing else is written."""
        self._write("rejection.md", text + "\n")

    def write_proposal(self, review: NetiquetteReview | None, problems: list[ProblemRecord], proposal: str) -> None:
        """What the Assistant reads before deciding. Nothing here is a final reply."""
        self._write("netiquette_review.json", review.model_dump_json(indent=2) if review else "null")
        self._write("problems.json", json.dumps([p.line() for p in problems], indent=2, ensure_ascii=False))
        self._write("proposal.md", proposal + "\n")

    def write_decision(self, decision: Decision, draft: str | None) -> None:
        """The Decision of the Assistant, and the final reply unless they rejected the Draft (draft is None)."""
        self._write("decision.json", decision.model_dump_json(indent=2))
        if draft is not None:
            self._write("draft.md", draft.rstrip("\n") + "\n")

    def write_observation(self, observation: dict[str, Any]) -> None:
        """What a campaign saw, kept to score it again without calling the model."""
        self._write("observation.json", json.dumps(observation, indent=2, ensure_ascii=False))

    def _write(self, name: str, text: str) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        (self.path / name).write_text(text, encoding="utf-8")

    # --- reading ---

    def status(self) -> Status:
        """Where the Ticket stands, from the files written so far. The last moment reached wins."""
        for name, status in (("rejection.md", "rejected"), ("decision.json", "decided"), ("proposal.md", "waiting"), ("journal.jsonl", "stopped")):
            if (self.path / name).exists():
                return status
        return "new"

    def read(self) -> Contents:
        """Everything the folder holds now."""
        review, problems, decision = self._text("netiquette_review.json"), self._text("problems.json"), self._text("decision.json")
        return Contents(
            status=self.status(),
            review=NetiquetteReview.model_validate_json(review) if review and review != "null" else None,
            problems=[ProblemRecord.from_line(line) for line in json.loads(problems)] if problems else [],
            proposal=self._text("proposal.md").strip(),
            decision=Decision.model_validate_json(decision) if decision else None,
            draft=self._text("draft.md").strip(),
            rejection=self._text("rejection.md").strip(),
        )

    def events(self) -> list[dict]:
        """The events of the Journal so far. The last line may be half written by a running Agent: it is left for next time."""
        lines = self._text("journal.jsonl").splitlines(keepends=True)
        return [json.loads(line) for line in lines if line.endswith("\n")]

    def observation(self, sha256: str | None = None) -> dict | None:
        """The observation of a campaign. None when there is none, or when the Ticket changed since (another sha256)."""
        text = self._text("observation.json")
        observation = json.loads(text) if text else None
        return observation if observation and sha256 in (None, observation["sha256"]) else None

    def earlier(self) -> list["TicketFolder"]:
        """The folders of the original Ticket and of the earlier Réouvertures, oldest first, when they end with a validated reply."""
        match = REOPENING.fullmatch(self.ticket_id)
        if not match:
            return []
        names = [match[1], *(f"{match[1]}-R{n}" for n in range(1, int(match[2])))]
        return [f for name in names if ((f := TicketFolder(self.path.with_name(name))).path / "draft.md").exists()]

    def _text(self, name: str) -> str:
        path = self.path / name
        return path.read_text(encoding="utf-8") if path.exists() else ""
