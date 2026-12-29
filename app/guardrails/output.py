"""Checks that the Personality rewrite did not invent facts."""

import re

_URL = re.compile(r"https?://[^\s)\]>\"']+")
_LIST_MARKER = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?\d{1,2}[.)]\s", re.M)
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


def _urls(text: str) -> set[str]:
    return {u.rstrip(".,;:!?*") for u in _URL.findall(text)}


def _numbers(text: str) -> set[str]:
    # Digits only, so "R$ 1.234,50" and "R$ 1,234.50" are the same fact.
    text = _LIST_MARKER.sub("", _URL.sub("", text))
    return {re.sub(r"\D", "", n) for n in _NUMBER.findall(text)}


def invented_facts(source: str, rewrite: str) -> list[str]:
    """Numbers and links present in the rewrite but absent from the source."""
    return sorted((_numbers(rewrite) - _numbers(source)) | (_urls(rewrite) - _urls(source)))
