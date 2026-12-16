"""Seam 2: real gcc on small C programs, in a container with the same limits as the service."""

import os

import pytest

from acu.sandbox import compile_code, run_test

pytestmark = pytest.mark.skipif("ACU_IN_SANDBOX" not in os.environ, reason="docker compose run --rm test-sandbox")

ONE = {"one.c": "int one(void)\n{\n    return 1;\n}\n"}


def test_compilation_uses_the_epita_flags():
    assert compile_code(ONE).status == "ok"
    unused = compile_code({"a.c": "int f(int x)\n{\n    return 1;\n}\n"})
    assert unused.status == "compile_error" and "a.c:1" in unused.output and "unused" in unused.output
    assert compile_code({"a.c": "int f(void)\n{\n    return asm;\n}\n", **ONE}).status == "compile_error"


def test_program_calls_the_student_function():
    result = run_test(ONE, '#include <stdio.h>\nint main(void) { printf("%d\\n", one()); return 0; }')
    assert (result.status, result.output) == ("ok", "1\n")


def test_printed_text_is_kept_exact():
    drawing = {"a.c": '#include <stdio.h>\nvoid draw(void)\n{\n    puts("\\n  #\\n ###\\n====");\n}\n'}
    # No #include in the program: the model often forgets <stdio.h>
    assert run_test(drawing, 'int main(void) { draw(); printf("end"); return 0; }').output == "\n  #\n ###\n====\nend"


def test_text_printed_before_a_crash_is_kept():
    for crash, kind in (("int *p = 0; *p = 1;", "null pointer"), ("for (;;);", "before")):
        result = run_test(ONE, f'int main(void) {{ printf("before"); {crash} return 0; }}')
        assert "before" in result.output and kind in result.output
    long = 'int main(void) { for (int i = 0; i < 9999; i++) putchar(48); int *p = 0; return *p; }'
    result = run_test(ONE, long)
    assert "null pointer" in result.output and len(result.output) < 2100


def test_non_zero_exit_is_not_a_crash():
    assert run_test(ONE, "int main(void) { return one(); }").status == "failed"


def test_student_main_and_repeated_include_are_accepted():
    files = {"a.c": "static int hidden(void) { return 2; }\nint main(void) { return 7; }\n"}
    assert run_test(files, '#include "a.c"\nint main(void) { return hidden() - 2; }').status == "ok"


@pytest.mark.parametrize("code, call, kind, line", [
    ("#include <stdlib.h>\nint f(void)\n{\n    int *t = malloc(4);\n    t[1] = 3;\n    return 0;\n}\n", "f()", "heap-buffer-overflow", 5),
    ("int f(int *p)\n{\n    return *p;\n}\n", "f(0)", "null pointer", 3),
    ("int f(int a)\n{\n    return a * a;\n}\n", "f(100000)", "integer overflow", 3),
    ("#include <stdlib.h>\nint f(void)\n{\n    malloc(4);\n    return 0;\n}\n", "f()", "memory leaks", 4),
])
def test_bug_is_named_with_its_line(code, call, kind, line):
    result = run_test({"a.c": code}, f"int main(void) {{ {call}; return 0; }}")
    assert result.status == "crash"
    assert kind in result.output and f"a.c:{line}" in result.output
    assert "libsanitizer" not in result.output and len(result.output) < 600  # the noise of the report is cut


@pytest.mark.parametrize("program", [
    "int main(void) { for (;;); }",
    "#include <unistd.h>\nint main(void) { sleep(60); }",
    # leaves its process group, so killing the group would not be enough
    "#include <unistd.h>\nint main(void) { setsid(); sleep(60); }",
])
def test_endless_program_is_stopped(program):
    assert run_test(ONE, program).status == "timeout"
    assert run_test(ONE, "int main(void) { return 0; }").status == "ok"


@pytest.mark.parametrize("program", [
    "#include <unistd.h>\nint main(void) { for (;;) fork(); }",
    "#include <stdlib.h>\n#include <string.h>\nint main(void) { for (;;) memset(malloc(1 << 20), 1, 1 << 20); }",
    '#include <stdio.h>\nint main(void) { for (;;) puts("flood"); }',
])
def test_greedy_program_does_not_stop_the_sandbox(program):
    result = run_test(ONE, program)
    assert result.status in ("crash", "timeout") and len(result.output) < 2100
    assert run_test(ONE, "int main(void) { return 0; }").status == "ok"


def test_no_network():
    program = """
#include <arpa/inet.h>
#include <stdio.h>
#include <sys/socket.h>
int main(void)
{
    struct sockaddr_in to = { .sin_family = AF_INET, .sin_port = htons(80) };
    inet_pton(AF_INET, "1.1.1.1", &to.sin_addr);
    if (connect(socket(AF_INET, SOCK_STREAM, 0), (void *)&to, sizeof(to)))
    {
        perror("connect");
        return 1;
    }
    return 0;
}
"""
    result = run_test(ONE, program)
    assert result.status == "failed" and "Network is unreachable" in result.output


def test_program_cannot_touch_the_server():
    program = """
#include <signal.h>
#include <stdio.h>
int main(void)
{
    if (kill(1, SIGKILL))
        perror("kill");
    if (!fopen("/run/acu/x", "w"))
        perror("socket folder");
    if (!fopen("/app/x", "w"))
        perror("app");
    return 0;
}
"""
    assert run_test(ONE, program).output.splitlines() == [
        "kill: Operation not permitted", "socket folder: Permission denied", "app: Read-only file system",
    ]


@pytest.mark.parametrize("name", ["../a.c", "/tmp/a.c", "-o.c", "a.h", "a b.c", "acu_main.c", "a.c\n"])
def test_file_name_from_the_mail_is_checked(name):
    with pytest.raises(ValueError, match="refused"):
        compile_code({name: "int x;\n"})
