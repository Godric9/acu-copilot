from email import policy
from email.parser import BytesParser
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


def read_ticket(path: Path) -> Ticket:
    """
    Read a Ticket from a mail file (.eml): headers, plain-text body and attachments.

    The Ticket id is the file name without its extension (T-001.eml gives T-001).
    The code is kept raw, exactly as attached: numerate() is applied when the
    prompt is built, so a tool that compiles the code gets the real file.

    Args:
        path (Path): The .eml file of the Ticket.

    Returns:
        Ticket: The Ticket read from the mail.

    Raises:
        OSError: the file cannot be read.
        ValueError: the attachments are not exactly one .c file and one .xml trace.
    """
    with path.open("rb") as f:
        mail = BytesParser(policy=policy.default).parse(f)

    body = None
    code_files = {}
    trace = None
    for part in mail.walk():
        if part.is_multipart() or part.get_content_type() == "application/pgp-signature":
            continue
        name = part.get_filename()
        if part.get_content_disposition() == "attachment" and name:
            if name.endswith(".c"):
                code_files[name] = part.get_content()
            elif name.endswith(".xml"):
                trace = part.get_content()
            else:
                raise ValueError(f"Unsupported attachment type in {path}: {name}")
        elif body is None and part.get_content_maintype() == "text":
            # The first text part is the message, even if it is HTML: rule N11 rejects that later.
            body = part.get_content().replace("\r\n", "\n")

    # shortcut: V0 handles exactly one .c file and one trace; several files come with ticket 05
    if len(code_files) != 1:
        raise ValueError(f"{path} must attach exactly one .c file, got {len(code_files)}")
    if trace is None:
        raise ValueError(f"{path} must attach a .xml trace")

    return Ticket(
        id=path.stem,
        sender=str(mail.get("From", "")),
        subject=str(mail.get("Subject", "")),
        mime_types=[part.get_content_type() for part in mail.walk()],
        body=body or "",
        code_files=code_files,
        trace=trace,
    )
