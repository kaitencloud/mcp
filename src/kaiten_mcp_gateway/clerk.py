# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Clerk MCP resource identity and request-local OAuth token exchange."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx
import jwt

TIMEOUT = 5.0
MAX_RESPONSE = 64 * 1024
MAX_JWT = 16 * 1024
JWT_TYPES = {"at+jwt", "application/at+jwt"}
EXCHANGE_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
ACCESS_TOKEN = "urn:ietf:params:oauth:token-type:access_token"
ORG_SCOPE = "user:org:read"


class OAuthDenied(Exception):
    """The caller did not present an acceptable OAuth access token."""


class OAuthUnavailable(Exception):
    """The provider could not safely complete verification or exchange."""


@dataclass(frozen=True)
class ClerkOAuth:
    resource: str
    issuer: str
    api_audience: str
    client_ids: frozenset[str]
    organization: str
    exchange_client_id: str
    exchange_secret: str = field(repr=False)

    @classmethod
    def from_env(cls, base_url: str) -> ClerkOAuth | None:
        names = (
            "MCP_CLERK_ISSUER",
            "MCP_CLERK_CLIENT_IDS",
            "MCP_CLERK_ORGANIZATION",
            "MCP_CLERK_EXCHANGE_CLIENT_ID",
            "MCP_CLERK_EXCHANGE_CLIENT_SECRET",
        )
        values = [os.getenv(name) for name in names]
        if all(value is None for value in values):
            return None
        issuer, clients, org, exchange_id, secret = (value or "" for value in values)
        # Clerk's FAPI issuer is an HTTPS origin, not an arbitrary discovery or token URL.
        origin = re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+", issuer)
        client_ids = frozenset(value.strip() for value in clients.split(","))
        if (
            not origin
            or not secret.strip()
            or not all(re.fullmatch(r"[A-Za-z0-9_.~-]+", value) for value in client_ids)
            or not re.fullmatch(r"org_[A-Za-z0-9]+", org)
            or not re.fullmatch(r"[A-Za-z0-9_~-]+", exchange_id)
            or exchange_id in client_ids
        ):
            raise ValueError(
                "Hosted Clerk OAuth requires a valid issuer, client allowlist, organization and exchange credentials."
            )
        return cls(
            base_url.removesuffix("/api") + "/mcp",
            issuer,
            base_url,
            client_ids,
            org,
            exchange_id,
            secret,
        )

    @property
    def metadata_path(self) -> str:
        return "/.well-known/oauth-protected-resource" + urlsplit(self.resource).path

    @property
    def challenge(self) -> str:
        return f'Bearer resource_metadata="{self.resource.removesuffix("/mcp")}{self.metadata_path}", scope="{ORG_SCOPE}"'

    def metadata(self) -> dict:
        return {
            "resource": self.resource,
            "authorization_servers": [self.issuer],
            "scopes_supported": [ORG_SCOPE],
            "bearer_methods_supported": ["header"],
        }

    async def delegate(self, http: httpx.AsyncClient, token: str) -> tuple[str, str, str]:
        """Return only a distinct API access JWT plus the verified user and organization."""
        header = access_header(token)
        keys = await provider_json(http, "GET", self.issuer + "/.well-known/jwks.json")
        keys = keys.get("keys")
        if not isinstance(keys, list):
            raise OAuthUnavailable
        source = self._verify(token, header, keys, self.resource)
        if (
            not isinstance(source.get("client_id"), str)
            or source["client_id"] not in self.client_ids
            or "act" in source
            or ORG_SCOPE not in scopes(source)
        ):
            raise OAuthDenied
        # The confidential client is only authenticated to Clerk. It is never a Kaiten bearer.
        result = await provider_json(
            http,
            "POST",
            self.issuer + "/oauth/token",
            auth=(self.exchange_client_id, self.exchange_secret),
            data={
                "grant_type": EXCHANGE_GRANT,
                "subject_token": token,
                "subject_token_type": ACCESS_TOKEN,
                "resource": self.api_audience,
                "organization_id": self.organization,
            },
        )
        delegated = result.get("access_token")
        try:
            if not isinstance(delegated, str) or result.get("token_type", "").lower() != "bearer":
                raise OAuthDenied
            target = self._verify(delegated, access_header(delegated), keys, self.api_audience)
            act = target.get("act")
            if (
                delegated == token
                or not isinstance(act, dict)
                or act.get("sub") != self.exchange_client_id
                or act.get("iss", self.issuer) != self.issuer
                or target["sub"] != source["sub"]
                or target["exp"] > min(source["exp"], time.time() + 300)
            ):
                raise OAuthDenied
        except (AttributeError, OAuthDenied) as exc:
            # A malformed provider response is not a reason to send the original token.
            raise OAuthUnavailable from exc
        return delegated, source["sub"], self.organization

    def _verify(self, token: str, header: dict, keys: list, audience: str) -> dict:
        candidates = [
            key
            for key in keys
            if isinstance(key, dict)
            and key.get("kid") == header["kid"]
            and key.get("kty") == "RSA"
            and key.get("alg", "RS256") == "RS256"
        ]
        if len(candidates) != 1:
            raise OAuthDenied
        try:
            key = jwt.PyJWK.from_dict(candidates[0], algorithm="RS256").key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=audience,
                options={"require": ["iss", "sub", "exp", "aud"]},
            )
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError) as exc:
            raise OAuthDenied from exc
        if (
            claims["aud"] not in (audience, [audience])
            or not claims["sub"]
            or type(claims["exp"]) is not int
            or claims.get("org_id") != self.organization
            or claims.get("kaiten_external_org_id", self.organization) != self.organization
            or "granted_orgs" in claims
            or "kaiten_token_id" in claims
        ):
            raise OAuthDenied
        return claims


def access_header(token: str) -> dict:
    # Only an untrusted key selector. No payload is used before jwt.decode verifies the signature.
    if len(token) > MAX_JWT:
        raise OAuthDenied
    try:
        header = jwt.get_unverified_header(token)
    except (jwt.PyJWTError, RecursionError) as exc:
        raise OAuthDenied from exc
    typ = header.get("typ")
    if (
        header.get("alg") != "RS256"
        or not isinstance(typ, str)
        or typ.lower() not in JWT_TYPES
        or not isinstance(header.get("kid"), str)
    ):
        raise OAuthDenied
    return header


def scopes(claims: dict) -> list[str]:
    scope = claims.get("scp", claims.get("scope"))
    if isinstance(scope, str):
        return scope.split()
    return scope if isinstance(scope, list) else []


async def provider_json(http: httpx.AsyncClient, method: str, url: str, **kwargs) -> dict:
    try:
        async with (
            asyncio.timeout(TIMEOUT),
            http.stream(
                method,
                url,
                timeout=TIMEOUT,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Cache-Control": "no-store",
                },
                **kwargs,
            ) as response,
        ):
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity").lower() != "identity"
            ):
                raise OAuthUnavailable
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=MAX_RESPONSE):
                if len(body) + len(chunk) > MAX_RESPONSE:
                    raise OAuthUnavailable
                body.extend(chunk)
            result = json.loads(body)
            if not isinstance(result, dict):
                raise OAuthUnavailable
            return result
    except (TimeoutError, httpx.HTTPError, ValueError, RecursionError) as exc:
        raise OAuthUnavailable from exc
