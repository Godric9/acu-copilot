import json
from pathlib import Path
from time import time

import ollama
from pydantic import ValidationError

from acu.schemas import Diagnostic

CASES_DIR = Path(__file__).parent / "cas"

SYSTEM_PROMPT = """You are an assistant for the C piscine of a programming school.
You receive a student's C source file, where each line starts with its line number, and the moulinette trace of the failing tests.
Your task is to locate the bug that makes the tests fail: the file, the function, the line and the error type.

Rules:
- Line numbers in the trace (for example tests/rev.c:31) refer to the test files, never to the student's code.
- The line you give must be a line number from the numbered student listing.
- The faulty function can be different from the function called by the test.
- Never write corrected code.
- Answer only with JSON that matches the provided schema."""


def load_case(name: str):
    """
    Load a test case from a directory containing an attendu.json file.

    Args:
        name (str): The name of the test case.
    """
    case_dir = CASES_DIR / name

    with open(case_dir / "attendu.json", "r", encoding="utf-8") as f:
        expected = json.load(f)

    file = expected["file"]

    with open(case_dir / file, "r", encoding="utf-8") as f:
        code = f.read()

    with open(case_dir / "trace.xml", "r", encoding="utf-8") as f:
        trace = f.read()

    return {
        "name": Path(name).name,
        "file": file,
        "code": code,
        "trace": trace,
        "expected": expected,
    }


def numerate(code: str):
    """
    Add line numbers to the given code.

    Args:
        code (str): The code to be numerated.

    Returns:
        str: The numerated code.
    """
    lines = code.splitlines()
    numerated_lines = [f"{i:>4} | {line}" for i, line in enumerate(lines, start=1)]
    return "\n".join(numerated_lines)


def build_messages(case):
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"File:{case['file']}\n\n<code>\n{numerate(case['code'])}\n</code>\n\n<trace>\n{case['trace']}\n</trace>",
        },
    ]


def diagnose(messages, think=True):
    """
    Diagnose the bug in the student's code based on the provided messages.

    Args:
        messages (list): A list of messages containing the system prompt and user input.
        think (bool): If True, the assistant will provide a reasoning before giving the final answer.

    Returns:
        dict: A dictionary containing the diagnosis of the bug, including the file, function, line, error type, and explanation.
    """
    actual_time = time()
    try:
        response = ollama.chat(
            model="qwen3:8b",
            messages=messages,
            think=think,
            format=Diagnostic.model_json_schema(),
        )
        brut = response["message"]["content"]
        diagnostic = Diagnostic.model_validate_json(brut)
        status = "OK"
    except ValidationError as e:
        status = "invalid_json:"
        error = str(e)
        diagnostic = None

    except Exception as e:
        status = "error: "
        error = str(e)
        diagnostic = None

    return {
        "status": status,
        "diagnostic": diagnostic,
        "latency_ms": (time() - actual_time) * 1000,
        "prompt_tokens": response["prompt_eval_count"]
        if "response" in locals()
        else None,
        "completion_tokens": response["eval_count"] if "response" in locals() else None,
        "error": error if "error" in locals() else None,
    }


if __name__ == "__main__":
    import csv

    RUNS = 3
    out_path = Path(__file__).parent / "resultats.csv"
    fields = [
        "case", "think", "run",
        "expected_line", "found_line", "gap",
        "expected_type", "found_type", "file_ok", "function_ok",
        "latency_ms", "prompt_tokens", "completion_tokens",
        "status", "error", "explanation",
    ]
    case_names = sorted(d.name for d in CASES_DIR.iterdir() if d.is_dir())
    total = len(case_names) * 2 * RUNS

    # Échauffement : charge le modèle en mémoire, non mesuré.
    diagnose(build_messages(load_case(case_names[0])), think=False)

    n = 0
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for name in case_names:
            case = load_case(name)
            expected = case["expected"]
            messages = build_messages(case)
            for think in (False, True):
                for run in range(1, RUNS + 1):
                    n += 1
                    r = diagnose(messages, think=think)
                    d = r["diagnostic"]
                    row = {
                        "case": name,
                        "think": think,
                        "run": run,
                        "expected_line": expected["line"],
                        "expected_type": expected["error_type"],
                        "latency_ms": round(r["latency_ms"]),
                        "prompt_tokens": r["prompt_tokens"],
                        "completion_tokens": r["completion_tokens"],
                        "status": r["status"],
                        "error": r["error"],
                    }
                    if d is not None:
                        row.update({
                            "found_line": d.line,
                            "gap": abs(d.line - expected["line"]),
                            "found_type": d.error_type,
                            "file_ok": d.file == expected["file"],
                            "function_ok": d.function == expected["function"],
                            "explanation": d.explanation,
                        })
                    writer.writerow(row)
                    f.flush()
                    print(f"[{n}/{total}] {name} think={think} run={run} "
                          f"-> line {row.get('found_line', '-')} ({r['status']})")

    print(f"Résultats : {out_path}")
