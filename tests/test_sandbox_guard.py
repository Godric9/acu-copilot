"""The student's code never runs outside the sandbox container."""

import os

import pytest

from acu.sandbox import compile_code


@pytest.mark.skipif("ACU_IN_SANDBOX" in os.environ, reason="this is the sandbox")
def test_nothing_runs_outside_the_container():
    with pytest.raises(RuntimeError, match="sandbox container"):
        compile_code({"a.c": "int x;\n"})
