"""Check 4 measurable rules of the coding style by reading the code: nothing is compiled or run, no model call."""

import re
from dataclasses import dataclass

from acu.ticket import failure_text

MAX_LINES = 40
MAX_ARGS = 4
# The identifiers of the official document, each with a line written by the group (ADR 0002).
RULES = {
    "fun.length": f"le corps d'une fonction tient en {MAX_LINES} lignes au plus",
    "fun.arg.count": f"une fonction prend {MAX_ARGS} arguments au plus",
    "decl.single": "une ligne déclare une seule variable",
    "file.trailing": "une ligne ne finit pas par un espace",
}
STYLE_TEST = re.compile(r"style|tidy", re.IGNORECASE)
COMMENT_OR_TEXT = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", re.DOTALL)
DIRECTIVE = re.compile(r"^[ \t]*#(?:[^\n]*\\\n)*[^\n]*", re.MULTILINE)
NOT_A_TYPE = {"return", "goto", "else", "do", "case", "default", "typedef", "sizeof"}


def is_style_test(test: str | None, trace: str) -> bool:
    """
    Tell whether a failing test checks the coding style: its name says so, or its message cites one of our rules.

    clang-format is not one of them: running the formatter is enough.
    """
    return bool(test) and bool(STYLE_TEST.search(test) or any(rule in failure_text(trace, test) for rule in RULES))


@dataclass(frozen=True)
class Violation:
    """One broken rule, at one place. Its text is what the tool returns, and parse() reads it back."""

    file: str
    line: int
    rule: str
    function: str  # empty outside a function

    def __str__(self) -> str:
        return f"{self.file}:{self.line}: {self.rule}" + (f" ({self.function})" if self.function else "")

    @classmethod
    def parse(cls, text: str) -> list["Violation"]:
        """Read the violations in the output of the tool."""
        found = re.findall(r"^([\w.-]+):(\d+): ([\w.]+)(?: \((\w+)\))?$", text, re.MULTILINE)
        return [cls(file, int(line), rule, function) for file, line, rule, function in found if rule in RULES]


def blank(code: str) -> str:
    """Replace comments, strings and preprocessor lines with spaces: same lines, and no brace or comma that is not code."""

    def spaces(match: re.Match) -> str:
        # A string keeps its quotes: a line that holds only a string is still a line of code.
        text = re.sub(r"[^\n]", " ", match[0])
        return f'"{text[1:-1]}"' if match[0][0] in "\"'" else text

    return DIRECTIVE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), COMMENT_OR_TEXT.sub(spaces, code))


def is_declaration(statement: str) -> bool:
    """Tell "int a = 1", "node *a, b" and "struct s a[2]" from an assignment, a call or a prototype."""
    tokens = re.findall(r"\w+|[^\s\w]", statement)
    words = 0
    while words < len(tokens) and re.match(r"[A-Za-z_]", tokens[words]):
        words += 1
    if not words or tokens[0] in NOT_A_TYPE:
        return False
    after = words
    while after < len(tokens) and tokens[after] == "*":
        after += 1
    if after > words:  # a type, stars, then the name
        if after == len(tokens) or not re.match(r"[A-Za-z_]", tokens[after]):
            return False
        after += 1
    elif words < 2:
        return False
    return after == len(tokens) or tokens[after] in "=,["


@dataclass
class Function:
    name: str
    args: int
    start: int  # position of the name
    opening: int  # positions of its braces
    closing: int


def read_header(text: str) -> tuple[str, int, int] | None:
    """Read "int f(int a, char *b)": the name, its position and the number of arguments. None for anything else."""
    if not text.rstrip().endswith(")") or "=" in text:
        return None
    end = len(text.rstrip()) - 1
    depth, commas, opening = 0, 0, None
    for i in range(end, -1, -1):
        depth += {")": 1, "(": -1}.get(text[i], 0)
        commas += text[i] == "," and depth == 1
        if depth == 0:
            opening = i
            break
    name = re.search(r"(\w+)\s*$", text[:opening]) if opening is not None else None
    if not name:
        return None
    args = text[opening + 1 : end].strip()
    count = 0 if args in ("", "void") else commas + 1 - args.endswith("...")
    return name[1], name.start(), count


def read_code(code: str) -> tuple[list[Function], list[tuple[int, int, bool]]]:
    """
    Walk once through code already blanked.

    Returns:
        The functions, and the declarations: start, end, and whether they declare several variables.
    """
    functions, declarations = [], []
    stack = []  # None for a bracket or an initializer, (start of the header, brace) for a block
    start, comma = 0, False  # of the current statement
    for i, char in enumerate(code):
        inside = bool(stack) and stack[-1] is None
        if char in "([" or (char == "{" and (inside or code[start:i].rstrip().endswith("="))):
            stack.append(None)
        elif char in ")]" or (char == "}" and inside):
            if inside:
                stack.pop()
        elif char == "{":
            stack.append((start, i))
            start, comma = i + 1, False
        elif char == "}":
            if stack:
                before, opening = stack.pop()
                if not stack and (header := read_header(code[before:opening])):
                    name, position, args = header
                    functions.append(Function(name, args, before + position, opening, i))
            start, comma = i + 1, False
        elif char == "," and not inside:
            comma = True
        elif char == ";" and not inside:
            if is_declaration(code[start:i]):
                declarations.append((start + re.match(r"\s*", code[start:i]).end(), i, comma))
            start, comma = i + 1, False
    return functions, declarations


def check_file(file: str, code: str) -> list[Violation]:
    text = blank(code)
    functions, declarations = read_code(text)

    def line_of(position: int) -> int:
        return text.count("\n", 0, position) + 1

    broken = []  # (line, rule)
    for f in functions:
        if f.args > MAX_ARGS:
            broken.append((line_of(f.start), "fun.arg.count"))
        # Comments, blank lines and lone braces do not count: never accuse a function that is at the limit.
        if sum(bool(line.strip(" \t\r{}")) for line in text[f.opening + 1 : f.closing].split("\n")) > MAX_LINES:
            broken.append((line_of(f.start), "fun.length"))
    previous = None
    for start, end, several in declarations:
        if several or line_of(start) == previous:
            broken.append((line_of(start), "decl.single"))
        previous = line_of(end)
    for number, line in enumerate(code.split("\n"), start=1):
        if line.rstrip("\r").endswith((" ", "\t")):
            broken.append((number, "file.trailing"))

    def function_at(line: int) -> str:
        return next((f.name for f in functions if line_of(f.start) <= line <= line_of(f.closing)), "")

    return [Violation(file, line, rule, function_at(line)) for line, rule in sorted(set(broken))]


def check_style(files: dict[str, str]) -> list[Violation]:
    """Return every broken rule of RULES, file by file, in the order of the lines."""
    return [violation for name, code in files.items() for violation in check_file(name, code)]
