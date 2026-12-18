# Kaiten

Kaiten is the open-source control plane for B2B SaaS: what each customer bought, what they may use, how
much they used and where it runs. This plugin connects an AI assistant to your organization on Kaiten
Cloud through Kaiten's hosted MCP server, `https://app.kaiten.sh/mcp`, and adds seven skills for work a
B2B SaaS team does every week.

## What it needs

An organization on [Kaiten Cloud](https://kaiten.sh), and a Kaiten account in it, or a service account
token where the client cannot sign in. A self-hosted Kaiten runs the server itself: see
[Run it yourself](https://docs.kaiten.sh/docs/mcp-server/run-it-yourself).

## What it contains

- **The hosted MCP server**, declared by its address. The plugin holds no credential and runs no code
  on your machine.
- **Seven skills**, which tell the assistant how to do one job with the server's tools:

| Skill | What it does |
| --- | --- |
| `review-customer-attention` | Lists the customers that need a look: usage at or close to a limit, License terms ending or ended, unhealthy Instances. Reads only. |
| `change-a-license` | Changes what a plan's License grants through a new draft version, checks it, publishes it and moves the Instances you name, after saying who is affected. |
| `explain-feature-access` | Explains why a customer gets a feature or a flag variant, or does not, from the rules and grants that decide it. Reads only, unless you ask for a change. |
| `review-billing` | Lists overdue invoices, those held or waiting for your accounting system, and what the next invoice of an Instance will contain. Reads only, unless you ask to record a payment. |
| `onboard-a-customer` | Sets up a newly signed customer: the customer, its Instance on the License version you approved, in its deployment zone and with its term, and its subscription where billing is on, after a preview of what it will be billed. |
| `ship-a-release` | Creates a Release from its component versions and records its deployment zone by zone, saying what each zone runs and which Instances it holds before and after. Kaiten records the deployment; your pipeline performs it. |
| `run-a-beta` | Runs a feature's beta on one flag: invites Instances, opens it to customers who opt in, then to everyone, then releases it, checking the outcome for named Instances after each step. |

## Install it

The plugin is not listed in any directory yet. Each client below installs it from this repository.
What works today differs by client, because Kaiten Cloud's sign-in admits only the clients it knows.

### Claude

**claude.ai and the Claude desktop app.** Open [your plugins](https://claude.ai/customize/plugins),
select **Add**, then **Add marketplace**, and enter `https://github.com/kaitencloud/mcp`. Install
**Kaiten**, then connect its connector and sign in to Kaiten: Kaiten Cloud's sign-in admits Claude's
connectors. On a Team or Enterprise plan, an Owner adds a plugin's connectors for the organization.

**Claude Code.** In a terminal:

```bash
claude plugin marketplace add kaitencloud/mcp
claude plugin install kaiten@kaiten
```

The skills load at once. The server needs one more step for now: Kaiten Cloud's sign-in does not yet
admit Claude Code's own client, which is what the plugin's server entry signs in with. Until it does,
connect Kaiten as the [Claude page](https://docs.kaiten.sh/docs/mcp-server/claude#claude-code) of the
documentation says, with the connector you added in Claude or with a service account token. A server
you add with `claude mcp add` at the same address takes the place of the plugin's entry; if you use the
connector instead, turn the plugin's `kaiten` server off in `/mcp`.

### Codex and ChatGPT

**Codex**, in the CLI and in the ChatGPT desktop app:

```bash
codex plugin marketplace add kaitencloud/mcp
```

Then open `/plugins` in Codex, choose the **Kaiten** marketplace and install the plugin. Kaiten Cloud's
sign-in knows Codex by a client identifier, which a plugin's server entry cannot carry: add the server to
`~/.codex/config.toml` with that identifier and sign in, as the
[ChatGPT and Codex page](https://docs.kaiten.sh/docs/mcp-server/chatgpt#codex) of the documentation
says.

**ChatGPT on the web** does not read this repository's marketplace. Add Kaiten as a custom MCP server
with its address, as the [same page](https://docs.kaiten.sh/docs/mcp-server/chatgpt#chatgpt) says; the
sign-in works today.

### Antigravity and Gemini CLI

**Antigravity.** Kaiten Cloud's sign-in does not admit Antigravity yet, so the plugin asks for a service
account token when you turn it on. Create one as
[Connect on Kaiten Cloud](https://docs.kaiten.sh/docs/mcp-server/connect-on-kaiten-cloud#create-a-token-for-the-agent)
says, with the fewest scopes that do the job, then:

```bash
git clone https://github.com/kaitencloud/mcp.git
agy plugin install ./mcp/plugins/kaiten
```

Open `/plugin` in the CLI, or **Customizations** in the app, turn Kaiten on and enter the token.

**Gemini CLI** installs the server, with its sign-in, from the root of this repository. The skills are
not part of it.

```bash
gemini extensions install https://github.com/kaitencloud/mcp
```

Then run `/mcp auth kaiten` in Gemini CLI and sign in.

## What the assistant may change

The server reads and writes. What the assistant may change is decided by Kaiten on every call: by your
role when you signed in, or by the token's scopes. An Administrator's assistant can do what an
Administrator can. The skills read first and make a change only when you ask for it, after saying what
it changes; a token with `read:` scopes only, or the Viewer role, keeps the assistant from writing at
all. [Security and control](https://docs.kaiten.sh/docs/mcp-server/security-and-control) says what an
assistant can do and how to cut it off.

## Privacy

The plugin sends nothing itself. Your assistant sends each tool call, with what it reads or changes, to
Kaiten Cloud at `app.kaiten.sh`, under your sign-in or token; the answers go back to the assistant and
its provider. Kaiten's [privacy policy](https://kaiten.sh/legal/privacy) and
[terms](https://kaiten.sh/legal/terms) apply.

## Support

See [kaiten.sh/legal/support](https://kaiten.sh/legal/support), or open an issue at
[github.com/kaitencloud/mcp](https://github.com/kaitencloud/mcp/issues). The documentation is at
[docs.kaiten.sh/docs/mcp-server](https://docs.kaiten.sh/docs/mcp-server).

## License

Apache License 2.0: see the LICENSE file in this folder. The Kaiten name and logo are not licensed under
it; see the [Kaiten trademark policy](https://github.com/kaitencloud/kaiten/blob/main/TRADEMARKS.md).
