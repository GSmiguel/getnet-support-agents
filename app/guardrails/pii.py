"""Deterministic masking of card numbers, security codes and CPFs."""

import re
from dataclasses import dataclass, field

_CARD = re.compile(r"(?<![\w.])\d(?:[ -]?\d){12,18}(?![\w])")
_CPF = re.compile(r"(?<![\w.])\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?![\w])")
_SECRET = re.compile(
    r"\b(cvv|cvc|c[oó]d(?:igo)?\.? de seguran[cç]a|security code|senha|password|pin)"
    r"(\s*(?:[:=]|is|é|eh)?\s*)(\d{3,8})\b",
    re.I,
)


@dataclass
class Masked:
    text: str
    found: list[str] = field(default_factory=list)


def _luhn(digits: str) -> bool:
    total = 0
    for i, char in enumerate(reversed(digits)):
        n = int(char) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _valid_cpf(digits: str) -> bool:
    if len(set(digits)) == 1:
        return False
    for size in (9, 10):
        total = sum(int(d) * (size + 1 - i) for i, d in enumerate(digits[:size]))
        if (total * 10 % 11) % 10 != int(digits[size]):
            return False
    return True


def mask(text: str) -> Masked:
    found: list[str] = []

    def replace(kind: str, valid):
        def inner(match: re.Match) -> str:
            digits = re.sub(r"\D", "", match.group())
            if not valid(digits):
                return match.group()
            found.append(kind)
            return f"[{kind} removed]"

        return inner

    def secret(match: re.Match) -> str:
        found.append("secret")
        return f"{match[1]}{match[2]}[removed]"

    text = _CARD.sub(replace("card number", _luhn), text)
    text = _CPF.sub(replace("CPF", _valid_cpf), text)
    text = _SECRET.sub(secret, text)
    return Masked(text, list(dict.fromkeys(found)))
