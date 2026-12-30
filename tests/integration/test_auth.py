"""The customer is whoever the token says, whatever the body or the message claims."""

import asyncio
import base64
import json
from datetime import timedelta

import jwt
import pytest

from app.api.auth import AUDIENCE, ISSUER, Tokens
from tests.conftest import SECRET, bearer
from tests.fakes import FakeClaude, plan

CLAIMS = {"sub": "cliente1988", "role": "customer", "iss": ISSUER, "aud": AUDIENCE, "exp": 2**32}


def signed(**changes) -> dict:
    claims = {k: v for k, v in (CLAIMS | changes).items() if v is not None}
    return {"Authorization": f"Bearer {jwt.encode(claims, SECRET, 'HS256')}"}


def unsigned() -> dict:
    parts = ({"alg": "none", "typ": "JWT"}, CLAIMS)
    encoded = [base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip("=") for p in parts]
    return {"Authorization": f"Bearer {'.'.join(encoded)}."}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer nonsense"},
        {"Authorization": "Basic Y2xpZW50ZTE5ODg6eA=="},
        bearer("cliente1988", ttl=timedelta(seconds=-1)),
        bearer("cliente1988", secret="another-secret-with-32-characters-or-more"),
        unsigned(),
        signed(exp=None),
        signed(role=None),
        signed(role="admin"),
        signed(aud="another-api"),
        signed(iss="another-issuer"),
    ],
    ids=[
        "no token",
        "not a token",
        "other scheme",
        "expired",
        "other secret",
        "unsigned",
        "never expires",
        "no role",
        "unknown role",
        "other audience",
        "other issuer",
    ],
)
async def test_only_a_valid_token_is_accepted(chat, headers):
    claude = FakeClaude()
    response = await chat(claude, headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert claude.calls == []


async def test_customer_cannot_ask_as_another_customer(chat):
    claude = FakeClaude()
    response = await chat(claude, user_id="cliente2001", headers=bearer("cliente1988"))
    assert response.status_code == 403
    assert claude.calls == []


async def test_operator_token_is_not_a_customer(chat):
    response = await chat(FakeClaude(), headers=bearer("cliente1988", role="operator"))
    assert response.status_code == 403


async def test_requests_above_the_limit_wait_without_affecting_other_customers(chat, sql):
    def blocked():
        return FakeClaude(router=[plan(safety="out_of_scope")])

    ((left,),) = sql("SELECT 60 - extract(second FROM now())")
    if left < 5:  # the count starts again every minute, and the test must not cross into the next
        await asyncio.sleep(float(left) + 0.1)
    codes = [(await chat(blocked(), rate_limit_per_minute=2)).status_code for _ in range(2)]
    over = FakeClaude()
    response = await chat(over, rate_limit_per_minute=2)
    other = await chat(blocked(), user_id="cliente2001", rate_limit_per_minute=2)

    assert codes == [200, 200]
    assert response.status_code == 429
    assert 1 <= int(response.headers["Retry-After"]) <= 60
    assert over.calls == []
    assert other.status_code == 200


async def test_the_count_starts_again_in_the_next_minute(chat, sql):
    sql("INSERT INTO rate_limits VALUES ('cliente1988', now() - interval '1 minute', 99)")
    claude = FakeClaude(router=[plan(safety="out_of_scope")])
    assert (await chat(claude, rate_limit_per_minute=1)).status_code == 200


@pytest.mark.parametrize("secret", [None, "", "short"])
def test_api_does_not_start_without_a_strong_secret(secret):
    with pytest.raises(RuntimeError, match="AUTH_SECRET"):
        Tokens(secret)
