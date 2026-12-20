# Connecting a client

Two ways to reach the server, and every client below supports at least one:

| | stdio | Streamable HTTP |
| --- | --- | --- |
| Who runs the server | your client spawns it, on your machine | a deployment, behind Kaiten's gateway |
| Where the token goes | `KAITEN_API_TOKEN` in the server's environment | an `Authorization: Bearer ksh_...` header on every request |
| Address | — | `/mcp` on the server itself: `http://localhost:8000/mcp` with this repo's `compose.yml` |

Kaiten's gateway (port 6060) has no `/mcp` route: run the server next to it and call the server directly.

Kaiten Cloud runs the server at `https://app.kaiten.sh/mcp`, in hosted mode, which keeps credentials out
of the conversation: the README says which tools it leaves out, and the
[documentation](https://docs.kaiten.sh/docs/mcp-server) how to connect a client to it.

## Getting a token

A token belongs to a service account in your organization. In the console: **Integrations → Service
Accounts**, create one (e.g. "MCP"), then **Generate Token** and copy it — it starts with `ksh_` and is
shown once. Grant what the agent should be able to do: `read:*` for an agent that only looks, `read:*` and
`write:*` for one that operates. An agent that already has access can issue one with `kaiten_issue_token`, on
a server you run yourself: the hosted server leaves that tool out.

## Claude Code

```bash
# remote (Streamable HTTP)
claude mcp add --transport http kaiten http://localhost:8000/mcp \
  --header "Authorization: Bearer ksh_..."

# local (stdio)
claude mcp add kaiten \
  -e KAITEN_API_BASE_URL=http://localhost:6060/api -e KAITEN_API_TOKEN=ksh_... \
  -- uvx kaitencloud-mcp stdio
```

## Claude Desktop

`claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, Windows: `%APPDATA%\Claude\`)
starts local servers:

```json
{
  "mcpServers": {
    "kaiten": {
      "command": "uvx",
      "args": ["kaitencloud-mcp", "stdio"],
      "env": {
        "KAITEN_API_BASE_URL": "http://localhost:6060/api",
        "KAITEN_API_TOKEN": "ksh_..."
      }
    }
  }
}
```

With Docker instead of uv: `"command": "docker"`, `"args": ["run", "-i", "--rm", "-e", "KAITEN_API_BASE_URL",
"-e", "KAITEN_API_TOKEN", "ghcr.io/kaitencloud/kaiten-mcp:0.8", "stdio"]`, with the same `env`. A remote server is added from
**Settings → Connectors** instead.

## Cursor

`.cursor/mcp.json` in a project, or `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "kaiten": {
      "url": "http://localhost:8000/mcp",
      "headers": { "Authorization": "Bearer ${env:KAITEN_API_TOKEN}" }
    }
  }
}
```

## VS Code (Copilot)

`.vscode/mcp.json`:

```json
{
  "inputs": [{ "id": "kaiten-token", "type": "promptString", "description": "Kaiten ksh_ token", "password": true }],
  "servers": {
    "kaiten": {
      "type": "http",
      "url": "http://localhost:8000/mcp",
      "headers": { "Authorization": "Bearer ${input:kaiten-token}" }
    }
  }
}
```

## Running the server for a local Kaiten

`docker compose up -d` here runs the server on its own, on `localhost:8000/mcp`, pointed at
`KAITEN_API_BASE_URL` (by default a gateway on the host's port 6060):

```bash
docker compose up -d
curl http://localhost:8000/health
```

## Troubleshooting

- **A tool answers `Kaiten API 401 ValidateToken.Invalid`** — Kaiten refused the credential: it must be
  `Bearer ksh_...`, active, and not expired. The server forwards it without checking it, so `/mcp` itself
  answers, and lists the tools, whatever the token.
- **A tool answers `No Kaiten credential`** — for HTTP, send a nonempty
  `Authorization: Bearer ksh_...` header on every request. Missing, empty or malformed headers are
  rejected before any API call, even if the server has `KAITEN_API_TOKEN` configured. For stdio, set
  `KAITEN_API_TOKEN` in the server's environment.
- **A tool answers `Kaiten API 403 Auth.MissingScope`** — the token lacks the scope that operation needs,
  which the message names; issue one with more.
- **A tool answers `Kaiten API 422 ...`, then lines `- body.<field>: ...`** — Kaiten refused the values
  sent, and each line names a field at fault and why. A refusal is an answer: the server logs it on one
  line, where an unexpected error is logged with its traceback.
- **`limit_scope`, `sources`, `resource` or `kind="entitlement_resource"` answer `Kaiten API 404` or a
  `422` naming the field** — per-resource and combined entitlements need Kaiten 26.12.0 or later. On an
  older Kaiten, `kaiten_get_catalog` shows no `to_decide` or `entitlement_notes`: it has no License matrix
  notes.
- **Every call fails to connect** — `KAITEN_API_BASE_URL` must be the gateway as seen *from the server*
  (inside Docker, not `localhost`). `GET /health` says whether it answers.
- **Tools changed but the client shows the old ones** — restart the client; most cache the tool list.

## Security

- HTTP API calls act only as the caller's Bearer token; `KAITEN_API_TOKEN` is exclusively for stdio.
  There is no single-user HTTP fallback. Headerless HTTP clients must send their token or use stdio.
  Invalid tokens and missing scopes are rejected by Kaiten, never retried as the process token.
- MCP initialization/tool discovery and `/health` are public. Host/Origin checks are not caller
  authentication; use TLS when sending tokens to a remote server.
- AI-credit tools are absent by default. Only process startup `KAITEN_MCP_ENABLE_AI=true` opts in locally;
  it cannot bypass the API's authorization or `403 AIUsage.Disabled` deployment policy. Read-only mode
  still excludes all writes. The AI writes that move a customer's credits (usage reports, refunds) and rule
  archival only preview until called with `confirm=true`. See README's experimental AI section before enabling.
- Give an agent the least it needs. A read-only server (`KAITEN_MCP_READ_ONLY=true`) cannot even attempt a
  write, whatever its token allows.
- Never commit a client configuration that contains a token; prefer environment variables or a prompt.
