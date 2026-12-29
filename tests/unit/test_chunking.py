import pytest

from app.rag.chunking import MAX_CHARS, WINDOW_WORDS, chunk_sections, extract_error_codes, windows
from app.rag.parser import Section


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Erro ADQ 1-06", ["ADQ-1-06"]),
        ("adq106 na tela", ["ADQ-1-06"]),
        ("ADQ-4-91 e IDL 1-04", ["ADQ-4-91", "IDL-1-04"]),
        ("erro S 2074", ["S-2074"]),
        ("vendi R$ 106,00 em 2024", []),
    ],
)
def test_error_codes(text, expected):
    assert extract_error_codes(text) == expected


def test_long_section_is_split_without_losing_text():
    sentences = [f"Frase número {i} sobre recebíveis." for i in range(200)]
    chunks = chunk_sections("T", [Section("H", " ".join(sentences))])
    assert len(chunks) > 1
    assert all(len(c.content) <= MAX_CHARS + 10 for c in chunks)
    joined = " ".join(c.content for c in chunks)
    assert all(s in joined for s in sentences)


def test_windows_cover_every_word_and_carry_the_title():
    chunk = chunk_sections("Título | Getnet", [Section("", " ".join(map(str, range(200))))])[0]
    result = windows("Título | Getnet", chunk)
    assert all(w.startswith("Título: ") for w in result)
    assert all(len(w.split()) <= WINDOW_WORDS + 1 for w in result)
    assert set(map(str, range(200))) <= set(" ".join(result).split())
