"""Who is calling. The identity comes from a signed token, never from the request body.

Tokens are signed here with a shared secret so that the project runs on its own. With a real
identity provider, only `Tokens.read` changes: it would check the provider's public key.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ValidationError

ALGORITHM = "HS256"
ISSUER = "getnet-support-agents"
AUDIENCE = "getnet-support-api"
MIN_SECRET_CHARS = 32

Role = Literal["customer", "operator"]
bearer = HTTPBearer(auto_error=False, description="python -m app.cli token cliente1988")


class Identity(BaseModel):
    sub: str
    role: Role


class Tokens:
    def __init__(self, secret: str | None):
        """Fails at startup: an API that cannot check who is calling must not run."""
        if len(secret or "") < MIN_SECRET_CHARS:
            raise RuntimeError(
                f"Set AUTH_SECRET in .env, with at least {MIN_SECRET_CHARS} characters "
                "(openssl rand -hex 32)."
            )
        self._secret = secret

    def issue(self, subject: str, role: Role, ttl: timedelta) -> str:
        now = datetime.now(UTC)
        claims = {"sub": subject, "role": role, "iss": ISSUER, "aud": AUDIENCE}
        return jwt.encode(claims | {"iat": now, "exp": now + ttl}, self._secret, ALGORITHM)

    def read(self, token: str) -> Identity:
        """Raises jwt.InvalidTokenError or ValidationError unless every claim is present."""
        claims = jwt.decode(
            token,
            self._secret,
            algorithms=[ALGORITHM],  # never the algorithm the token asks for
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["sub", "exp", "iss", "aud"]},
        )
        return Identity.model_validate(claims)


async def _caller(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> Identity:
    try:
        if credentials:
            return request.app.state.tokens.read(credentials.credentials)
    except (jwt.InvalidTokenError, ValidationError):
        pass  # one answer for every bad token: the reason only helps whoever is forging one
    raise HTTPException(
        401, "missing, invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
    )


def _only(role: Role):
    async def check(caller: Annotated[Identity, Depends(_caller)]) -> Identity:
        if caller.role != role:
            raise HTTPException(403, f"this endpoint is for the {role} role")
        return caller

    return check


customer = _only("customer")
operator = _only("operator")
