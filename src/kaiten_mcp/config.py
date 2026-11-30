# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Process configuration, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # Where the MCP server sends its API calls. It must be the gateway (Envoy),
    # not the API container: the gateway is what exchanges a ksh_ token for the
    # internal JWT the API trusts, and a client's ksh_ token reaches this
    # server untouched.
    api_base_url: str
    # Used only by stdio. HTTP requires the caller's own Authorization header,
    # even when this process credential is configured.
    api_token: str
    # Register only the tools that read. The credential still bounds what an
    # agent can do; this bounds what it can even attempt.
    read_only: bool
    host: str
    port: int
    timeout: float
    # Startup-fixed local opt-in. Only the literal true enables AI attempts.
    enable_ai: bool = False

    def hosted_gateway(self) -> str:
        if self.api_token:
            raise ValueError("Hosted HTTP requires KAITEN_API_TOKEN to be unset.")
        try:
            url = urlsplit(self.api_base_url)
            port = url.port
            if (
                url.scheme == "https"
                and url.hostname
                and url.username is None
                and (port is None or port > 0)
                and url.path == "/api"
                and not any(c in self.api_base_url for c in "?#\\")
                and not any(c.isspace() or ord(c) < 32 for c in self.api_base_url)
            ):
                return self.api_base_url
        except ValueError:
            pass
        raise ValueError("Hosted HTTP requires KAITEN_API_BASE_URL=https://<gateway>/api.")


def load() -> Settings:
    base = (
        os.getenv("KAITEN_API_BASE_URL")
        or os.getenv("KAITEN_API_URL")
        or "http://localhost:6060/api"
    )
    return Settings(
        api_base_url=base.rstrip("/"),
        api_token=os.getenv("KAITEN_API_TOKEN", "").strip(),
        read_only=_flag("KAITEN_MCP_READ_ONLY"),
        enable_ai=os.getenv("KAITEN_MCP_ENABLE_AI", "").strip().lower() == "true",
        host=os.getenv("MCP_HOST", "0.0.0.0"),
        port=int(os.getenv("MCP_PORT", "8000")),
        timeout=float(os.getenv("KAITEN_API_TIMEOUT", "30")),
    )


settings = load()
