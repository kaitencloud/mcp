# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- **The Kaiten plugin, 0.2.0**, carries what OpenAI's plugin directory reads from the package. Its
  `mcp.json` states how the hosted server signs people in (OAuth, with the client's own metadata document
  as its identity), and its `plugin.json` holds the review material: five test cases the plugin answers
  and three it declines, on the Kaiten Sushi Shop sample data, and the statement that the plugin sells
  nothing. The listing says who the plugin is for and what it leaves to the Kaiten console, names five
  capabilities, and its three starter prompts, shared with Antigravity's manifest, no longer need a
  customer's name. The plugin's README no longer says that no directory lists it. The server is unchanged.

## [0.8.1] - 2026-12-21

Dependency upgrades that close the open security advisories, in the package and in the container image.
The server's tools and behaviour are unchanged: it still has 46 tools, 20 of them reads, and the hosted
server 44.

### Security

- `fastmcp` and `fastmcp-slim` 4.1.0 → 4.2.10: component authorization skipped on direct calls after a
  transform, and OAuth client-credentials providers not bound to their issuer. The server uses neither
  component authorization, transforms nor FastMCP's OAuth client. The package now requires `fastmcp`
  4.1.2 or later.
- `cryptography` 46.0.4 → 51.0.1: a Bleichenbacher oracle in PKCS#7 decryption, X.509 name-constraint and
  path-building flaws, a subgroup attack on SECT curves, a buffer overflow with non-contiguous buffers,
  and the OpenSSL bundled in its wheels.
- `opentelemetry-api` 1.39.1 → 1.46.2: unbounded `tracestate` and quadratic-time `traceparent` parsing.
  The package now requires `opentelemetry-api` 1.45.2 or later, since the server reads the trace context
  a client sends with each request.
- `urllib3` 2.6.3 → 2.8.1: unbounded chunk-size lines, an infinite loop in chunked deflate streaming,
  ignored HTTPS proxy TLS settings, decompression-bomb safeguards bypassed, and sensitive headers forwarded
  across origins on redirects.
- `requests` 2.32.5 → 2.34.2: insecure temporary file reuse in `extract_zipped_paths()`.
- `dnspython` 2.8.0 → 2.9.2: excessive memory and CPU use when parsing names.
- `joserfc` 1.7.5 → 1.8.0: the compact JWS size guard allocated attacker-controlled segments first.
- `pydantic-settings` 2.12.0 → 2.16.4: nested secrets followed symlinks outside `secrets_dir`.
- `python-dotenv` 1.2.1 → 1.2.4: `set_key` followed symlinks and could overwrite another file.
- `Pygments` 2.19.2 → 2.21.0: a regular expression denial of service when matching GUIDs.

### Fixed

- The release workflow's step that publishes `server.json` to the MCP Registry named a tag of
  `sigstore/cosign-installer` that does not exist, so the step did not run for 0.8.0 and that version is not
  in the registry. It now names the commit of the action's v4.1.2.

## [0.8.0] - 2026-12-20

The hosted server keeps credentials out of the conversation and offers 44 tools; a server you run yourself
keeps its 46, 20 of them reads. Every tool states its hints and a title, the repository gains the Kaiten
plugin and the server's entry for the official MCP Registry. It works with the same Kaiten releases as
0.7.0.

### Changed

- **The hosted server keeps credentials out of the conversation.** Started with `http --hosted`, the server
  leaves out `kaiten_issue_token`, whose answer holds a new token, and `kaiten_configure_connector`, whose
  settings carry a connector's credentials; `kaiten_save_webhook` creates an endpoint without returning its
  signing secret, which is read in the Kaiten console, under Integrations, Webhooks. It offers 44 tools. A
  server run over stdio, or `http` without `--hosted`, is unchanged.
- **Every tool states its four hints and a title.** `readOnlyHint`, `destructiveHint`, `idempotentHint` and
  `openWorldHint` are set on every tool, reads included. `destructiveHint` is now true for every write that
  can overwrite, retire, cancel, revoke, delete, replace what a zone runs, mark an invoice paid or start
  billing, and false only for those that add (`kaiten_provision_instance`, `kaiten_create_release`,
  `kaiten_save_voucher`, `kaiten_issue_token`). `kaiten_save_webhook` and `kaiten_configure_connector` are
  open-world. `kaiten_provision_instance`, `kaiten_save_license` and `kaiten_refund_ai_inference` are no longer
  marked idempotent.
- `kaiten_overview` and `kaiten_get_billing` no longer open with "Start here"; the server's instructions
  still say which call comes first. `kaiten_configure_connector` no longer names where Kaiten stores
  credentials.
- The documentation link is now https://docs.kaiten.sh/docs/mcp-server.

### Added

- **The Kaiten plugin, 0.1.0**, in `plugins/kaiten`: the hosted server and seven skills,
  `review-customer-attention`, `change-a-license`, `explain-feature-access`, `review-billing`,
  `onboard-a-customer`, `ship-a-release` and `run-a-beta`, with a manifest for Claude, one in the Agent Plugins format for ChatGPT and Codex, and one for Antigravity. The
  repository is its marketplace for Claude Code (`.claude-plugin/marketplace.json`) and Codex
  (`.agents/plugins/marketplace.json`); `gemini-extension.json` installs the server in Gemini CLI. A test
  keeps the manifests in step and fails when a skill names a tool the hosted server does not offer.
- The server's identity carries Kaiten's icons.
- `server.json`, the server's entry in the official MCP Registry, as `io.github.kaitencloud/kaiten`: the
  hosted server and the `kaitencloud-mcp` package. A version tag publishes it once PyPI has the release.
- The README gives example prompts, the privacy policy and where to get support.

## [0.7.0] - 2026-12-12

The Helm chart's hosted worker offers the write tools. The server itself is unchanged: it still has 46
tools, 20 of them reads, and works with the same Kaiten releases as 0.6.0.

### Changed

- **The Helm chart no longer forces read-only mode.** The hosted worker it renders offers every tool, reads
  and writes, as the server does when you run it yourself: what a caller may change is its token's or its
  role's to say, and Kaiten checks it on every call. A new value, `readOnly`, starts the worker with
  `--read-only` again; it is `false` by default, so an installation that upgrades the chart and wants to
  keep a worker that only reads sets `readOnly: true`. The chart goes from 0.1.0 to 0.2.0. The server itself
  is unchanged, and the AI credit tools stay off in the chart.

## [0.6.0] - 2026-12-09

Entitlements that count per resource, combined entitlements, and the License matrix's notes. Their
arguments need **Kaiten 26.12.0 or later**, and the server now requires `kaitencloud` 1.4.0 or later. No
tool is added: the server still has 46, 20 of them reads.

### Added

- `kaiten_save_entitlement` takes `limit_scope` (`INSTANCE` or `RESOURCE`) and `sources`, a map of
  entitlement slugs to weights that makes a combined entitlement. Both are set at creation; `sources` on an
  existing combined entitlement replaces its sources and weights as a whole. Weights are sent as exact
  decimal strings. What Kaiten would refuse (one source, an unknown or per-resource source, a weight out of
  range, a change of scope, a reported entitlement made combined) is refused before anything is written.
  The entitlement's projection, in `kaiten_get_catalog` too, shows `limit_scope`, `usage_source` and
  `sources`.
- `kaiten_get_usage` takes `instance`, `by_resource` (one row per resource, so that `min_percent`, `states`
  and the order find the resources nearest their limit) and `resource` (one resource's counter). A
  per-resource entitlement's row carries `resources {count, at_limit}`; a combined one's carries each
  source's own usage, limit and weight, and `enforced: false`. The same rows appear in
  `kaiten_get_instance` and `kaiten_get_customer`.
- `kaiten_report_usage` takes `resource`: required for an entitlement that counts per resource, refused for
  any other, checked before anything is sent. The answer is the resource's counter. A report past the
  ceiling of resources is `rejected`, with how to free a place.
- `kaiten_get_usage_reports` takes `resource`, and each report names the resource it counted for.
- `kaiten_get_catalog` reads the License matrix's notes: with a plan, each DRAFT version lists under
  `to_decide` the entitlements still to decide, and `notes=true` adds each version's `entitlement_notes`
  (`entitlement`, `note`, `to_decide`, `by`, `at`). Neither key appears when there is nothing, and a Kaiten
  older than 26.12.0 reads as before. Notes and marks are written in the console only; no tool writes them.
  Where AI credit entitlements are hidden, their cells are left out too, which takes reading the catalogue:
  a token that cannot gets the plan without the cells, and `to_decide_unavailable` says why.
- `kaiten_delete(kind="entitlement_resource", instance=..., entitlement=..., slug=<resource key>)` forgets
  one resource's counter, after a preview of its counter and of how many resources the instance counts. It
  answers `unchanged` when the key most likely held no counter: it read 0 and the count did not move.

### Changed

- `kaiten_set_license_state(action="publish")` answers `rejected`, with the entitlements under `to_decide`,
  their notes under `entitlement_notes`, and what to do, when the console's License matrix still marks an
  entitlement "to decide" on the draft. Kaiten's refusal stays the check: the tool does not read the marks
  before publishing. Where AI credit entitlements are hidden, the answer names none of theirs.
- `kaiten_save_license` refuses to grant a combined entitlement before writing anything, and
  `kaiten_report_usage` refuses to report on one; `kaiten_get_usage_reports` names the sources to read
  instead of a combined entitlement's history.
- A refusal Kaiten answers for these entitlements from any operation (`EntitlementIsCombined`,
  `UnsupportedLimitScope`, `ResourceLimitReached`, `ResourceKeyRequired`, `ResourceKeyNotAllowed`,
  `NotPerResource`, `CellsToDecide`) reaches the agent with a line saying what to do instead.
- `kaiten_overview`, `kaiten_get_instance`, `kaiten_get_customer` and `kaiten_list_instances` no longer
  count a combined entitlement as a reason for attention, as nothing is enforced on it; a per-resource one
  says how many of its resources are at the limit.
- The server's instructions describe the two kinds of entitlement, and where a draft's cells to decide are
  read.

## [0.5.0] - 2026-11-30

AI credit tools, in preview: registered only with `KAITEN_MCP_ENABLE_AI=true`, and served by Kaiten only
where AI credits are switched on. The tools marked below need **Kaiten 26.11.3 or later**, the first
release carrying [kaitencloud/kaiten#98](https://github.com/kaitencloud/kaiten/pull/98).

### Added

- Opt-in hosted HTTP authentication (`http --hosted`) checks caller authorization before
  MCP initialization, discovery, or tool dispatch. Standalone HTTP and stdio remain available.
- A standalone, disabled-by-default Helm chart deploys the hosted worker and a ClusterIP Service.
  Operators configure routing separately.
- AI credit tools: `kaiten_get_ai_models`, `kaiten_get_ai_rules`, `kaiten_get_ai_history`,
  `kaiten_save_ai_model`, `kaiten_save_ai_rule` and `kaiten_report_ai_usage`.
- `kaiten_explain_ai_charge`: one operation's charge, rebuilt from its own pricing snapshot and usage.
  Needs the Kaiten version above.
- `kaiten_list_ai_inferences`: the organization's AI operations across instances and pools, and with
  `unpriced=true` the usage no rule priced, grouped by model and denial reason. Needs the Kaiten version
  above.
- `kaiten_get_ai_rate_card`: a pool's rules on one licence version with their level, and which rule would
  price a given model.
- `kaiten_refund_ai_inference`: gives back credits charged for one operation, under an idempotency key.
  Needs the Kaiten version above.
- `kaiten_archive_ai_rule`: archives a conversion rule, after showing which rule would price its calls
  instead.
- `kaiten_report_ai_usage` takes a commit's `vendor_cost` (needs the Kaiten version above) and says when
  an answer is a replay; `kaiten_get_ai_history` filters by authorization, model, request type and date.

### Changed

- `kaiten_report_ai_usage` previews the report until called with `confirm=true`: a reserve holds, and a
  commit charges, a customer's credits.
- `kaiten_get_ai_history` looks a transaction id up over the pool's whole history, not the last 30 days.
- `kaiten_update_instance`, when a call changes metadata keys and nothing its `PUT` carries, sends only
  the keys passed (`null` removes one), for Kaiten to merge into what it holds with
  `PATCH /instances/{slug}`, so a change another caller makes to other keys meanwhile is kept. This
  needs **Kaiten 26.11.4 or later**, the first release carrying
  [kaitencloud/kaiten#107](https://github.com/kaitencloud/kaiten/pull/107). An older Kaiten (26.11.3 and
  before) refuses the member before applying anything; the tool then writes the merged metadata back
  whole with a `PUT`, as before. A call that also changes the name, description, plan, license, zone or
  term merges the metadata itself and sends it whole in that one `PUT`, on any Kaiten, so a refusal
  writes nothing. In both cases where the metadata is written back whole, the answer says so.
- `kaiten_save_flag` checks a beta's prerequisites before it writes one, and can now refuse a save it
  used to make. A flag whose metadata `stage` is `private_beta`, `public_beta` or `open_beta`, or whose
  rules read `betaAccess`, `betaOptIn` or `betaOptOut` on the instance (`instance.metadata`, not the
  customer's), needs those lists declared as instance metadata fields that accept its slug: otherwise
  its rules can never match. When one is missing or refuses the slug, nothing is written and the answer
  carries, under `beta.fix`, the `kaiten_save_metadata_field` calls that prepare them. The check runs
  only when a call makes the flag a beta, moves its stage or changes which lists its rules read, so
  turning a beta off is never held back. `kaiten_get_flags` shows the same state for one flag.

## [0.4.0] - 2026-11-06

### Added

- `kaiten_save_plan_settings`, a billing tool for a plan's own settings: whether the organization's public
  catalogue lists it, the FREE plan its instances fall back to when a subscription ends, what a trial without
  a payment method becomes at its end, and how many days before a trial's end its reminder fires. Its answer
  names the version the public catalogue offers, or why it offers none, and warns of a public plan with a
  PAID version and no fallback plan, as the console does. `kaiten_get_catalog` says whether each public plan
  is listed. The server goes from 44 to 45 tools.
- `kaiten_save_license` sets how a version is sold: `pricing` (FREE, PAID or CUSTOM),
  `requires_payment_method`, `trial_days` and `self_serve_cta_url`. `kaiten_get_catalog` shows them on each
  version, with each plan's public listing and fallback plan, and with a plan, all of its settings.
- `kaiten_report_usage` takes an `idempotency_key`, sent as the report's `Idempotency-Key`. A report repeated
  under the same key, behavior and amount counts nothing again, and answers `unchanged` and `replayed`; a key
  already spent on a report of another behavior or amount answers `rejected`. The answer carries the
  `transaction_id` Kaiten recorded and `replayed`, and says when Kaiten did not store metadata over 4 KiB.
- `kaiten_get_usage_reports`, a read tool: the reports Kaiten accepted for an instance's entitlement, newest
  first, or the one sent under an `idempotency_key`. The server goes from 45 to 46 tools, and read-only mode
  from 19 to 20.
- Usage shows when its window started, `period_start`, next to `resets_at`, in `kaiten_get_instance`,
  `kaiten_get_usage` and `kaiten_report_usage`'s answer: a BILLING_PERIOD window can be checked against the
  subscription's period.
- `kaiten_save_metadata_field` takes a `position` among the resource type's active fields, 0 first. It
  rewrites their order only when a field is not at its place, which also separates the fields an archive and
  a re-create left at the same position, and `changes.order` says which moved.
- An unlimited NUMBER grant shows the values Kaiten stores next to `"unlimited"`: `raw_value` and
  `overage_percent`, -1 and -1, in `kaiten_get_catalog` and `kaiten_save_license`'s answers. Usage measured
  against an unlimited limit shows `raw_limit` and `overage_percent`.
- `kaiten_get_customer` shows a customer's `billing_email`, where invoices sent to it go, and
  `kaiten_save_customer` sets it: Stripe needs one to send an invoice (`SEND_INVOICE`). Left out, it is kept,
  and `""` removes it.

### Changed

- `kaiten_set_license_state` says when moving a public plan's default version changes what its public
  catalogue offers, or takes the plan out of it.
- The server's instructions: a usage report is safe to repeat only with the same `idempotency_key`; without
  one, never repeat a report that answered.

### Fixed

- A version made with `kaiten_save_license(new_version_of=...)` is sold as the version it comes from. It was
  created CUSTOM, Kaiten's default: made the default, it stopped a self-serve plan selling at checkout, and
  Kaiten refused it outright on a plan another plan falls back to (`CreateLicense.FallbackMustBeFree`).

## [0.3.0] - 2026-11-02

### Added

- Ten billing tools, for an organization where billing is on: `kaiten_get_billing`, `kaiten_get_prices`
  (with the invoice a subscription would issue), `kaiten_get_invoices`, `kaiten_save_prices`,
  `kaiten_subscribe_instance`, `kaiten_cancel_subscription`, `kaiten_set_instance_addon`, `kaiten_save_voucher`,
  `kaiten_redeem_voucher` and `kaiten_mark_invoice_paid`. Where billing is off, they say why, from Kaiten's
  billing capabilities. A voucher's code shows by its last four characters, except in the answer that creates it.
- Three webhook tools for Kaiten Cloud: `kaiten_get_webhooks`, which also searches the catalogue of the events
  Kaiten publishes, `kaiten_save_webhook` and `kaiten_delete_webhook`. The catalogue is read from the SDK's
  generated event models. A webhook URL shows by its scheme and host only, and a new endpoint's signing secret
  only in the answer that creates it.
- The server goes from 31 to 44 tools, and read-only mode from 15 to 19.

### Changed

- The server requires `kaitencloud` 1.1.0, whose models follow Kaiten 26.10.8: use it with Kaiten 26.10.8 or
  later. The scopes `kaiten_issue_token` takes come from the SDK's `Scope`, which now lists billing's.

### Security

- Over Streamable HTTP, each request must bring its own `Authorization: Bearer ksh_...` header.
  `KAITEN_API_TOKEN` is never an HTTP fallback, even on a single-user server: a client that sent no
  header is now refused, and must send its own token or use stdio. stdio is unchanged.
- Critical TLS and JWT dependencies are updated.

### Fixed

- Usage is set against the limit Kaiten enforces on the instance: the License's grant with its
  add-ons, voucher boosts and entitlement exception applied, rather than the License's grant alone.
  `kaiten_get_usage`, `kaiten_get_instance` and the views built on them read it, and
  `kaiten_report_usage` no longer refuses a report on an entitlement held through an add-on or an
  exception.
- Kaiten's refusals reach the agent whole (status, code, detail, error id and each field at fault),
  and the server logs them on one line instead of a traceback.
- `kaiten_list_instances` finds a lifecycle stage whatever its case.

## [0.2.0] - 2026-10-22

The first public release of the Kaiten MCP server. It replaces the server that turned every operation
of the Kaiten API into a tool of its own, which was never released.

### Added

- 31 intent-level tools over the Kaiten API, built on the official Python SDK (`kaitencloud`):
  orientation and search, customers and instances, usage, the catalog and Licenses, feature flags,
  releases and deployment zones, access and audit, settings, and a deletion that previews its blast
  radius until confirmed.
- The stdio transport, with the token in `KAITEN_API_TOKEN`, and Streamable HTTP at `/mcp`, where
  each request brings its own `Authorization: Bearer ksh_...` header.
- A read-only mode (`KAITEN_MCP_READ_ONLY=true` or `--read-only`) that registers the 15 read tools
  only.
- `GET /health`: the server's version, and whether Kaiten's gateway answers.
- The package on PyPI, [`kaitencloud-mcp`](https://pypi.org/project/kaitencloud-mcp/), and the image
  `ghcr.io/kaitencloud/kaiten-mcp`.

[Unreleased]: https://github.com/kaitencloud/mcp/compare/v0.8.1...HEAD
[0.8.1]: https://github.com/kaitencloud/mcp/releases/tag/v0.8.1
[0.8.0]: https://github.com/kaitencloud/mcp/releases/tag/v0.8.0
[0.7.0]: https://github.com/kaitencloud/mcp/releases/tag/v0.7.0
[0.6.0]: https://github.com/kaitencloud/mcp/releases/tag/v0.6.0
[0.5.0]: https://github.com/kaitencloud/mcp/releases/tag/v0.5.0
[0.4.0]: https://github.com/kaitencloud/mcp/releases/tag/v0.4.0
[0.3.0]: https://github.com/kaitencloud/mcp/releases/tag/v0.3.0
[0.2.0]: https://github.com/kaitencloud/mcp/releases/tag/v0.2.0
