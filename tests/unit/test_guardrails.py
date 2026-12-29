import pytest

from app.guardrails.messages import CHANNELS
from app.guardrails.output import invented_facts
from app.guardrails.pii import mask


@pytest.mark.parametrize("text", ["4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111"])
def test_card_is_masked(text):
    result = mask(f"meu cartão {text} foi recusado")
    assert result.text == "meu cartão [card number removed] foi recusado"
    assert result.found == ["card number"]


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
    ],
)
def test_ordinary_numbers_are_untouched(text):
    assert mask(text).text == text


def test_rewrite_may_reformat_but_not_invent():
    source = "Você recebe R$ 1.234,50 em 30/12/2026. Veja https://getnet.net/a"
    assert invented_facts(source, "On 30/12/2026 you get R$ 1,234.50.") == []
    assert invented_facts(source, "Você recebe R$ 1.234,00") == ["123400"]
    assert invented_facts(source, "Veja https://evil.example/x") == ["https://evil.example/x"]


def test_list_numbering_is_not_a_fact():
    assert invented_facts("Tecle 59 e confirme", "1. Tecle 59\n2. Confirme\n3. Pronto") == []
