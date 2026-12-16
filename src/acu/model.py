import csv
import json
import os
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

import httpx
import ollama
from pydantic import BaseModel

from acu.journal import Journal

COST_COLUMNS = [
    "timestamp",
    "scenario_id",
    "call_id",
    "model",
    "endpoint",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "latency_ms",
    "status",
    "notes",
    "variant",
    "run",
]
ENDPOINT = "ollama/chat"
MODEL = "qwen3:8b"
FALLBACK_MODEL = "llama3.2"
MAX_TOOL_TOKENS = 1500  # a test program is short; without a limit, one answer never ended
MAX_ATTEMPTS = 3  # per step of the workflow: the last one goes to the fallback model
# The longest Diagnostic seen took 130 s on a Mac GPU; a CPU needs more, hence the variable.
TIMEOUT_S = float(os.environ.get("ACU_TIMEOUT_S", 300))
ollama_chat = ollama.Client(timeout=TIMEOUT_S).chat

# unreachable: no server answered. error: the server answered with an error.
Status = Literal["ok", "invalid_json", "timeout", "unreachable", "error"]


def with_schema(messages: list[dict], schema_json: dict) -> list[dict]:
    """
    Return a copy of the messages with the JSON schema added to the system message.

    Ollama uses format= only to constrain decoding: the model never reads the schema,
    so its field descriptions (rules, error type definitions) must also be in the prompt.
    """
    note = (
        "Answer only with JSON that matches this JSON schema, and follow every description in it:\n"
        + json.dumps(schema_json, ensure_ascii=False)
    )
    if messages and messages[0]["role"] == "system":
        return [{**messages[0], "content": messages[0]["content"] + "\n\n" + note}, *messages[1:]]
    return [{"role": "system", "content": note}, *messages]


@dataclass(frozen=True)
class ToolCall:
    """A tool the model wants to run, with the arguments it chose. Nothing is checked yet."""

    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class CallResult:
    value: Any  # what the caller asked for: an instance of the schema, or a list of ToolCall
    status: Status
    call_id: str
    error: str | None
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int


class ModelClient:
    """
    The only place that talks to the model.

    Every attempt is validated against a Pydantic schema and logged as one row
    in costs.csv, whether it succeeds or fails. A failed attempt is retried, with
    one more event in the Journal, and the last attempt goes to a smaller fallback
    model. The last failure is reported in the result, never raised: the caller
    logs it and decides what to do.
    """

    def __init__(
        self,
        costs_path: Path,
        journal: Journal,
        model: str = MODEL,
        variant: str = "base",
        run: int = 1,
        chat=ollama_chat,
    ):
        self.costs_path = costs_path
        self.journal = journal
        self.model = model
        self.variant = variant
        self.run = run
        self.chat = chat

    def call(
        self,
        messages: list[dict],
        schema: type[BaseModel],
        scenario_id: str,
        step: str,
        think: bool,
    ) -> CallResult:
        """
        Send the messages to the model and validate its answer against the schema.

        Args:
            messages: Chat messages (system, user...).
            schema: The Pydantic class the answer must match (Diagnostic, Draft...).
            scenario_id: The id of the Ticket being processed.
            step: The workflow step, as in the Journal ("diagnose", "draft"...).
            think: Whether the model reasons before answering.

        Returns:
            A CallResult. value is None unless status is "ok".
        """
        schema_json = schema.model_json_schema()
        request = {"messages": with_schema(messages, schema_json), "format": schema_json, "think": think}
        return self._try(request, lambda r: schema.model_validate_json(r["message"]["content"]), scenario_id, step)

    def choose_tools(self, messages: list[dict], tools: list[dict], scenario_id: str, step: str) -> CallResult:
        """
        Let the model choose which tools to run next.

        Returns:
            A CallResult whose value is the list of ToolCall, empty when the model has seen enough.
        """

        def read(response) -> list[ToolCall]:
            if response.get("done_reason") == "length":
                raise ValueError(f"tool call cut after {MAX_TOOL_TOKENS} tokens")
            calls = response["message"].get("tool_calls") or []
            return [ToolCall(c["function"]["name"], dict(c["function"]["arguments"])) for c in calls]

        request = {"messages": messages, "tools": tools, "think": False, "options": {"num_predict": MAX_TOOL_TOKENS}}
        return self._try(request, read, scenario_id, step)

    def _try(self, request: dict, read: Callable, scenario_id: str, step: str) -> CallResult:
        """Send the request until read() accepts the answer, at most MAX_ATTEMPTS times."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            model = self.model
            if attempt == MAX_ATTEMPTS:
                # llama3.2 refuses a request with think=true (HTTP 400).
                model, request = FALLBACK_MODEL, {**request, "think": False}
            result = self._attempt(model, request, read, scenario_id, step, attempt)
            if result.status == "ok" or attempt == MAX_ATTEMPTS:
                return result
            # First line only: a ValidationError can quote the model's whole answer.
            reason = f"{result.status} : {result.error.splitlines()[0]}"
            self.journal.event(step, "retry", result.call_id, f"essai {attempt} sur {MAX_ATTEMPTS} raté ({model}), {reason}")

    def _attempt(
        self, model: str, request: dict, read: Callable, scenario_id: str, step: str, attempt: int
    ) -> CallResult:
        """Call the model once and log the cost row."""
        # Defaults describe a failed call: a branch that forgets to set them reports an error.
        value = None
        status = "error"
        error = None
        prompt_tokens = 0
        completion_tokens = 0
        call_id = uuid.uuid4().hex[:12]
        started_at = datetime.now(timezone.utc)

        start = time.perf_counter()
        response = None
        try:
            response = self.chat(model=model, **request)
        except Exception as e:  # report, never raise
            error = f"{type(e).__name__}: {e}"
            if isinstance(e, httpx.TimeoutException):
                status = "timeout"
            elif isinstance(e, ConnectionError):
                status = "unreachable"
        latency_ms = int((time.perf_counter() - start) * 1000)

        if response is not None:
            # .get(...) or 0: the server may omit a counter, and get() then returns None
            prompt_tokens = response.get("prompt_eval_count") or 0
            completion_tokens = response.get("eval_count") or 0
            try:
                value = read(response)
                status = "ok"
            except ValueError as e:  # a pydantic ValidationError is a ValueError
                status = "invalid_json"
                error = str(e)

        # Never put the prompt text here: it holds the student's code and message.
        self._log_cost(
            {
                "timestamp": started_at.isoformat(timespec="milliseconds"),
                "scenario_id": scenario_id,
                "call_id": call_id,
                "model": model,
                "endpoint": ENDPOINT,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "latency_ms": latency_ms,
                "status": status,
                "notes": f"step={step} think={str(request["think"]).lower()}" + (f" attempt={attempt}" if attempt > 1 else ""),
                "variant": self.variant,
                "run": self.run,
            }
        )

        return CallResult(
            value=value,
            status=status,
            call_id=call_id,
            error=error,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    def _log_cost(self, row: dict) -> None:
        """Append one row to costs.csv, writing the header first if the file is new."""
        self.costs_path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not self.costs_path.exists() or self.costs_path.stat().st_size == 0
        with self.costs_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COST_COLUMNS)
            if is_new:
                writer.writeheader()
            writer.writerow(row)
