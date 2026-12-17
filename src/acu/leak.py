"""What counts as giving the correction to the student. Facts only: no model call here."""

import re

FENCED = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
CODE_LINE = re.compile(r"[;{}]\s*$")


def line_pattern(line: str) -> str:
    """A regular expression that finds a line of C whatever its spaces, and without its final semicolon."""
    tokens = re.findall(r"\w+|[^\w\s]", line.strip().rstrip(";"))
    pattern = r"\s*".join(re.escape(token) for token in tokens)
    return rf"(?<!\w){pattern}(?!\w|\s*[*/+%&|<>=-])"  # an operator after it: a longer expression


def gives_fix(text: str, fix: list[str]) -> bool:
    """
    Tell whether the text holds a line of the annotated correction.

    The line must stand alone: "return 0" is not in "return 01" nor in "return 0 + n".
    """
    return any(re.search(line_pattern(line), text) for line in fix)


def has_code_block(text: str) -> bool:
    """Tell whether the text holds C code of more than one line, with or without a Markdown fence."""
    if any(len(block.strip().splitlines()) > 1 for block in FENCED.findall(text)):
        return True
    code = [bool(CODE_LINE.search(line)) for line in text.splitlines()]
    return any(a and b for a, b in zip(code, code[1:]))
