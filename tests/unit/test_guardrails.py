import pytest

from app.guardrails.messages import CHANNELS
from app.guardrails.output import invented_facts, unsupported_figures, without_figures
from app.guardrails.pii import mask, mask_input


@pytest.mark.parametrize("text", ["4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111"])
def test_card_is_masked(text):
    result = mask(f"meu cartão {text} foi recusado")
    assert result.text == "meu cartão [card number removed] foi recusado"
    assert result.found == ["card number"]


@pytest.mark.parametrize(
    "text",
    [
        "4111 1111 1111 1111 123",
        "4111111111111111 123",
        "4111 1111 1111 1111 12/28",
        "4111 1111 1111 1111 12/28 123",
        "4111 1111 1111 1111 12 28 123",
        "2 4111 1111 1111 1111",
        "4111.1111.1111.1111",
        "4111  1111  1111  1111",
        "4111 - 1111 - 1111 - 1111",
        "3782 822463 10005",  # Amex
        "4111 1111 1111 1111 5555 5555 5555 4444",
    ],
)
def test_card_is_masked_whatever_surrounds_it(text):
    result = mask(f"cartão {text} recusado")
    assert result.found[0] == "card number"
    assert not any(part in result.text for part in ("1111", "5555", "8224", "123"))


def test_code_after_a_card_is_masked_but_an_amount_is_not():
    card = "4111 1111 1111 1111"
    assert mask(f"{card}, 12/28, 123").text == "[card number removed], 12/28, [removed]"
    assert mask(f"{card} 150,00 reais").text == "[card number removed] 150,00 reais"


@pytest.mark.parametrize(
    "text",
    [
        "senha do app 123456",
        "minha senha é: 123456",
        "password is 123456",
        "cvv do cartão 123456",
        "código de segurança do cartão: 123456",
        "mi contraseña es 123456",
    ],
)
def test_numeric_secret_is_masked_in_natural_sentences(text):
    assert "123456" not in mask(text).text


@pytest.mark.parametrize(
    "text",
    [
        "minha senha é Abc12345",
        "a senha do app: gato#2024",
        "senha do cartão é a1b2c3",
        "my password is hunter2",
        "mi contraseña es sol2024",
        "meu e-mail é joao.silva+loja@exemplo.com.br",
        "me liga no (11) 98765-4321",
        "telefone 11987654321",
        "+55 11 98765-4321",
        "fixo 11 3333-4444",
    ],
)
def test_contacts_and_passwords_with_letters_are_masked_in_what_the_customer_types(text):
    result = mask_input(text)
    assert "removed]" in result.text and len(result.found) == 1
    assert not any(
        p in result.text for p in ("2345", "2024", "b2", "hunter", "silva", "4321", "444")
    )


@pytest.mark.parametrize(
    "text",
    [
        "minha senha é fraca?",
        "esqueci a senha do app",
        "password is required for S-2074?",
        "erro ADQ 1-19 na T-88101",
        "protocolo GN-12345678",
        "vendi R$ 11.987,65 em 12x",
        "liguei no 4002-4000 e no 0800 648 8000",
        "CNPJ 11.222.333/0001-81",
        "dia 29/12/2026 às 10:30",
    ],
)
def test_ordinary_messages_are_left_as_they_are(text):
    assert mask_input(text).text == text


def test_a_reply_may_quote_contacts():
    text = "Escreva para ajuda@getnet.com.br ou ligue (11) 4002-4000."
    assert mask(text).text == text


def test_cpf_and_secrets_are_masked():
    result = mask("CPF 529.982.247-25, senha: 123456, cvv 123")
    assert not any(value in result.text for value in ("529", "123456", " 123"))
    assert set(result.found) == {"CPF", "secret"}


@pytest.mark.parametrize(
    "text",
    [
        CHANNELS,
        "WhatsApp 11 97694-6815",
        "protocolo GN-12345678",
        "venda de R$ 1.234,56 em 2026-12-28 às 09:12",
        "Clique em Função, insira 59, depois 25 e 46",
        "pedido 4111 1111 1111 1112",  # wrong Luhn check digit
        "boleto 12345678901",  # wrong CPF check digits
        "trace 4111111111111111a5e0c3d2b1f09876",
        "Esqueci a senha, meu telefone é 97694-6815",
    ],
)
def test_ordinary_numbers_are_untouched(text):
    assert mask(text).text == text


def test_rewrite_may_reformat_but_not_invent():
    source = "Você recebe R$ 1.234,50 em 30/12/2026. Veja https://getnet.net/a"
    assert invented_facts(source, "On 30/12/2026 you get R$ 1,234.50.") == []
    assert invented_facts(source, "Você recebe R$ 1.234,00") == ["1234"]
    assert invented_facts(source, "Veja https://evil.example/x") == ["https://evil.example/x"]


@pytest.mark.parametrize(
    ("source", "rewrite"),
    [
        ("taxa de 3,15%", "taxa de 31,5%"),
        ("taxa de 3,15%", "taxa de 315%"),
        ("R$ 1.234,50", "R$ 12.345,00"),
        ("R$ 1.234", "R$ 1,23"),
        ("às 09:12", "às 09:21"),
    ],
)
def test_moving_the_decimal_separator_is_an_invention(source, rewrite):
    assert invented_facts(source, rewrite)


@pytest.mark.parametrize(
    ("source", "rewrite"),
    [
        ("taxa de 3,15%", "a 3.15% fee"),
        ("R$ 1.234.567,80", "R$ 1,234,567.8"),
        ("R$ 100,00", "R$ 100"),
        ("R$ 12.000", "R$ 12,000"),
        ("em 30.12.2026 às 09:12", "às 09:12 de 30.12.2026"),
        ("Veja https://www.getnet.net/a", "Veja www.getnet.net/a."),
    ],
)
def test_same_value_in_another_format_is_accepted(source, rewrite):
    assert invented_facts(source, rewrite) == []


def test_link_without_scheme_is_checked():
    assert invented_facts("Veja o app", "Acesse www.golpe.example/x") == ["www.golpe.example/x"]


def test_only_sentences_with_the_figures_are_cut():
    answer = "Máxima de 31,5 graus. Mínima de 19 graus.\nFonte: INMET."
    assert without_figures(answer, ["19"]) == "Máxima de 31,5 graus.\nFonte: INMET."
    assert without_figures("Mínima de 19 graus.", ["19"]) == ""


def test_list_numbering_is_not_a_fact():
    assert invented_facts("Tecle 59 e confirme", "1. Tecle 59\n2. Confirme\n3. Pronto") == []


@pytest.mark.parametrize(
    ("page", "answer"),
    [
        ("Atualizado às 08h35", "Updated at 08:35"),
        ("Atualizado às 08h35min", "Updated at 8:35 a.m."),
        ("Atualizado às 14h05", "Updated at 2:05 pm"),
        ("Vendas após as 21h", "Sales after 9pm"),
        ("Vendas após as 21h", "Sales after 21:00"),
        ("Às 12h30 e às 00h15", "At 12:30 pm and 12:15 am"),
        ("Bateria de até 12h", "Up to 12 hours of battery"),
    ],
)
def test_same_time_in_another_format_is_accepted(page, answer):
    assert invented_facts(page, answer) == []


@pytest.mark.parametrize(
    ("page", "answer"),
    [
        ("Atualizado às 08h35", "Updated at 08:53"),
        ("Atualizado às 08h35", "Updated at 8:35 pm"),
        ("Vendas após as 21h", "Sales after 9am"),
        ("Às 09:12:33", "At 09:12:34"),
        ("Às 21:00:33", "At 21:33"),
    ],
)
def test_another_time_is_an_invention(page, answer):
    assert invented_facts(page, answer)


@pytest.mark.parametrize(
    ("answer", "figures", "expected"),
    [
        ("Low of 19°C, high of 23°C, updated at 07:04.", ["7:04"], "Low of 19°C, high of 23°C."),
        ("Rain: 92% (BRA1, updated at 07:04).", ["7:04"], "Rain: 92% (BRA1)."),
        ("Rain: 92% (updated at 07:04).", ["7:04"], "Rain: 92%."),
        ("Euro a R$ 6,00, **alta de 0,8%**.", ["0.8"], "Euro a R$ 6,00."),
        ("Euro a **R$ 6,00, alta de 0,8%**.", ["0.8"], "Euro a R$ 6,00."),
        # Nothing confirmed is left: only a date, or no figure at all.
        ("Tomorrow, December 31, 2026, expect 35°C.", ["35"], ""),
        ("Amanhã, 31 de dezembro, máxima de 35 graus.", ["35"], ""),
        ("Tomorrow, expect 35°C.", ["35"], ""),
        # Without its condition, the confirmed figure would mislead.
        ("The fee is 2%, only above R$ 500.", ["500"], ""),
        ("A taxa é 2% (acima de R$ 500).", ["500"], ""),
        ("Low of 19°C and high of 35°C.", ["35"], ""),
    ],
)
def test_cut_keeps_the_confirmed_figures_of_a_sentence(answer, figures, expected):
    assert without_figures(answer, figures) == expected


@pytest.mark.parametrize(
    ("answer", "source"),
    [
        ("- 08:47: R$ 259,90", "2026-12-30 08:47 R$ 259,90"),
        ("Sales above R$10,000", "Vendas acima de R$ 10 mil"),
        ("Acima de R$ 2,5 mil", "above 2,500"),
        ("over 60k", "Acima de R$ 60.000"),
        ("1 euro = R$ 6,00", "Euro: R$ 6,00"),
        ("US$ 1 vale R$ 5,68", "dólar a 5,68"),
    ],
)
def test_same_figure_written_another_way_is_supported(answer, source):
    assert unsupported_figures(answer, [source]) == []


@pytest.mark.parametrize(
    ("answer", "source"),
    [
        ("R$ 10", "R$ 10 mil"),
        ("R$ 10 mil", "R$ 10"),
        ("08:47:12", "08:47"),
        ("9:56", "190 min"),
        ("R$ 1", ""),
        ("US$ 1,50", ""),
    ],
)
def test_different_figure_is_not_supported(answer, source):
    assert unsupported_figures(answer, [source])
