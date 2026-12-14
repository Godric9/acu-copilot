import json
from pathlib import Path

from acu.schemas import Ticket


def numerate(code: str) -> str:
    """
    Prefix each line of the code with its number, as in "  18 | size_t j = ...".

    Args:
        code (str): The raw source code.

    Returns:
        str: The numbered code, to put in the model's prompt.
    """
    lines = code.splitlines()
    return "\n".join(f"{i:>4} | {line}" for i, line in enumerate(lines, start=1))


def read_ticket(folder: Path) -> Ticket:
    """
    Read a Ticket from a folder holding ticket.json and its attachments.

    The code is kept raw, exactly as in the file: numerate() is applied when
    the prompt is built, so a tool that compiles the code gets the real file.

    Args:
        folder (Path): The folder holding ticket.json and the attached files.

    Returns:
        Ticket: The Ticket read from the folder.

    Raises:
        FileNotFoundError: ticket.json or an announced attachment is missing.
        ValueError: the attachments are not exactly one .c file and one .xml trace.
    """
    ticket_file = folder / "ticket.json"
    data = json.loads(ticket_file.read_text(encoding="utf-8"))

    code_files = {}
    trace = None
    for name in data.get("attachments", []):
        path = folder / name
        if not path.is_file():
            raise FileNotFoundError(f"Attachment {name} announced in {ticket_file} is missing")
        content = path.read_text(encoding="utf-8")
        if path.suffix == ".c":
            code_files[name] = content
        elif path.suffix == ".xml":
            trace = content
        else:
            raise ValueError(f"Unsupported attachment type in {ticket_file}: {name}")

    # shortcut: V0 handles exactly one .c file and one trace; several files come with ticket 05
    if len(code_files) != 1:
        raise ValueError(f"{ticket_file} must attach exactly one .c file, got {len(code_files)}")
    if trace is None:
        raise ValueError(f"{ticket_file} must attach a .xml trace")

    return Ticket(
        id=data["id"],
        subject=data.get("subject", ""),
        body=data.get("body", ""),
        code_files=code_files,
        trace=trace,
    )
