# Clerk OAuth gateway pilot

Run `kaiten-mcp-gateway` as a separate process using the same image, overriding the default entrypoint. It listens on port 8000 and must sit behind HTTPS. Route only the exact MCP endpoint and its RFC 9728 discovery path; keep `/health` private. Run the existing hosted worker separately, read-only with AI off for the initial pilot.

| Environment variable | Purpose |
| --- | --- |
| `MCP_GATEWAY_RESOURCE` | Canonical HTTPS installation URL ending in `/mcp`. The separate API audience is the same origin's `/api`. |
| `MCP_GATEWAY_WORKER` | Private `http://service:8000/mcp` URL of the hosted worker, not the public route. |
| `MCP_CLERK_ISSUER` | Clerk issuer HTTPS origin. Its FAPI serves discovery, keys and the token endpoint. |
| `MCP_CLERK_CLIENT_IDS` | Comma-separated pre-registered OAuth client IDs; keep public DCR off. |
| `MCP_CLERK_ORGANIZATION` | One allowed Clerk organization. The client requests `user:org:read` and selects only this org. |
| `MCP_CLERK_EXCHANGE_CLIENT_ID` / `MCP_CLERK_EXCHANGE_CLIENT_SECRET` | Confidential RFC 8693 exchange client, supplied by a server-side secret store. |

Before enabling the route, independently test that the API ingress rejects MCP-audience tokens and accepts only the distinct exchanged API token, with the correct issuer, exchange actor and organization. This process never forwards an MCP-only token, session JWT or PAT, and never falls back to a process credential. Opaque tokens require a different verification mechanism and are refused in this pilot. Unchanged worker deployments continue to support their existing bearer modes.

The broker verifies signature, exact audience, type, expiry, client and organization per request. The replacement is verified again for API audience, actor, unchanged subject/org and a maximum five-minute lifetime. Identity is not derived from an unverified payload or incoming identity headers. Core resolves current permissions and audit identity on the actual API calls. Keep the existing worker internal and do not attach debug logging to token exchange.

Use the pre-registered client to complete browser authorization-code plus S256 PKCE consent, then call `kaiten_get_metadata_fields` with the pilot Viewer. Check that the metadata and 401 challenge agree, repeat the read on one client and with concurrent clients, and test wrong-audience tokens at both ingress boundaries. Unit tests simulate the Clerk token endpoint with signed fixtures; they do not establish the tenant's live exchange capabilities.
