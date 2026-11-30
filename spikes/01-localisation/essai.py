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
    case = load_case("1-off-by-one")
    messages = build_messages(case)
    result = diagnose(messages, think=True)
    print(result)
