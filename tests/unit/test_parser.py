from app.rag.parser import TABLE_OMITTED, parse_page

FEE_TABLE = """
<table><tr><th>Débito</th><th>Crédito</th><th><span>Crédito 2x</span>
  <span class="table-dynamic__selector-option-text">Crédito 2x</span>
  <span class="table-dynamic__selector-option-text">Crédito 3x</span></th></tr>
<tr><td>0,95%</td><td>3,15%</td><td>{values}</td></tr></table>
"""


def page(body: str):
    return parse_page(f"<html><title>T</title><body>{body}</body></html>")


def test_fee_table_keeps_tab_and_column_next_to_each_value():
    table = FEE_TABLE.format(values="<span>4,85%</span><span>6,05%</span>")
    result = page(
        '<ul role="tablist"><li role="tab" aria-controls="p1">Acima de R$ 10 mil</li></ul>'
        f'<div role="tabpanel" id="p1">{table}</div>'
    )
    assert result.sections[0].heading == "Acima de R$ 10 mil"
    assert result.sections[0].text == (
        "Débito: 0,95%; Crédito: 3,15%; Crédito 2x: 4,85%; Crédito 3x: 6,05%"
    )


def test_table_that_does_not_line_up_is_omitted_instead_of_guessed():
    result = page(FEE_TABLE.format(values="<span>4,85%</span>"))
    assert result.sections[0].text == TABLE_OMITTED


def test_accordion_question_becomes_heading_and_noise_is_removed():
    result = page(
        "<header>Menu</header><script>var x</script><!-- adobe -->"
        '<div class="cmp-accordion__item"><h3 class="cmp-accordion__header"><button>Tem taxa?'
        "</button></h3><div><p>Sim, por transação.</p></div></div><form>Nome</form>"
    )
    assert [(s.heading, s.text) for s in result.sections] == [("Tem taxa?", "Sim, por transação.")]


def test_procedure_keeps_steps_that_repeat():
    result = page(
        "<h1>Erro</h1><ul><li>Tecle 59</li><li>Tela verde</li><li>Tecle 25</li>"
        "<li>Tela verde</li></ul>"
    )
    assert result.sections[0].text.split("\n") == [
        "- Tecle 59",
        "- Tela verde",
        "- Tecle 25",
        "- Tela verde",
    ]


def test_inline_tags_do_not_split_sentences():
    result = page("<p>O <b>Pix</b> cai na hora.</p>")
    assert result.sections[0].text == "O Pix cai na hora."
