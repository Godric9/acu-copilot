from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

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


Category = Literal["code", "trace", "notation", "out_of_scope"]

CATEGORY_DESCRIPTION = (
    "Nature of the problem.\n"
    "- trace: the student points to a failure shown in the moulinette trace "
    "(a failing test, a wrong returned value or string, clang-format, clang-tidy). "
    "As soon as the student refers to a failing test, the category is trace.\n"
    "- code: the student asks about their own code without pointing to a failing test of the trace "
    "(a crash, a segfault, a wrong behaviour, a trace they cannot read).\n"
    "- notation: only the grade "
    "(how many tests to pass, which percentage of the test suite, how the grade is computed). "
    "A question that does not mention the grade is never notation.\n"
    "- out_of_scope: no concrete error: a simple question whose answer is easy to find, "
    "a general question about the subject, the course, the C language or a tool, "
    "or a request like 'debug this for me' without a precise error."
)


class Problem(BaseModel):
    """One precise difficulty raised in the Ticket, with exactly one category."""

    summary: str = Field(
        ...,
        description="One short sentence in French: what the student asks about this problem.",
    )
    category: Category = Field(..., description=CATEGORY_DESCRIPTION)
    failed_test: str | None = Field(
        ...,
        description="For a trace problem: the name of the failing testcase the student asks about, "
        "copied exactly from the name attribute in the trace. null for every other category.",
    )
    format_only: bool = Field(
        ...,
        description="true only for a trace problem whose failing test checks the layout of the code "
        "(clang-format), not its behaviour. false for everything else.",
    )

    def is_waiting(self) -> bool:
        """Only a Problème annexe waits for a choice of the Assistant."""
        return False

    def needs_diagnostic(self) -> bool:
        """A code or trace problem is debugged, except a format failure: running the formatter is enough."""
        return self.category in ("code", "trace") and not self.format_only


class Classification(BaseModel):
    """The Ticket split into its problems."""

    problems: list[Problem] = Field(
        ...,
        min_length=1,
        max_length=5,  # each problem can cost one thinking call: a mail must not set the budget
        description="Every distinct problem of the Ticket, in the order the student raises them, at most 5. "
        "Two questions about the same failure are one problem.",
    )


class ReopenedProblem(Problem):
    """One Problem of a Réouverture, linked to the history of the Ticket."""

    origin: int | None = Field(
        ...,
        description="Number of the problem of <history> that the student still talks about, "
        "or null for a new difficulty without link to the history.",
    )
    treat: SkipJsonSchema[bool] = False  # the Assistant asked to treat this Problème annexe now; the model never sees it

    @property
    def is_side(self) -> bool:
        """A Problème annexe: a new Problem, without link to the original ones."""
        return self.origin is None

    def is_waiting(self) -> bool:
        """A bug that belongs in another Ticket, unless the Assistant decides to treat it here."""
        return self.is_side and not self.treat and self.category in ("code", "trace")

    def needs_diagnostic(self) -> bool:
        return super().needs_diagnostic() and not self.is_waiting()


class ReopenedClassification(BaseModel):
    """The new mail of a reopened Ticket, split into its problems."""

    problems: list[ReopenedProblem] = Field(
        ...,
        min_length=1,
        max_length=5,
        description="Every distinct problem of the new mail, in the order the student raises them, at most 5. "
        "Two questions about the same failure are one problem.",
    )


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
        description="Dictionary mapping file names to their contents: the .c files attached to the ticket, possibly none.",
    )
    trace: str = Field(
        ...,
        description="Content of the moulinette trace (JUnit XML) attached to the ticket; empty when there is none.",
    )


FuzzyRule = Literal["F01", "F02", "F03", "F04", "F05"]


class RuleCheck(BaseModel):
    """The model's verdict on one Netiquette rule that needs judgement."""

    reason: str = Field(
        ...,
        description="One sentence in French, for the Assistant: quote the words of the ticket closest to breaking the rule, "
        "or say what is missing.",
    )
    respected: bool = Field(..., description="true when the ticket follows the rule, false when it breaks it.")


class NetiquetteChecks(BaseModel):
    """
    One verdict per rule: what the model answers.

    Asked for the broken rules only, the model also listed the rules it had checked
    and found respected. An explicit verdict leaves the sorting to the code.
    """

    F01: RuleCheck
    F02: RuleCheck
    F03: RuleCheck
    F04: RuleCheck
    F05: RuleCheck


class FuzzyFailure(BaseModel):
    """One Netiquette rule that needs judgement and that the Ticket seems to break."""

    rule: FuzzyRule
    reason: str


class NetiquetteReview(BaseModel):
    """The broken rules kept from NetiquetteChecks. The Assistant reads them; they never reject a Ticket."""

    failures: list[FuzzyFailure]


Action = Literal["compile_code", "run_tests", "check_style", "diagnose"]


class PlanStep(BaseModel):
    """One action on one Problem. The list of actions is closed."""

    action: Action
    problem: int


class Plan(BaseModel):
    """What the Agent will do to find the bugs, in order: the executions, and one diagnose per Problem."""

    reason: str
    steps: list[PlanStep]


class PlannedExecution(BaseModel):
    """One execution the model asks for. It cannot name another action: the schema refuses it."""

    action: Literal["compile_code", "run_tests"]
    problem: int = Field(..., ge=1, description="Number of the problem, as given in the question.")


class ExecutionPlan(BaseModel):
    """
    What the model chooses: which executions are worth their time before reading the code.

    The steps that are never optional (diagnose, check_style) are added by the code. Asked to
    write them too, the model forgot diagnose in 13 plans out of 21.
    """

    reason: str = Field(..., description="One short sentence in French: why these executions are enough.")
    steps: list[PlannedExecution] = Field(..., max_length=10, description="The executions in order, possibly none.")  # 5 problems x 2 actions


class ToolRun(BaseModel):
    """One call to a tool of the sandbox, and its result."""

    problem: int  # position in the Ticket, from 1
    tool: str
    # The statuses of sandbox.Execution, plus: refused (the call was not allowed) and unreachable (no sandbox).
    status: Literal["ok", "compile_error", "failed", "crash", "timeout", "refused", "unreachable"]
    test_code: str = ""
    output: str = ""


class Draft(BaseModel):
    """
    The draft proposed by the agent to the student ticket.
    """

    message: str = Field(
        ...,
        description="Reply to the student, in French: hints only, never corrected code or the fix.",
    )


class Critique(BaseModel):
    """The verdict on the reply to one Problem, before the Assistant reads it."""

    reason: str = Field(
        ...,
        description="One sentence in French, for the Assistant: quote the words of the reply closest to giving the correction, "
        "or say what does not match the Diagnostic.",
    )
    gives_fix: bool = Field(..., description="true when the reply gives the correction, in code or in words.")
    grounded: bool = Field(..., description="true when the reply is about the place and the error type of the Diagnostic.")

    @property
    def accepted(self) -> bool:
        return self.grounded and not self.gives_fix


class Decision(BaseModel):
    """What the Assistant decides about a Draft. Written by a human (or --auto-approve), never by the model."""

    # treat_side is not final: the Problèmes annexes are treated, then the Ticket waits again.
    action: Literal["approve", "edit", "reject", "treat_side"]
    message: str | None = None  # the reply that replaces the Draft, for edit only
    comment: str | None = None

    @model_validator(mode="after")
    def check_action(self) -> Self:
        if self.action == "edit" and not (self.message or "").strip():
            raise ValueError("une modification demande le texte modifié")
        if self.action == "reject" and not (self.comment or "").strip():
            raise ValueError("un rejet demande un commentaire")
        return self


if __name__ == "__main__":
    import json

    print(json.dumps(Diagnostic.model_json_schema(), indent=4, ensure_ascii=False))
