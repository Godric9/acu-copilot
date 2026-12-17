"""The coding style rules, on small C files. No compiler needed."""

import pytest

from acu.style import MAX_ARGS, MAX_LINES, RULES, Violation, check_style


def rules(code):
    return [(v.line, v.rule) for v in check_style({"a.c": code})]


def function(lines, body="    f(1);\n"):
    return f"void g(void)\n{{\n{body * lines}}}\n"


@pytest.mark.parametrize("code", [
    function(MAX_LINES),
    function(MAX_LINES, "    f(1);\n\n    // note\n    /* a\n       b */\n"),  # only code lines count
    "int f(int a, int b, int c, int d)\n{\n    return a + b + c + d;\n}\n",
    "int f(void)\n{\n    return g(1, 2, 3, 4, 5);\n}\n",  # a call is not a definition
    "int f(int (*cmp)(int, int), int t[2], int c, int d)\n{\n    return 0;\n}\n",
    "int f(const char *format, int a, int b, int c, ...)\n{\n    return 0;\n}\n",
    "int t[] = { 1, 2, 3 };\nenum e\n{\n    A,\n    B\n};\nstruct p\n{\n    int x;\n    int y;\n};\n",
    "void f(void)\n{\n    for (int i = 0, j = 9; i < j; i++, j--)\n        g(i, j);\n    a = 1, b = 2;\n}\n",
    'void f(void)\n{\n    puts("int a, b; } {");\n    // int a, b;\n    char c = \'{\';\n}\n',
    "#define SWAP(a, b) \\\n    int t = a, u = b;\nint x;\n",
    "int a[2] = { 0, 1 };\nstruct p q = { .x = 1, .y = f(1, 2) };\n",
    "int f(int a, int b, int c, int d, int e);\n",  # reported once, at the definition
])
def test_compliant_code(code):
    assert rules(code) == []


@pytest.mark.parametrize("code, expected", [
    (function(MAX_LINES + 1), [(1, "fun.length")]),
    (function(5) + "\n" + function(MAX_LINES + 1), [(10, "fun.length")]),
    ("int f(int a, int b, int c, int d, int e)\n{\n    return a;\n}\n", [(1, "fun.arg.count")]),
    ("int\nf(int a, int b,\n  int c, int d, int e)\n{\n    return a;\n}\n", [(2, "fun.arg.count")]),
    ("void f(void)\n{\n    int a, b;\n}\n", [(3, "decl.single")]),
    ("void f(void)\n{\n    unsigned long a = g(1, 2), *b = 0;\n}\n", [(3, "decl.single")]),
    ("void f(void)\n{\n    struct node *a, *b;\n}\n", [(3, "decl.single")]),
    ("void f(void)\n{\n    int a; int b;\n}\n", [(3, "decl.single")]),
    ("int a = 1; \n\t\nint b;\n", [(1, "file.trailing"), (2, "file.trailing")]),
    ("int a = 1; // x \r\n", [(1, "file.trailing")]),
])
def test_broken_rule(code, expected):
    assert rules(code) == expected


def test_violation_names_its_function_and_reads_back():
    files = {"a.c": "int x; \n", "b.c": "void f(void)\n{\n    int a, b;\n}\n"}
    found = check_style(files)
    assert [str(v) for v in found] == ["a.c:1: file.trailing", "b.c:3: decl.single (f)"]
    assert Violation.parse("\n".join(str(v) for v in found)) == found
    assert Violation.parse("a.c:1: error: expected ';'\na.c:2: other.rule") == []


@pytest.mark.parametrize("code", ["}}})))", "int f(", "{{{{", "/* never closed", '"', "int f(int a", ") {", ""])
def test_broken_code_does_not_crash(code):
    check_style({"a.c": code})


def test_every_rule_is_explained():
    assert set(RULES) == {"fun.length", "fun.arg.count", "decl.single", "file.trailing"}
    assert str(MAX_LINES) in RULES["fun.length"] and str(MAX_ARGS) in RULES["fun.arg.count"]
