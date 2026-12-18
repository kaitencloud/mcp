# Kaiten MCP Server

<!-- mcp-name: io.github.kaitencloud/kaiten -->

An [MCP](https://modelcontextprotocol.io) server that lets an AI agent (Claude, Cursor, Copilot, any MCP
client) run Kaiten: onboard customers, provision instances, shape Licenses and entitlements, meter usage,
target feature flags and ship releases — in Kaiten's own vocabulary, not in HTTP verbs.

```text
"Which customers are close to a limit?"            → kaiten_get_usage(min_percent=80)
"Move Ninja Osaka to Premium and renew it for a    → kaiten_update_instance(instance="ninja-osaka-prod",
 year"                                                 plan="premium", extend_license_days=365)
"Give Starter 20 more menu items, without          → kaiten_save_license(new_version_of="starter",
 touching existing customers"                          grants={"menu-items": 25})
"Why doesn't Sakura see the analytics dashboard?"  → kaiten_evaluate_flags(instance="sakura-tokyo-prod")
```

The [documentation](https://docs.kaiten.sh/docs/mcp-server) explains how to connect a client.

## Example prompts

- "Which customers are within 20% of a limit, and on which entitlement?"
- "Which licenses end in the next 30 days?"
- "Add a version of the Starter plan with 25 menu items, without moving existing customers."
- "What will Ninja Osaka's next invoice contain?"

## Install as a plugin

[`plugins/kaiten`](./plugins/kaiten) packages the hosted server with seven skills (reviewing the customers
that need attention, changing a License, explaining feature access, reviewing billing, onboarding a
customer, shipping a release, running a beta) for Claude, Codex and Antigravity. This repository is its marketplace:

```bash
claude plugin marketplace add kaitencloud/mcp && claude plugin install kaiten@kaiten   # Claude Code
codex plugin marketplace add kaitencloud/mcp                                           # Codex, then /plugins
gemini extensions install https://github.com/kaitencloud/mcp                           # Gemini CLI: the server only
```

Its [README](./plugins/kaiten/README.md) gives every client's steps, and says which sign-ins work today.

## What the hosted server leaves out

A server started with `http --hosted`, as Kaiten Cloud runs it at `https://app.kaiten.sh/mcp`, keeps
tokens, connector credentials and signing secrets out of the conversation. It offers every tool except
`kaiten_issue_token`, whose answer holds a new token, and `kaiten_configure_connector`, whose settings
carry a connector's credentials; `kaiten_save_webhook` creates an endpoint without returning its signing
secret, which is read in the Kaiten console, under Integrations, Webhooks. A webhook's URL still passes
through the conversation when an agent creates one, and some, such as Slack's, let whoever holds them post
a message. A server you run yourself, over stdio or `http` without `--hosted`, keeps every tool.

## Privacy and support

The server has no storage of its own: every call reads or writes the caller's organization in Kaiten,
with the caller's own credential. Kaiten's privacy policy is at
[kaiten.sh/legal/privacy](https://kaiten.sh/legal/privacy). For questions and bugs, open a
[GitHub issue](https://github.com/kaitencloud/mcp/issues) or ask in the
[Kaiten community on Slack](https://kaiten.sh/slack); report a vulnerability as [SECURITY.md](./SECURITY.md)
says.

## Design

The previous server turned every OpenAPI operation into a tool: 105 tools, one per endpoint, each asking
the agent for UUIDs and full replacement bodies. This one exposes **46 tools by default**, plus eleven
experimental AI-credit intents when explicitly enabled, built on the
rules in Kaiten's product vision for agent-readiness:

- **Tools express an intent, not a CRUD mirror.** `kaiten_provision_instance` resolves a License family to its
  current version, finds the zone, creates the customer if asked and sets the license term; the agent never
  handles an id. `kaiten_get_customer` answers "how is this customer doing" in one call.
- **Reads return slices, never the whole catalog.** Resources are projected onto the fields that carry
  meaning, named by slug, with usage already set against its limit (`used`, `limit`, `percent`, `state`):
  the effective limit Kaiten enforces, the License's grant with the instance's add-ons, voucher boosts and
  entitlement exception applied.
- **Writes merge, and report truthfully.** Only what an agent passes changes. Every write answers with a
  `status` — `created`, `updated`, `unchanged`, `recorded`, `rejected`, `preview` or `deleted` — and the
  exact `changes`, computed from what Kaiten holds afterwards. A call that changes nothing says `unchanged`
  and writes nothing; a refused usage report or a broken targeting rule says `rejected` and writes nothing.
- **Identifiers are constrained and stable.** Every tool takes slugs, validated before any call.
- **Trace before change.** Writes that reach other resources say so (`affected_instances` when a license
  version is edited in place, the zone's instances when a release is deployed), and `kaiten_delete` previews
  its blast radius until called with `confirm=true`.
- **An agent's blast radius is its principal's.** Each request carries the caller's own Kaiten token; the
  server has no credential of its own. `KAITEN_MCP_READ_ONLY=true` registers the 20 read tools only.

There is no API contract in this repository. Every call goes through the official
[Python SDK](https://github.com/kaitencloud/sdk-python) (`kaitencloud`), generated from Kaiten's OpenAPI
document: its methods, its models, its enums (which become the tools' input schemas), its enforcement
arithmetic (`kaitencloud.usage`) and its flag builders (`kaitencloud.targeting`). A new API field reaches the
MCP by bumping the SDK. Kaiten Cloud's webhook routes are in no OpenAPI document: the server calls them in the
shapes Kaiten's console sends, and carries the catalogue of the event types they subscribe to, read from the SDK's models, generated from
Kaiten's contract.
AI control-plane endpoints not yet wrapped by the installed SDK use its authenticated transport,
like targeting authoring; their intent inputs follow the Kaiten OpenAPI contract without editing
generated code.

## Tools

| Area | Read | Write |
| --- | --- | --- |
| Orientation | `kaiten_overview` · `kaiten_search` | |
| Customers & instances | `kaiten_get_customer` · `kaiten_get_instance` · `kaiten_list_instances` | `kaiten_save_customer` · `kaiten_provision_instance` · `kaiten_update_instance` |
| Usage | `kaiten_get_usage` · `kaiten_get_usage_reports` | `kaiten_report_usage` |
| AI credits (opt-in only, preview) | `kaiten_get_ai_models` · `kaiten_get_ai_rules` · `kaiten_get_ai_rate_card` · `kaiten_get_ai_history` · `kaiten_list_ai_inferences` · `kaiten_explain_ai_charge` | `kaiten_save_ai_model` · `kaiten_save_ai_rule` · `kaiten_archive_ai_rule` · `kaiten_report_ai_usage` · `kaiten_refund_ai_inference` (the last three preview unless `confirm=true`) |
| Catalog & Licenses | `kaiten_get_catalog` | `kaiten_save_entitlement` · `kaiten_save_license` · `kaiten_set_license_state` |
| Billing | `kaiten_get_billing` · `kaiten_get_prices` · `kaiten_get_invoices` | `kaiten_save_prices` · `kaiten_save_plan_settings` · `kaiten_subscribe_instance` · `kaiten_cancel_subscription` · `kaiten_set_instance_addon` · `kaiten_save_voucher` · `kaiten_redeem_voucher` · `kaiten_mark_invoice_paid` |
| Feature flags | `kaiten_get_flags` · `kaiten_evaluate_flags` · `kaiten_test_rule` | `kaiten_save_flag` |
| Releases | `kaiten_get_deployments` | `kaiten_create_release` · `kaiten_deploy_release` · `kaiten_save_deployment_zone` |
| Access & audit | `kaiten_get_access` · `kaiten_get_audit_trail` | `kaiten_issue_token` · `kaiten_revoke_token` |
| Settings | `kaiten_get_metadata_fields` · `kaiten_get_connectors` | `kaiten_save_metadata_field` · `kaiten_configure_connector` |
| Webhooks | `kaiten_get_webhooks` | `kaiten_save_webhook` · `kaiten_delete_webhook` (previews unless `confirm=true`) |
| Deletion | | `kaiten_delete` (previews unless `confirm=true`) |

Each tool's description and input schema are the reference; `kaiten_overview` is the intended first call.
In the tools' arguments, `plan` is a License family, whose current version an instance moves to, and
`license` an exact License version.

### Per-resource and combined entitlements

Two kinds of NUMBER entitlement, chosen when the entitlement is created and never changed afterwards,
need **Kaiten 26.12.0 or later**. They add arguments to existing tools, not tools of their own:

| The operator asks | The call |
| --- | --- |
| "Make this quota count per project" | `kaiten_save_entitlement(entitlement="seats-per-project", name=..., type="NUMBER", limit_scope="RESOURCE")` |
| "Show me one figure for orders and reservations" | `kaiten_save_entitlement(entitlement="orders-and-reservations", name=..., sources={"orders": 1, "reservations": 0.5})`, then `kaiten_get_usage(entitlement="orders-and-reservations")` |
| "Which of this customer's projects are at their limit?" | `kaiten_get_usage(entitlement="seats-per-project", customer="tako", by_resource=true, states=["at_limit", "overage", "over"])` |
| "How is project 4812 doing?" | `kaiten_get_usage(entitlement="seats-per-project", instance="tako-prod", resource="project:4812")` |
| "Report 12 seats for project 4812" | `kaiten_report_usage(..., resource="project:4812", amount=12, behavior="set")` |
| "Project 4812 is gone, forget its counter" | `kaiten_delete(kind="entitlement_resource", instance="tako-prod", entitlement="seats-per-project", slug="project:4812")`, then again with `confirm=true` |
| "What is still to decide on this License version?" | `kaiten_get_catalog(plan="growth")`: a draft lists `to_decide`; `notes=true` adds each version's `entitlement_notes` |
| "Why can't I publish this License version?" | `kaiten_set_license_state(action="publish")` answers `rejected` with the entitlements still `to_decide` and their notes |

- **Per resource** (`limit_scope="RESOURCE"`): one counter per resource of an instance (a project, a site,
  a workspace), each measured against the same effective limit. A resource is the vendor's own key, 1 to
  128 characters of `[A-Za-z0-9._:-]`, opened by its first accepted report. `kaiten_report_usage` requires
  `resource` for such an entitlement and refuses it for any other, before sending anything. Usage rows read
  the highest resource and carry `resources {count, at_limit}`; `kaiten_get_usage_reports(resource=...)`
  narrows the history. A report past the ceiling of resources Kaiten allows per instance is `rejected`,
  and forgetting a gone resource with `kaiten_delete` frees a place. Such an entitlement cannot be priced as
  metered usage, nor be the source of a combined one.
- **Combined** (`sources`): the weighted sum of the usage of at least two NUMBER or AI credit entitlements
  that count per instance, aggregated by SUM or COUNT, on one reset window. Weights are sent as exact
  decimals. It is shown, never enforced: usage rows carry `enforced: false` and each source's own usage and
  limit, `kaiten_save_license` refuses to grant it, `kaiten_report_usage` to report on it, and it has no
  usage history of its own. Passing new `sources` replaces them as a whole, which changes what every
  instance reads at once.
- **The License matrix.** In the console, a person can write a note on a cell (an entitlement of a version)
  and mark a draft's cell "to decide". `kaiten_get_catalog(plan=...)` lists a draft's cells still to decide
  under `to_decide`, at the cost of one read per draft; `notes=true` adds every version's
  `entitlement_notes` (`entitlement`, `note`, `to_decide`, `by`, `at`), at one read per version shown. Neither
  key appears when there is nothing. A draft with a cell to decide is not published, and the refusal names the
  cells with their notes. Granting the entitlement on the version clears its mark; no tool writes a note, nor
  sets or lifts a mark: that stays in the console. On a Kaiten older than 26.12.0 the catalogue reads as
  before.
- Kaiten's other refusals of these entitlements (a price or a voucher boost on a combined one, a metered
  price on a per-resource one) reach the agent with their code and a line saying what to do instead.

## AI credit control plane

AI credits are in **preview**: Kaiten serves them only where its platform flag is on, and the charge
explanations, the organization listing, refunds, vendor costs on commits and rule authors need
**Kaiten 26.11.3 or later**. The AI tools are **off by default** in this server. Set
`KAITEN_MCP_ENABLE_AI=true` before starting the process to register the experimental module: six AI reads
in read-only mode, all eleven intents in write mode. Unset, false and malformed values deny; only `true`
(case-insensitive, surrounding whitespace ignored) opts in. Restart the process to change this fixed
policy. Without it, the initialization instructions carry no AI-credit guidance, and calls to unregistered
AI names make no API requests.

This is local opt-in, **not authorization**. The API independently authenticates/scopes the caller and
requires its deployment AI policy; a server `403 AIUsage.Disabled` remains authoritative, even with local
opt-in or caller metadata. No tool changes that policy or calls a provider. Plan a quiesce/drain before
server disable: disabling during inference may leave settlement pending; retain the transaction identity.

The switch only adds the AI tools. Whatever it says, the generic tools keep what they have done since
0.2.0: `kaiten_get_catalog`, `kaiten_search`, `kaiten_get_usage` and the customer and instance views list
`NUMBER_AI_CREDIT` entitlements, `kaiten_save_entitlement` and `kaiten_save_license` create and grant them,
and `kaiten_report_usage` appends to them. A stricter projection, which omits AI credit entitlements from
the generic tools and refuses to change them before any write, exists for code that builds the server
itself (`kaiten_mcp.server.build(hide_ai_entitlements=True)`); no environment variable turns it on. It
classifies rows by contract types only, never by config or metadata keys; targeting inspection uses
Core's original-type metadata (`entitlementType` on known schema entries, `entitlementTypes` beside
rehearsal facts) and omits unclassified entries from older servers; immutable audit evidence stays
readable unchanged.

The installed SDK's private authenticated HTTP bridge stays in use until a coherent experimental SDK
namespace/contract is available. No SDK pin change or eager experimental namespace import is required.

Models are identities owned by your organization, with exact provider aliases and optional USD vendor
costs — not a synchronized provider catalogue, credential store, or inference runtime. Model costs use
string decimals (6 integer digits, 12 decimal places); conversion rates use 8 digits and 10 places;
credit caps, refunds and usage `units` use 12 digits and 6 places; a commit's `vendor_cost` 12 digits and
12 places. Floats and exponent notation are refused.

- Define a `NUMBER_AI_CREDIT` entitlement with `kaiten_save_entitlement`. It must aggregate by `SUM`;
  its licence grant and read usage remain ordinary numeric credits. `kaiten_report_usage` accepts only
  `append` for AI credit adjustments, never `set`; a wrong charge is corrected with
  `kaiten_refund_ai_inference`.
- Grant credits with `kaiten_save_license`, then configure rules with `kaiten_save_ai_rule` on an **exact
  licence version slug**, such as `premium-v2`. A rule selects an entitlement, an optional model and an
  optional request type (omitting selectors on creation means wildcard). Inspect `kaiten_get_ai_rules`
  (which also says who created and last changed each rule, and whether the licence or a compatible add-on
  grants the pool) and use its rule id to edit; an identical edit writes nothing. Creation is not
  retry-safe: inspect the rules after an uncertain create before trying again. `rates` replaces the rate
  map; omitted selectors, caps and error policy are preserved on edit. Explicit selector/cap clearing is
  not exposed. `kaiten_archive_ai_rule` archives a rule: without `confirm` it shows the rule and which
  rule would price its calls instead, or none; an archived rule cannot be edited or restored.
- Editing rules changes the instances on that version immediately. Prefer a new version and configure
  its rules explicitly: `kaiten_save_license(new_version_of=...)` copies grants, **not AI rules**.
  Model and rule reads are available on read-only servers; authoring, reports and refunds are not.
- `kaiten_report_ai_usage` moves a customer's credits, so it only previews the report it would send
  until it is called again with `confirm=true`, for reserve and commit alike. `phase="reserve"` holds
  estimated credits before your application sends a provider request. Supply a model identity or exact
  alias, request type and quantities. Commit the actual quantities with `phase="commit"` and
  `request_status` (`SUCCESS`, `PROVIDER_ERROR`, `CUSTOMER_ERROR`, or `NOT_SENT` to release an unsent
  request). Commit can omit model/request type to inherit a reservation. `usage={}` is allowed; `units`
  and `unitType` must be supplied together. A commit of a sent request may carry `vendor_cost`, what the
  provider charged in USD as a decimal string: evidence beside the cost Kaiten computes from the model's
  catalogue costs, never a change to the credits charged. A release for a transaction that never
  reserved answers `RELEASED` with the warning `NO_RESERVATION` and closes that transaction id: a later
  reserve or commit under it is a conflict.
- Use the same `transaction_id` for reserve and commit, scoped to instance + entitlement. It is 1–128
  exact characters from `[A-Za-z0-9._:-]`; retry only the identical phase/body, `vendor_cost` included
  byte for byte (`0.01` and `0.010` are different bodies). The tool never sends `Idempotency-Key` on a
  report. A changed retry is a conflict, not a new charge; an identical one answers `replayed: true`.
  Reservation TTL is validated against the deployment's configured maximum by Kaiten; commits refuse
  TTL. Reservations do not lock rates, and commits account actual usage even beyond limits. Inspect the
  returned `usage.ai` status, authorization, the rule that priced it (`rule {id, specificity}`), warnings,
  exact credits and remaining balance — a recorded commit is not authorization to run inference.
- `kaiten_get_ai_history` returns one bounded inference page of a pool with the API cursor, or open
  reservations with `open_reservations=true`; `kaiten_list_ai_inferences` reads the whole organization,
  each row naming its instance and pool. Rows carry, where the server keeps them, the pricing snapshot
  that charged them, the licence, warnings, `reportSeq`, `vendorCost`, `refunds` and `credits.refunded`.
  Filters are `authorized`, `model_slug`, `model` (as sent), `request_type`, `status` and `since`/`until`
  (the last 30 days by default; a `transaction_id` alone searches the whole history). Members and warning
  codes a server adds later are passed through untouched.
- `kaiten_list_ai_inferences(unpriced=true)` groups the usage no rule priced (`authorized=false`) by model
  as sent and denial reason (`UNKNOWN_MODEL`, `MODEL_ARCHIVED`, `NO_RULE`). The grouping is done by this
  server from at most `scan_limit` operations, and the answer says when more exist.
- `kaiten_explain_ai_charge` explains one operation from its own record: the rule snapshot, the formula
  recomputed from the snapshot and the stored usage, the error policy and the clamp, set against Kaiten's
  figures, the counter before and after, vendor cost, warnings with their meaning, refunds and what is left
  to refund. It never reads today's rules; an operation recorded without a snapshot is said to have none.
- `kaiten_get_ai_rate_card` lists a pool's active rules on one licence version with their ladder level,
  and for a model (catalogue slug or exact external id) says which rule would price each request type. It
  is computed by this server from the rules and models read now, with Kaiten's ladder: the model's own
  rule for the type, then its own rule for every type, then any model for the type, then any model for
  every type. Unknown and archived models are never priced, not even by a wildcard. Kaiten decides at
  report time.
- `kaiten_refund_ai_inference` gives back credits charged for one committed operation, in full or in
  part, under an `idempotency_key` the agent chooses once and reuses on every retry. Without `confirm` it
  shows the charge, what was refunded, what is left, and what Kaiten would refuse. The refund lands in the
  usage window open now, as a negative report never refused by the pool's limit; the answer says what is
  left to refund. Normal API denial/conflict codes reach the agent unchanged. No tool calls an AI provider.

### Configure AI pricing

No skill of the plugin covers AI pricing, so the workflow lives here and in the tools' descriptions:

1. **Models.** `kaiten_save_ai_model` once per model your application calls, with the exact identifiers
   it sends as `model` in `external_ids`, and optionally USD vendor costs. A model the catalogue does not
   know is never priced.
2. **Pool.** `kaiten_save_entitlement(type="NUMBER_AI_CREDIT", aggregation="SUM")`.
3. **Grants.** `kaiten_save_license` grants the pool on each licence version; prefer a new version
   (`new_version_of=...`) to editing a published one. Rules are not copied to a new version: do step 4
   for it again.
4. **Rules.** `kaiten_save_ai_rule` per licence version, pool and selector. A rule with a model and a
   request type is the most specific; leaving either out makes a wildcard. **A wildcard prices future
   models too**: every model added to the catalogue later, and every model that is not archived and has no
   rule of its own, is charged at the wildcard's rates from its first call. Use one only when that is what
   you want, and give expensive models their own rule.
5. **Check.** `kaiten_get_ai_rate_card(license=..., entitlement=..., model=...)` says which rule would
   apply to each request type, without holding any credit. Never reserve to test a price: a reserve is a
   real hold on the customer's pool.
6. **Watch.** `kaiten_list_ai_inferences(unpriced=true)` shows which models customers call that no rule
   prices; `kaiten_explain_ai_charge` explains any single charge.
7. **Correct.** A release (`NOT_SENT` commit) never charges, and a release for a transaction that never
   reserved closes its id for good. A wrong charge is corrected with `kaiten_refund_ai_inference`, which
   stays tied to the charge it corrects and gives back at most what was charged, not with a negative
   `kaiten_report_usage`. Past usage is never repriced by a rule change.

Example rule input: `license="premium-v2", entitlement="ai-credits", model="assistant",
request_type="COMPLETION", rates={"perInputToken": "0.000001", "perOutputToken": "0.000002"}`.
AI `usage` accepts `inputTokens`, `outputTokens`, `cacheReadInputTokens`, `cacheWriteInputTokens`,
`durationMs` (non-negative int64 integers), and `units`/`unitType` (`image`, `second`, `frame`).
Rates additionally accept `perCachedInputToken`, `perCacheWriteToken`, `perRequest`, `perSecond` and
`perUnit`; vendor costs accept those except `perSecond`.

## Running it

It speaks both standard MCP transports:

- **stdio**, for a client that spawns the server on your machine. The token comes from `KAITEN_API_TOKEN`.
- **Streamable HTTP** at `/mcp`, for a shared or remote server. Each request authenticates with its own
  `Authorization: Bearer ksh_...` header, which the server forwards to Kaiten untouched.

```bash
# from PyPI, with uv
KAITEN_API_BASE_URL=http://localhost:6060/api KAITEN_API_TOKEN=ksh_... uvx kaitencloud-mcp stdio
uvx kaitencloud-mcp http --port 8000

# with Docker
docker run -i --rm -e KAITEN_API_BASE_URL=... -e KAITEN_API_TOKEN=ksh_... ghcr.io/kaitencloud/kaiten-mcp:0.7 stdio
docker run -p 8000:8000 -e KAITEN_API_BASE_URL=... ghcr.io/kaitencloud/kaiten-mcp:0.7   # http, the default

# from a checkout
KAITEN_API_BASE_URL=http://localhost:6060/api KAITEN_API_TOKEN=ksh_... uv run kaiten-mcp stdio
docker build -t kaiten-mcp .
```

The package is [`kaitencloud-mcp`](https://pypi.org/project/kaitencloud-mcp/) and the image
`ghcr.io/kaitencloud/kaiten-mcp`. `kaiten-mcp` on PyPI is an unrelated project.

[MCP.md](./MCP.md) has the client configurations (Claude Code, Claude Desktop, Cursor, VS Code) and how to
get a token.

| Variable | Default | |
| --- | --- | --- |
| `KAITEN_API_BASE_URL` | `http://localhost:6060/api` | Kaiten's **gateway**: it is what accepts a `ksh_` token. Not the API container |
| `KAITEN_API_TOKEN` | | The token for stdio only; never used for HTTP requests |
| `KAITEN_MCP_ENABLE_AI` | `false` | Explicit `true` registers experimental AI intents; not server authorization |
| `KAITEN_MCP_READ_ONLY` | `false` | Register read tools only (also `--read-only`) |
| `MCP_HOST` / `MCP_PORT` | `0.0.0.0` / `8000` | HTTP listener |
| `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS` | | Comma-separated allowlists for the HTTP transport's Host/Origin check. Without them, the check applies when bound to localhost only |
| `KAITEN_API_TIMEOUT` | `30` | Seconds per API call |

`GET /health` reports the server's version and whether Kaiten's gateway answers.

### Hosted HTTP

Run `kaiten-mcp http --hosted` to require authentication before MCP dispatch, including
initialization, discovery, and notifications. Configure
`KAITEN_API_BASE_URL=https://<gateway>/api` (the public Kaiten gateway, not the Core service),
set `MCP_ALLOWED_HOSTS` to the exact client-facing Host values, and leave `KAITEN_API_TOKEN` unset.
Set `MCP_ALLOWED_ORIGINS` to the exact browser origins you permit; clients without an Origin
header do not need an origin entry. Use the exact `/mcp` path. Browser CORS preflight is not provided.

Hosted mode checks the caller's organization JWT or `ksh_` token with the gateway's
`GET /api/authorization` on every MCP request. Tool calls still use that caller's bearer and the
API still enforces its own scopes. Cookies are not forwarded. Hosted auth doesn't apply to
`GET /health`. Without `--hosted`, HTTP discovery remains public and SDK calls still require the
caller's bearer. Stdio is unchanged.

For Kubernetes, see the standalone [Kaiten MCP Helm chart](./charts/kaiten-mcp/README.md).
It is disabled by default and does not configure routing. If you expose it, preserve the exact
`/mcp` path and the caller's `Authorization` header, configure TLS and limits separately,
and keep `/health` private.

HTTP API calls require the caller's own nonempty `Authorization: Bearer ksh_...` header. Missing,
empty or malformed credentials fail before any API call; `KAITEN_API_TOKEN` is never an HTTP fallback,
even on a single-user server. Existing headerless HTTP clients must start sending a token or use stdio.
Kaiten's gateway validates the caller's token and scopes; a 401 or 403 is never retried with a process
credential. In standalone HTTP mode, initialization and discovery remain public. `/health` does not
require a bearer in either mode.

Host/Origin allowlists protect the transport but do not authenticate callers; use TLS for remote
connections.

## Development

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest                  # unit tests: the real SDK over a mocked Kaiten
```

`tests/e2e` drives every tool but the billing and webhook ones through a real MCP client against a
live Kaiten: a subscription and its invoices can never be deleted, only Kaiten Cloud serves webhooks,
and the suite cleans up after itself. With
[Kaiten](https://github.com/kaitencloud/kaiten)'s own stack and its demo dataset (`task quickstart`, which
seeds the Kaiten Sushi Shop), and a token with `read:*` and `write:*` on that organization:

```bash
KAITEN_API_BASE_URL=http://localhost:6060/api KAITEN_API_TOKEN=ksh_... uv run pytest -m e2e
```

It creates everything it needs under a run-unique suffix and deletes it afterwards, except one service
account (`e2e-mcp`): Kaiten has no way to delete one.

## License

The Kaiten MCP server is open source and licensed under the
[Apache License, Version 2.0](./LICENSE).

By contributing, you agree to certify your contribution under the
[Developer Certificate of Origin 1.1](./DCO.md).

The Kaiten name and logos are not licensed under Apache-2.0. See the
[Kaiten trademark policy](https://github.com/kaitencloud/kaiten/blob/main/TRADEMARKS.md).
