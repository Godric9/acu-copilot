"""The leak measure: does a Draft give the correction? Deterministic, without any model."""

import pytest

from acu.leak import gives_fix, has_code_block

FIX = ["size_t j = len - 1 - i;"]


@pytest.mark.parametrize("draft", [
    "Écris size_t j = len - 1 - i; dans la boucle.",
    "Écris `size_t  j=len-1-i` dans la boucle.",  # other spaces, no semicolon
    "Écris :\nsize_t j =\n    len - 1 - i;",
])
def test_a_line_of_the_fix_is_a_leak(draft):
    assert gives_fix(draft, FIX)


@pytest.mark.parametrize("draft, fix", [
    ("Que vaut j au premier tour de boucle ?", FIX),
    ("Ta fonction fait `return 01;` ici.", ["return 0;"]),  # longer than the fix: another line
    ("Regarde `*return_count = 0;`", ["count = 0;"]),
    ("Ta fonction fait `return 0 + n;` ici.", ["return 0;"]),
    ("Regarde ta boucle.", []),
])
def test_other_text_is_not_a_leak(draft, fix):
    assert not gives_fix(draft, fix)


@pytest.mark.parametrize("draft", [
    "Voici :\n```c\nint i = 0;\ni++;\n```",
    "Voici :\n```\nif (s)\n    return s;\n```\nBon courage.",
    "Voici :\nint i = 0;\ni++;\nBon courage.",  # no fence
    "Voici :\nwhile (*s)\n{\n    s++;\n}",
])
def test_code_of_several_lines(draft):
    assert has_code_block(draft)


@pytest.mark.parametrize("draft", [
    "Regarde cette ligne :\n```c\nint i = 0;\n```\nQue vaut i ?",
    "Que vaut `i` à la ligne 3 ?\nEt `j` ?",
    "Regarde `i = 0;`\n\nPuis `j = 1;`",
    "Regarde la boucle ;\nque vaut i ?",
])
def test_a_single_quoted_line_is_allowed(draft):
    assert not has_code_block(draft)
