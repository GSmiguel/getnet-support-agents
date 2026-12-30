"""Deterministic masking of card numbers, security codes, passwords, CPFs and contacts."""

import re
from dataclasses import dataclass, field

# A run of digit groups. It may hold more than the card: "4111 1111 1111 1111 12/28 123".
_DIGIT_RUN = re.compile(r"(?<!\w)\d(?:[ \u00a0.-]{0,3}\d){12,}(?!\w)")
# Expiry date and security code typed right after a card, without saying what they are.
_AFTER_CARD = re.compile(
    r"(\[card number removed\](?:[ ,;]+\d{2} ?[/ -] ?(?:\d{4}|\d{2}))?[ ,;]+)"
    r"\d{3,4}(?![\w%]|[.,:/]\d)"
)
_CPF = re.compile(r"(?<![\w.])\d{3}[. ]?\d{3}[. ]?\d{3}[- ]?\d{2}(?!\w)")
_SECRET = re.compile(
    r"\b(cvv2?|cvc2?|c[oó]d(?:igo)?\.? de seguran[cç]a|security code"
    r"|senha|password|contrase[nñ]a|pin)"
    r"((?:\s+(?:d[aeo]|of|for|my|the|meu|minha|cart[aã]o|card|app|aplicativo|portal|conta|account))*"
    r"\s*(?:is|es|é|eh)?\s*[:=]?\s*)(\d{3,8})\b",
    re.I,
)

# With letters, only when it also has a digit or symbol: "minha senha é fraca" is not a password.
_MIXED_SECRET = re.compile(
    r"\b(senha|password|contrase[nñ]a)"
    r"((?:\s+(?:d[aeo]|of|for|my|the|meu|minha|cart[aã]o|card|app|aplicativo|portal|conta|account))*"
    r"\s*(?:is\s|es\s|é\s|eh\s|[:=])\s*)((?=[^\s,;]*[\d@#$%&*_])[^\s,;]{4,})",
    re.I,
)
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Needs the area code, so Getnet's own channels (4002-4000, 0800-648-8000) never match.
_PHONE = re.compile(
    r"(?<![\w.,/-])(?:\+?55[ .-]?)?"
    r"(?:\([1-9]{2}\) ?9?\d{4}[ .-]?\d{4}|[1-9]{2}[ .-]?9\d{4}[ .-]?\d{4}|[1-9]{2} \d{4}-\d{4})"
    r"(?![\w/]|[.,-]\d)"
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


def _is_card(digits: str) -> bool:
    return 13 <= len(digits) <= 19 and digits[0] in "23456" and _luhn(digits)


def _valid_cpf(digits: str) -> bool:
    if len(set(digits)) == 1:
        return False
    for size in (9, 10):
        total = sum(int(d) * (size + 1 - i) for i, d in enumerate(digits[:size]))
        if (total * 10 % 11) % 10 != int(digits[size]):
            return False
    return True


def _mask_cards(run: str) -> str:
    """Mask every sequence of whole digit groups that forms a card, wherever it sits in the run."""
    groups = list(re.finditer(r"\d+", run))
    covered: set[int] = set()
    for first in range(len(groups)):
        digits = ""
        for last in range(first, len(groups)):
            digits += groups[last].group()
            if len(digits) > 19:
                break
            if _is_card(digits):
                covered.update(range(first, last + 1))
    out, position = "", 0
    for i in sorted(covered):
        if i - 1 not in covered:
            out += run[position : groups[i].start()] + "[card number removed]"
        position = groups[i].end()
    return out + run[position:]


def mask(text: str) -> Masked:
    found: list[str] = []

    def card(match: re.Match) -> str:
        masked = _mask_cards(match.group())
        if masked != match.group():
            found.append("card number")
        return masked

    def cpf(match: re.Match) -> str:
        if not _valid_cpf(re.sub(r"\D", "", match.group())):
            return match.group()
        found.append("CPF")
        return "[CPF removed]"

    def secret(match: re.Match) -> str:
        found.append("secret")
        return f"{match[1]}{match[2] if match.re is _SECRET else ''}[removed]"

    text = _DIGIT_RUN.sub(card, text)
    text = _AFTER_CARD.sub(secret, text)
    text = _CPF.sub(cpf, text)
    text = _SECRET.sub(secret, text)
    return Masked(text, list(dict.fromkeys(found)))


def mask_input(text: str) -> Masked:
    """What the customer typed. Contacts are masked only here: a reply may quote Getnet's own."""
    masked = mask(text)

    def replace(pattern: re.Pattern, name: str, new: str) -> None:
        masked.text, count = pattern.subn(new, masked.text)
        if count and name not in masked.found:
            masked.found.append(name)

    replace(_MIXED_SECRET, "secret", r"\1\2[removed]")
    replace(_EMAIL, "e-mail", "[e-mail removed]")
    replace(_PHONE, "phone", "[phone removed]")
    return masked
