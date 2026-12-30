"""A fee without its brand and revenue tier looks valid for everyone."""

import json
import re
from pathlib import Path

from app.rag.chunking import MAX_CHARS, chunk_sections
from app.rag.fees import label_fees
from app.rag.parser import Section

VISA, ELO = "Débito: 0,89%; Crédito: 2,85%", "Débito: 2,69%; Crédito: 4,65%"
DIALOG = Section(
    "Taxas > Quando recebe",
    "2 dias úteis\nFaturamento:\nVisa / Master\nAté R$ 10 mil\nDébito: 1.39%; Crédito: 3.49%\n"
    f"Acima de R$ 40 mil\n{VISA}\nElo / American Express\nAcima de R$ 40 mil\n{ELO}\n"
    "R$ 79,90/mês",
)
TERM = "recebimento em 2 dias úteis"
VISA_ROW = f"Visa / Master, faturamento acima de R$ 40 mil, {TERM}: {VISA}"
ELO_ROW = f"Elo / American Express, faturamento acima de R$ 40 mil, {TERM}: {ELO}"
SNAPSHOT = Path(__file__).parents[2] / "data" / "snapshot.jsonl"
FEE_ROW = re.compile(r"D[ée]bito: ?\d+[.,]\d+%; Cr[ée]dito: ?\d")


def test_brand_revenue_and_term_move_into_the_row():
    (section,) = label_fees([DIALOG])
    assert section.text.split("\n") == [
        "2 dias úteis",
        "Faturamento:",
        f"Visa / Master, faturamento até R$ 10 mil, {TERM}: Débito: 1,39%; Crédito: 3,49%",
        VISA_ROW,
        ELO_ROW,
        "R$ 79,90/mês",
    ]


def test_tab_that_names_no_brand_receives_every_brand_of_its_tier():
    tab = Section("Taxas > Acima de R$ 40 mil", f"{VISA}\nDesconto de R$ 239,70.")
    labelled = label_fees([tab, DIALOG])[0]
    assert labelled.text.split("\n") == [VISA_ROW, ELO_ROW, "Desconto de R$ 239,70."]


def test_nothing_is_assumed_when_the_page_does_not_say_the_brand():
    sections = [
        Section("Taxas > Acima de R$ 40 mil", "Débito: 0,50%; Crédito: 1,00%"),  # other values
        Section("Taxas > Acima de R$ 80 mil", VISA),  # the dialog does not have this tier
        Section("Get Tap", "Cadastre-se\nDébito: 0,99%; Crédito: 2,98%"),
    ]
    assert label_fees([*sections, DIALOG])[:3] == sections


def test_conditions_with_no_row_are_kept():
    section = Section("Planos", "Visa / Master\nAcima de R$ 40 mil\nConsulte\nElo\nAté R$ 10 mil")
    assert label_fees([section]) == [section]


def test_rows_keep_their_conditions_when_a_long_table_is_split():
    row = "; ".join(["Débito: 0,89%; Crédito: 2,85%", *(f"Crédito {n}x: 9,99%" for n in range(20))])
    lines = [f"Acima de R$ {n} mil\n{row}" for n in range(10, 90, 10)]
    chunks = chunk_sections("T", [Section("Taxas", "\n".join(["Elo", *lines]))])
    assert len(chunks) > 1 and all(len(c.content) <= MAX_CHARS + 20 for c in chunks)
    rows = [line for c in chunks for line in c.content.split("\n") if FEE_ROW.search(line)]
    assert len(rows) == 8
    assert all(line.startswith("Elo, faturamento acima de R$") for line in rows)


def test_every_published_fee_by_revenue_says_its_brand():
    """On the real pages. If the site changes its layout, this fails instead of the customer."""
    by_brand, unlabelled = 0, set()
    for record in map(json.loads, SNAPSHOT.read_text().splitlines()):
        for chunk in chunk_sections(record["title"], [Section(**s) for s in record["sections"]]):
            heading = ""
            for line in chunk.content.split("\n"):
                heading = line if line.startswith("## ") else heading
                if FEE_ROW.match(line):
                    unlabelled.add(heading.rsplit(" > ", 1)[-1])
                elif FEE_ROW.search(line):
                    assert re.match(r"(Visa / Master|Elo / American Express), faturamento", line)
                    by_brand += 1
    assert by_brand >= 30
    # Products with a single table, for which the pages name no brand.
    assert unlabelled <= {
        "Get Lite",
        "Get Tap",
        "Link de pagamento*",
        "Quando recebe",
        "A maquininha ideal para o seu negócio aqui:",
    }
