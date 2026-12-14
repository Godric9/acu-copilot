from typing import Literal

from pydantic import BaseModel, Field

ErrorType = Literal[
    "off-by-one",
    "missing-nul-terminator",
    "buffer-overflow",
    "memory-leak",
    "unchecked-null",
    "uninitialized-variable",
    "wrong-condition",
    "wrong-return-value",
    "integer-overflow",
    "coding-style",
    "other",
]

ERROR_TYPE_DESCRIPTION = (
    "Category of the bug. Choose the root cause, not its symptom: "
    "if a string lacks its '\\0' and a later read runs past the buffer, "
    "the type is missing-nul-terminator, not buffer-overflow. "
    "If two types fit, choose the more specific one.\n"
    "- off-by-one: a loop bound, an index or a size is wrong by exactly one, "
    "so the code handles one element too many or too few "
    "(for example an index that reaches the length of the array or string). "
    "An index off by one is off-by-one, even when it then reads or writes out of bounds.\n"
    "- missing-nul-terminator: a string built by the student does not end with '\\0'.\n"
    "- buffer-overflow: the code reads or writes outside an array or an allocated block, "
    "for a reason other than off-by-one or a missing '\\0'.\n"
    "- memory-leak: memory from malloc, calloc or realloc is never freed on some path.\n"
    "- unchecked-null: a pointer that can be NULL (an argument or a malloc result) "
    "is dereferenced without a check.\n"
    "- uninitialized-variable: a variable or allocated memory is read before it gets a value.\n"
    "- wrong-condition: an if, while or for condition tests the wrong thing "
    "(wrong operator, wrong variable, inverted logic), and the error is not off by one.\n"
    "- wrong-return-value: the function returns the wrong value or variable, "
    "or reaches its end without a return on some path.\n"
    "- integer-overflow: an arithmetic result goes outside the range of its type, "
    "for example the product of two large int values. "
    "Never use it for an index or a length that is off by one.\n"
    "- coding-style: the code breaks a coding style rule without a functional bug.\n"
    "- other: no type above fits."
)


class Diagnostic(BaseModel):
    """
    Location of the bug in the student's C code that explains why the moulinette tests fail.
    """

    file: str = Field(
        ...,
        description="The name of the file where the bug was detected in the student code.",
    )
    function: str = Field(
        ...,
        description="Name of the student's function that contains the faulty code. If the failing test calls a function that delegates to another one, give the function where the faulty code actually is, not the one the test calls.",
    )
    line: int = Field(
        ...,
        ge=1,
        description="Line number in the student's source file, as shown in the numbered listing. Never use a line number from the trace: those refer to test files.",
    )
    explanation: str = Field(
        ...,
        description="One sentence describing the cause of the bug. Never include corrected code or the fix.",
    )
    error_type: ErrorType = Field(..., description=ERROR_TYPE_DESCRIPTION)


class Ticket(BaseModel):
    """
    A ticket is a mail sent by the student, which asks for a debug or a question.
    """

    id: str = Field(
        ...,
        description="Unique identifier of the ticket.",
    )
    sender: str = Field(
        ...,
        description="From header of the mail, as sent by the student.",
    )
    subject: str = Field(
        ...,
        description="Subject of the ticket.",
    )
    mime_types: list[str] = Field(
        ...,
        description="Content type of every MIME part, in mail order; the first one is the whole mail.",
    )
    body: str = Field(
        ...,
        description="Plain-text body of the ticket, line endings normalized to \\n.",
    )
    code_files: dict[str, str] = Field(
        ...,
        description="Dictionary mapping file names to their contents, representing the code files attached to the ticket.",
    )
    trace: str = Field(
        ...,
        description="Content of the moulinette trace (JUnit XML) attached to the ticket.",
    )


FuzzyRule = Literal["F01", "F02", "F03", "F04", "F05"]


class FuzzyFailure(BaseModel):
    """One Netiquette rule that needs judgement and that the Ticket seems to break."""

    rule: FuzzyRule = Field(..., description="Id of the broken rule, from the list in the instructions.")
    reason: str = Field(
        ...,
        description="One sentence in French, for the Assistant: what in the subject or the body breaks the rule.",
    )


class NetiquetteReview(BaseModel):
    """Judgement of the Netiquette rules that a program cannot check. The Assistant reads it; it never rejects."""

    failures: list[FuzzyFailure] = Field(
        ...,
        description="The rules the Ticket clearly breaks; an empty list when it follows them all. When unsure, leave the rule out.",
    )


class Draft(BaseModel):
    """
    The draft proposed by the agent to the student ticket.
    """

    message: str = Field(
        ...,
        description="Reply to the student, in French: hints only, never corrected code or the fix.",
    )


if __name__ == "__main__":
    import json

    print(json.dumps(Diagnostic.model_json_schema(), indent=4, ensure_ascii=False))
