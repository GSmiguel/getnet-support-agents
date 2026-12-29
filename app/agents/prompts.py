from functools import lru_cache
from pathlib import Path

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
LANGUAGES = {"pt": "Brazilian Portuguese", "en": "English", "es": "Spanish"}


@lru_cache
def load(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text().strip()


def quoted(tag: str, text: str) -> str:
    """Delimit untrusted text. The closing tag is removed so the text cannot end it early."""
    return f"<{tag}>\n{text.replace(f'</{tag}>', '')}\n</{tag}>"
