from pathlib import Path

PROMPTS_DIR = Path(__file__).parent


def load_prompt(name: str) -> str:
    """Return the text of src/acu/prompts/<name>.md, for example load_prompt("diagnose")."""
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
