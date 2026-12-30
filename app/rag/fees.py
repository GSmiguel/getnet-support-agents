"""Makes every fee row say by itself what it applies to.

Getnet's fees change with the card brand, the monthly revenue and when the customer receives. The
site shows these around the table: as a tab name, as lines above it, or only in a dialog that
repeats the table. A row read alone ("Crédito: 2,85%") looks valid for everyone.

Only what the same page states is written into a row. Without a known brand, it is left as it is.
"""

import re

from app.rag.parser import Section

_ROW = re.compile(r"D[ée]bito: ?\d+[.,]\d+%; Cr[ée]dito: ?\d")
_BRAND = r"(?:Visa|Master(?:card)?|Elo|American Express|Amex|Hipercard)"
_BRANDS = re.compile(rf"{_BRAND}(?: ?/ ?{_BRAND})*")
_REVENUE = re.compile(r"(?:Até|Acima de) R\$ ?[\d.]+ ?mil")
_TERM = re.compile(r"\d+ dias? úte(?:is|il)")
_DECIMAL_POINT = re.compile(r"(\d)\.(\d+%)")

Labelled = tuple[str, str]  # the row as the page shows it, and with its conditions


def _leaf(section: Section) -> str:
    return section.heading.rsplit(" > ", 1)[-1]


def _rows_with_conditions(section: Section) -> tuple[Section, dict[str, list[Labelled]]]:
    """Move the brand and revenue written above each row into it. Also returns them by revenue."""
    brand = revenue = term = ""
    lines: list[str] = []
    above: list[str] = []  # conditions waiting for their row
    rows: dict[str, list[Labelled]] = {}
    for line in section.text.split("\n"):
        if _ROW.match(line):
            line = _DECIMAL_POINT.sub(r"\1,\2", line)  # the site mixes 1.39% and 1,39%
        if _BRANDS.fullmatch(line):
            brand, revenue = line, ""
            above.append(line)
        elif brand and _REVENUE.fullmatch(line):
            revenue = line
            above.append(line)
        elif revenue and _ROW.match(line):
            full = f"{brand}, faturamento {revenue[0].lower()}{revenue[1:]}{term}: {line}"
            rows.setdefault(revenue, []).append((line, full))
            lines.append(full)
            above.clear()
            revenue = ""
        else:
            if _leaf(section) == "Quando recebe" and _TERM.fullmatch(line):
                term = f", recebimento em {line}"
            lines += [*above, line]
            above.clear()
    return Section(section.heading, "\n".join([*lines, *above])), rows


def label_fees(sections: list[Section]) -> list[Section]:
    """The sections of one page, with the conditions of each fee inside its row."""
    by_revenue: dict[str, list[Labelled]] = {}
    result = []
    for section in sections:
        section, rows = _rows_with_conditions(section)
        result.append(section)
        for revenue, labelled in rows.items():
            by_revenue.setdefault(revenue, []).extend(labelled)

    for i, section in enumerate(result):
        # A tab shows one row and names no brand. The dialog has that row too, and the other
        # brands', so the tab receives them all: a fee must not hide that another one exists.
        known = by_revenue.get(_leaf(section), [])
        lines = []
        for line in section.text.split("\n"):
            same_row = any(line == shown for shown, _ in known)
            lines += [full for _, full in known] if same_row else [line]
        result[i] = Section(section.heading, "\n".join(lines))
    return result
