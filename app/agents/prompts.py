import re
from functools import lru_cache
from pathlib import Path

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
WRITERS = ("knowledge", "support", "personality")  # their text reaches the customer
LANGUAGES = {"pt": "Brazilian Portuguese", "en": "English", "es": "Spanish"}


@lru_cache
def load(name: str) -> str:
    """The rules every agent follows, the voice of those who write to the customer, the role."""
    files = ["guidelines", *(["voice"] if name in WRITERS else []), name]
    return "\n\n".join((PROMPTS / f"{f}.md").read_text().strip() for f in files)


def quoted(tag: str, text: str) -> str:
    """Delimit untrusted text. The closing tag is removed so the text cannot end it early."""
    closing, removed = re.compile(rf"<\s*/\s*{tag}\s*>", re.I), 1
    while removed:  # removing one tag can join the halves of another
        text, removed = closing.subn("", text)
    return f"<{tag}>\n{text}\n</{tag}>"
