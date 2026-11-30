import json
from pathlib import Path

CASES_DIR = Path(__file__).parent / "cas"


def load_case(name: str):
    """
    Load a test case from a directory containing an attendu.json file.

    Args:
        name (str): The name of the test case.
    """
    case_dir = CASES_DIR / name

    with open(case_dir / "attendu.json", "r") as f:
        expected = json.load(f)

    file = expected["file"]

    with open(case_dir / file, "r") as f:
        code = f.read()

    with open(case_dir / "trace.xml", "r") as f:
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
    numerated_lines = [f"{i + 1:>4} | {line}" for i, line in enumerate(lines)]
    return "\n".join(numerated_lines)


if __name__ == "__main__":
    case = load_case("1-off-by-one")
    print(case["name"], "-", case["file"])
    print(numerate(case["code"]))
