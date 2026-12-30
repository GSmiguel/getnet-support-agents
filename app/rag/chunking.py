import re
from dataclasses import dataclass, field

from app.rag.fees import label_fees
from app.rag.parser import Section

MAX_CHARS = 1500
MIN_CHARS = 350
WINDOW_WORDS = 60
WINDOW_STRIDE = 45

_CODE = re.compile(
    r"\b(ADQ|IDL)[\s-]*(\d)[\s-]*(\d{2})\b|\b(?:erro|error|c[oó]digo|code)\s+S[\s-]*(\d{4})\b", re.I
)


def extract_error_codes(text: str) -> list[str]:
    """Normalise terminal error codes: 'adq 1-06', 'ADQ106' -> 'ADQ-1-06'."""
    codes = []
    for prefix, major, minor, s_code in _CODE.findall(text):
        codes.append(f"S-{s_code}" if s_code else f"{prefix.upper()}-{major}-{minor}")
    return list(dict.fromkeys(codes))


@dataclass
class Chunk:
    heading: str
    content: str
    error_codes: list[str] = field(default_factory=list)


def _split(text: str) -> list[str]:
    parts, current = [], ""
    for line in text.split("\n"):
        pieces = [line] if len(line) <= MAX_CHARS else re.split(r"(?<=[.!?])\s+", line)
        for piece in pieces:
            if current and len(current) + len(piece) + 1 > MAX_CHARS:
                parts.append(current)
                current = ""
            current = f"{current}\n{piece}" if current else piece
    return [*parts, current] if current else parts


def chunk_sections(title: str, sections: list[Section]) -> list[Chunk]:
    """One chunk per section; short neighbours are merged so no chunk lacks context."""
    chunks: list[Chunk] = []
    pending_heading, pending = "", ""

    def flush() -> None:
        nonlocal pending, pending_heading
        if pending:
            codes = extract_error_codes(f"{title}\n{pending}") if "erro" in title.lower() else []
            chunks.append(Chunk(pending_heading or title, pending, codes))
        pending_heading, pending = "", ""

    for section in label_fees(sections):
        for part in _split(section.text):
            leaf = section.heading
            block = f"## {leaf}\n{part}" if leaf else part
            if pending and (len(pending) + len(block) > MAX_CHARS or len(pending) >= MIN_CHARS):
                flush()
            if not pending:
                pending_heading, pending = section.heading, block
            else:
                pending = f"{pending}\n\n{block}"
    flush()
    return chunks


def windows(title: str, chunk: Chunk) -> list[str]:
    """Short overlapping passages for the embedding model, each prefixed with the title."""
    words = chunk.content.replace("## ", "").split()
    starts = range(0, max(1, len(words) - (WINDOW_WORDS - WINDOW_STRIDE)), WINDOW_STRIDE)
    prefix = " ".join(title.split("|")[0].split()[:14])
    return [f"{prefix}: {' '.join(words[s : s + WINDOW_WORDS])}" for s in starts]
