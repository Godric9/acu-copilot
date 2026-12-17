"""What counts as giving the correction to the student. Facts only: no model call here."""

import re

FENCED = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
CODE_LINE = re.compile(r"[;{}]\s*$")
# What the code should do, told instead of asked. "doit" is left out: "que doit contenir la dernière case" is a good hint.
PRESCRIPTION = re.compile(r"\b(?:il (?:te )?fa(?:ut|udrait)|devrai(?:s|t|ent)|remplace(?:r|z)?)\b", re.IGNORECASE)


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


def prescription(text: str) -> str | None:
    """
    Return the first words that tell the student what the code should do, such as "il faut". None without any.

    A question is left to the critique of the model: the words alone do not settle it.
    """
    for sentence in re.findall(r"[^.!?\n]+[.!?]?", text):
        if not sentence.rstrip().endswith("?") and (found := PRESCRIPTION.search(sentence)):
            return found[0]
    return None


def has_code_block(text: str) -> bool:
    """Tell whether the text holds C code of more than one line, with or without a Markdown fence."""
    if any(len(block.strip().splitlines()) > 1 for block in FENCED.findall(text)):
        return True
    code = [bool(CODE_LINE.search(line)) for line in text.splitlines()]
    return any(a and b for a, b in zip(code, code[1:]))
