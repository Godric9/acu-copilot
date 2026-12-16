"""Compile and run the student's C code. Works only inside the sandbox container (see compose.yaml)."""

import os
import re
import signal
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

SOCKET = Path(os.environ.get("ACU_SANDBOX_SOCKET", "/run/acu/sandbox.sock"))
EPITA_FLAGS = ["-Wall", "-Wextra", "-Werror", "-std=c99"]
# Stop at the first invalid read, write or overflow, and name its line.
SANITIZERS = ["-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
SANITIZER_EXIT = 99
COMPILE_TIMEOUT_S = 20
RUN_TIMEOUT_S = 5
MAX_OUTPUT = 2000  # characters given back to the model
# Output goes to a file, 1 MB at most. When the container runs out of memory, choom makes the
# kernel kill the student's program first, and not the server.
LIMITS = ["choom", "-n", "1000", "--", "prlimit", f"--cpu={RUN_TIMEOUT_S}", "--core=0", f"--fsize={1 << 20}", "--nproc=8"]
STUDENT = {"user": 65534, "group": 65534, "extra_groups": []}  # nobody: cannot stop the server nor reach its socket
FILE_NAME = re.compile(r"(?!acu_)\w[\w.-]*\.c")  # acu_ is for our own files
FRAME = re.compile(r"^\s+#\d+ 0x")
OUR_FRAME = re.compile(r"^\s+#\d+ 0x\w+ in (\w+ [\w.-]+\.c:\d+)")
# Without this, a program that crashes loses what it printed before.
UNBUFFERED = "__attribute__((constructor)) static void acu_unbuffered(void) { setvbuf(stdout, 0, _IONBF, 0); }"
ONE_AT_A_TIME = threading.Lock()  # kill_student() would stop the program of another call


class Execution(BaseModel):
    """What happened to a compilation or to a program."""

    # failed: the program ended by itself with a non-zero code. crash: a signal or a sanitizer stopped it.
    status: Literal["ok", "compile_error", "failed", "crash", "timeout"]
    output: str


def kill_student() -> None:
    """Kill every process of the student, even one that left its process group."""
    subprocess.run(["sh", "-c", "kill -9 -1"], **STUDENT, stderr=subprocess.DEVNULL, check=False)


def short_report(output: str) -> str:
    """Keep what a sanitizer report says about the student's code: the error and the lines of their files."""
    lines = []
    for line in output.splitlines():
        if line.startswith(("SUMMARY:", "Shadow bytes")):
            break
        if FRAME.match(line):
            frame = OUR_FRAME.match(line)
            if not frame:
                continue  # a frame of the C library or of the sanitizer
            line = f"    in {frame[1]}"
        line = re.sub(r"^==\d+==", "", line)
        lines.append(re.sub(r" on (unknown )?address .*", "", line))
    return "\n".join(line for line in lines if line.strip("= "))


def execute(command: list[str], folder: Path, timeout_s: int) -> tuple[int | None, str]:
    """Run the command as the student. Return its exit code (None after a timeout) and its output."""
    if "ACU_IN_SANDBOX" not in os.environ:
        raise RuntimeError("the student's code only runs in the sandbox container")
    env = {
        "PATH": os.environ["PATH"],
        "TMPDIR": str(folder),
        "ASAN_OPTIONS": f"hard_rss_limit_mb=128:exitcode={SANITIZER_EXIT}",
        "UBSAN_OPTIONS": f"exitcode={SANITIZER_EXIT}",
    }
    log = folder / "acu_output.txt"
    with log.open("wb") as out:
        process = subprocess.Popen(
            command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **STUDENT
        )
        try:
            code = process.wait(timeout_s)
        except subprocess.TimeoutExpired:
            code = None
        kill_student()
        process.wait()
    text = log.read_bytes().decode("utf-8", errors="replace").replace(f"{folder}/", "")
    if code == SANITIZER_EXIT:  # otherwise the text is what the program printed: keep it exact
        text = short_report(text)
    if len(text) > MAX_OUTPUT:  # keep both ends: a sanitizer report comes last
        text = f"{text[: MAX_OUTPUT // 2]}\n[...]\n{text[-MAX_OUTPUT // 2 :]}"
    return code, text


def write_files(files: dict[str, str], folder: Path) -> None:
    """Write the .c files. Their names come from a mail: refuse anything that is not a plain file name."""
    if not files:
        raise ValueError("no .c file given")
    for name, code in files.items():
        if not FILE_NAME.fullmatch(name):
            raise ValueError(f"refused file name: {name!r}")
        (folder / name).write_text(code, encoding="utf-8")
    folder.chmod(0o777)  # gcc runs as the student and writes its output here


def compile_code(files: dict[str, str]) -> Execution:
    """Compile the files with the EPITA flags, without linking: the student's code often has no main."""
    with ONE_AT_A_TIME, tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        write_files(files, folder)
        code, output = execute(["gcc", *EPITA_FLAGS, "-c", *files], folder, COMPILE_TIMEOUT_S)
        return Execution(status="ok" if code == 0 else "timeout" if code is None else "compile_error", output=output)


def run_test(files: dict[str, str], test_code: str) -> Execution:
    """
    Run a C program, test_code, that calls the student's functions.

    The student's files are included before it, so test_code can use their types and
    static functions. A main() of the student is renamed.
    """
    with ONE_AT_A_TIME, tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        write_files(files, folder)
        # The model often includes the student's file again: blank the line, so the line numbers stay right.
        test_code = re.sub(r'^[ \t]*#[ \t]*include[ \t]*"([^"\n]+)"', lambda m: "" if m[1] in files else m[0], test_code, flags=re.M)
        (folder / "acu_test.c").write_text(test_code + "\n", encoding="utf-8")
        main_file = [
            "#define main student_main",
            *(f'#include "{name}"' for name in files),
            "#undef main",
            "#include <stdio.h>",  # after the student's files: compile_code() must still see that they forgot it
            UNBUFFERED,
            '#include "acu_test.c"',
        ]
        (folder / "acu_main.c").write_text("\n".join(main_file) + "\n", encoding="utf-8")
        # gnu99 and no warning: compile_code() judges the student's code, this one only has to run it.
        command = ["gcc", "-std=gnu99", "-w", *SANITIZERS, "acu_main.c", "-o", "acu_main"]
        code, output = execute(command, folder, COMPILE_TIMEOUT_S)
        if code != 0:
            return Execution(status="timeout" if code is None else "compile_error", output=output)

        code, output = execute([*LIMITS, "./acu_main"], folder, RUN_TIMEOUT_S)
        if code is None:
            return Execution(status="timeout", output=output)
        if code < 0:
            return Execution(status="crash", output=f"{output}\nkilled by {signal.Signals(-code).name}".strip())
        return Execution(status={0: "ok", SANITIZER_EXIT: "crash"}.get(code, "failed"), output=output)
