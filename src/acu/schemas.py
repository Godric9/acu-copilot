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

class Diagnostic(BaseModel):
    """
    Location of the bug in the student's C code that explains why the moulinette tests fail.
    """
    file: str = Field(..., description="The name of the file where the bug was detected in the student code.")
    function: str = Field(..., description="Name of the student's function that contains the faulty code. If the failing test calls a function that delegates to another one, give the function where the faulty code actually is, not the one the test calls.")
    line: int = Field(..., ge=1, description="Line number in the student's source file, as shown in the numbered listing. Never use a line number from the trace: those refer to test files.")
    error_type: ErrorType = Field(..., description="Category of the bug, chosen from the allowed values.")
    explanation: str = Field(..., description="One sentence describing the cause of the bug. Never include corrected code or the fix.")

if __name__ == "__main__":
    import json
    print(json.dumps(Diagnostic.model_json_schema(), indent=4, ensure_ascii=False))
