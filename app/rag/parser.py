"""Turns a Getnet page into clean, titled sections.

The site is built on Adobe Experience Manager: tabs, accordions and fee tables are
plain HTML, but lose their meaning when flattened. This parser keeps the tab name and
the accordion question as headings and rebuilds fee tables as "column: value" pairs.
"""

import re
from dataclasses import dataclass

from bs4 import BeautifulSoup, Comment, Tag

NOISE = "script, style, noscript, svg, header, footer, nav, form, template, iframe"
NOISE_CLASSES = (
    "[class*=backbutton], [class*=breadcrumb], .cmp-button, [class*=form-email], [role=tablist]"
)
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
BLOCKS = {*HEADINGS, "p", "li", "ul", "ol", "div", "section", "article", "main", "table", "pre"}
TABLE_OMITTED = (
    "[Tabela de taxas interativa: os valores dependem de seleção e estão na página de origem.]"
)


@dataclass
class Section:
    heading: str
    text: str


@dataclass
class Page:
    title: str
    sections: list[Section]


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()
    return re.sub(r"\s+([,.;:!?%)])", r"\1", text)


def _cell_values(cell: Tag) -> list[str]:
    options = cell.select(".table-dynamic__selector-option-text")
    if options:
        return [_clean(o.get_text(" ")) for o in options]
    return [v for v in (_clean(s) for s in cell.find_all(string=True)) if v]


def render_table(table: Tag) -> str:
    """Rebuild a table, or say it was omitted when columns and values do not line up."""
    rows = [r.find_all(["td", "th"], recursive=False) for r in table.find_all("tr")]
    rows = [r for r in rows if r]
    if len(rows) < 2:
        return " | ".join(_clean(c.get_text(" ")) for r in rows for c in r)

    if table.select_one(".table-dynamic__selector-option-text"):
        columns = [v for c in rows[0] for v in _cell_values(c)]
        lines = []
        for row in rows[1:]:
            values = [v for c in row for v in _cell_values(c)]
            if len(values) != len(columns) or not all(re.search(r"\d", v) for v in values):
                return TABLE_OMITTED
            lines.append("; ".join(f"{c}: {v}" for c, v in zip(columns, values, strict=True)))
        return "\n".join(lines)

    header = [_clean(c.get_text(" ")) for c in rows[0]]
    if not any(header) or any(len(r) != len(header) for r in rows):
        body = [" | ".join(_clean(c.get_text(" ")) for c in r) for r in rows]
        return "\n".join(b for b in body if re.search(r"\w", b))
    return "\n".join(
        "; ".join(
            f"{h}: {_clean(c.get_text(' '))}" if h else _clean(c.get_text(" "))
            for h, c in zip(header, row, strict=True)
        )
        for row in rows[1:]
    )


def _replace(tag: Tag, soup: BeautifulSoup, name: str, text: str) -> None:
    new = soup.new_tag(name)
    new.string = text
    tag.replace_with(new)


def parse_page(html: str) -> Page:
    soup = BeautifulSoup(html, "html.parser")
    title = _clean(soup.title.get_text()) if soup.title else ""
    body = soup.find("main") or soup.body or soup

    tab_names = {
        t["aria-controls"]: _clean(t.get_text(" "))
        for t in body.select("[role=tab][aria-controls]")
    }
    for comment in body.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for tag in body.select(f"{NOISE}, {NOISE_CLASSES}"):
        tag.decompose()
    for table in body.find_all("table"):
        text = render_table(table)
        # A <pre> keeps one line per table row through the walk below.
        _replace(table, soup, "pre", text)
    for item in body.select(".cmp-accordion__item"):
        if header := item.select_one(".cmp-accordion__header"):
            _replace(header, soup, "h3", _clean(header.get_text(" ")))
    for panel in body.select("[role=tabpanel][id]"):
        if name := tab_names.get(panel["id"]):
            marker = soup.new_tag("h2")
            marker.string = name
            marker["data-tab"] = "1"
            panel.insert(0, marker)

    sections: list[Section] = []
    lines: list[str] = []
    path: list[tuple[int, str]] = []

    def flush() -> None:
        # Only adjacent repeats are layout duplicates: numbered procedures legitimately
        # repeat a step ("the screen turns green") between others.
        text = "\n".join(line for i, line in enumerate(lines) if i == 0 or line != lines[i - 1])
        lines.clear()
        if re.search(r"\w{3}", text):
            sections.append(Section(" > ".join(dict.fromkeys(h for _, h in path)), text))

    def emit(text: str) -> None:
        # AEM leaks data-layer attributes as text when markup is malformed.
        if text and '"@type"' not in text and '"xdm:' not in text and "data-cmp-" not in text:
            lines.append(text)

    def walk(node: Tag) -> None:
        inline: list[str] = []

        def end_inline() -> None:
            emit(_clean("".join(inline)))
            inline.clear()

        for child in node.children:
            if not isinstance(child, Tag):
                inline.append(str(child))
            elif child.name in HEADINGS:
                end_inline()
                if text := _clean(child.get_text(" ")):
                    flush()
                    level = 2 if child.has_attr("data-tab") else int(child.name[1])
                    while path and path[-1][0] >= level:
                        path.pop()
                    path.append((level, text))
            elif child.name == "pre":
                end_inline()
                for line in child.get_text().splitlines():
                    emit(line)
            elif child.name not in BLOCKS and child.find(list(BLOCKS)) is None:
                inline.append(f" {child.get_text(' ')} ")
            else:
                end_inline()
                if child.find(list(BLOCKS)) is None:
                    text = _clean(child.get_text(" "))
                    emit(f"- {text}" if child.name == "li" and text else text)
                else:
                    walk(child)
        end_inline()

    walk(body)
    flush()

    unique = {(s.heading, s.text): s for s in sections}
    return Page(title=title, sections=list(unique.values()))
