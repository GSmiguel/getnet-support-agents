"""Checks that a text only contains numbers and links present in its source."""

import re

_URL = re.compile(r"(?:https?://|\bwww\.)[^\s)\]>\"']+")
_LIST_MARKER = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?\d{1,2}[.)]\s", re.M)
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_TIME = re.compile(r"\b(\d{1,2})(?:[:h](\d{2})(?:min)?)?(?!:?\d)(?:\s?([ap])\.?\s?m\b)?", re.I)
_IN_THOUSANDS = re.compile(r"\b(\d{1,3}(?:[.,]\d{1,2})?)\s?(?:mil|thousand|k)\b", re.I)
# "1 euro = R$ 6,00": the 1 says what the rate is for. It is not a figure to be confirmed.
_RATE_UNIT = re.compile(
    r"(?:\b(?:EUR|USD)|US\$|€)\s?1(?![\d.,]*\d)|"
    r"(?<![\d.,])1\s(?:euro|d[oó]lar|(?:US )?dollar|EUR|USD)\b",
    re.I,
)
_PARENTHESES = re.compile(r"\([^()]*\)")
_CLAUSE = re.compile(r"[,;]\s+|\s+[–—]\s+")
_CONDITION = re.compile(
    r"\b(?:if|unless|only|except|above|below|over|under|until|from|up to|at least|se|só|somente|"
    r"apenas|exceto|acima|abaixo|até|a partir|si|sólo|solo|salvo|excepto|encima|debajo|hasta)\b",
    re.I,
)
_MONTH = r"(?:jan|ene|feb|fev|mar|apr|abr|may|mai|jun|jul|aug|ago|sep|set|oct|out|nov|dec|dez|dic)"
_DATE = re.compile(
    rf"\d{{4}}-\d\d-\d\d|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|\b{_MONTH}[a-zç]*\.?\s\d{{1,2}}\b|"
    rf"\b\d{{1,2}}\s(?:de\s)?{_MONTH}[a-zç]*|\b20\d\d\b",
    re.I,
)
_CLOCK_TIME = re.compile(r"\b\d{1,2}[:h]\d{2}(?::\d{2})?(?:min)?\b")
_THOUSANDS = re.compile(r"[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*")


def _urls(text: str) -> set[str]:
    return {u.rstrip(".,;:!?*") for u in _URL.findall(text)}


def _value(number: str) -> str:
    """One spelling per value: "1.234,50" and "1,234.50" are equal; "3,15" and "31,5" are not."""
    whole, decimals = number, ""
    if not _THOUSANDS.fullmatch(number):
        head, separator, tail = re.match(r"(.*?)(?:([.,])(\d+))?$", number).groups()
        if separator and (head.isdigit() or _THOUSANDS.fullmatch(head) and separator not in head):
            whole, decimals = head, tail.rstrip("0")
        elif not number.isdigit():
            return number  # a time, a date or a version: compared as written
    whole = re.sub(r"\D", "", whole)
    return f"{whole}.{decimals}" if decimals else whole


def _clock(match: re.Match) -> str:
    """One spelling per time: "08h35" is "8:35 am", and "21h" is "9pm"."""
    hour, minutes, half = int(match[1]), match[2], (match[3] or "").lower()
    if not (minutes or half) or hour > (12 if half else 23):
        return match[0]
    if half:
        hour = hour % 12 + (12 if half == "p" else 0)
    return f"{hour}:{minutes}" if int(minutes or 0) else str(hour)


def _in_full(match: re.Match) -> str:
    """ "R$ 10 mil" on the page is "R$ 10,000" in an answer in English."""
    return str(round(float(match[1].replace(",", ".")) * 1000))


def _numbers(text: str) -> set[str]:
    text = _IN_THOUSANDS.sub(_in_full, _LIST_MARKER.sub("", _URL.sub("", text)))
    text = _RATE_UNIT.sub("", text)
    text = _TIME.sub(_clock, text)
    return {_value(n) for n in _NUMBER.findall(text)}


def unsupported_figures(text: str, excerpts: list[str]) -> list[str]:
    """Numbers in the text that no excerpt contains."""
    return sorted(_numbers(text) - _numbers("\n".join(excerpts)))


def _trim(sentence: str, figures: set[str]) -> str:
    """The sentence without the details that contain these figures, or "" if it cannot be saved."""

    def bad(part: str) -> bool:
        return bool(_numbers(part) & figures)

    def keep(parts: list[str]) -> list[str] | None:
        """None when a dropped part is a condition: without it, the rest would mislead."""
        if any(bad(p) and _CONDITION.search(p) for p in parts):
            return None
        return [p for p in parts if not bad(p)]

    if not bad(sentence):
        return sentence
    for group in _PARENTHESES.findall(sentence):
        if (kept := keep(_CLAUSE.split(group[1:-1]))) is None:
            return ""
        sentence = sentence.replace(group, f"({', '.join(kept)})" if kept else "")
    sentence = re.sub(r"\s+(?=[.,;!?]|$)", "", sentence)
    if bad(sentence):
        end = re.search(r"[.!?]*$", sentence)[0]
        kept = keep(_CLAUSE.split(sentence.removesuffix(end)))
        # What is left must still say something: a confirmed figure other than a date.
        if not kept or not _numbers(_DATE.sub("", ", ".join(kept))):
            return ""
        sentence = ", ".join(kept) + end
    return sentence if sentence.count("**") % 2 == 0 else sentence.replace("**", "")


def without_figures(text: str, figures: list[str]) -> str:
    """The text without these figures, keeping the confirmed ones that share a sentence."""
    lines = []
    for line in text.split("\n"):
        sentences = re.split(r"(?<=[.!?])\s+(?=\D)", line)
        kept = [t for s in sentences if (t := _trim(s, set(figures)))]
        if kept or not line.strip():
            lines.append(" ".join(kept))
    return "\n".join(lines).strip()


def lost_its_point(answer: str, cut: str) -> bool:
    """Whether cutting figures took the opening sentence, which holds the answer, and left none.

    What remains then is a source and a date, which say nothing on their own."""

    def opening(text: str) -> str:
        return text.replace("**", "")[:12]

    figures = _numbers(_CLOCK_TIME.sub("", _DATE.sub("", cut)))
    return not figures and opening(answer) != opening(cut)


def invented_facts(source: str, rewrite: str) -> list[str]:
    """Numbers and links present in the rewrite but absent from the source."""

    def bare(url: str) -> str:
        return url.split("://")[-1]

    known = {bare(u) for u in _urls(source)}
    links = {u for u in _urls(rewrite) if bare(u) not in known}
    return sorted((_numbers(rewrite) - _numbers(source)) | links)
