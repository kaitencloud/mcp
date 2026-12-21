# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""The Kaiten plugin in plugins/kaiten, and the files that install it from this repository.

Each client reads its own manifest and its own MCP server file, so the same facts are written several
times: these tests keep them in step, check every skill against the tools the hosted server offers, and
hold the folder to the rules of Claude's plugin directory that a test can check.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from fastmcp import Client

from kaiten_mcp.server import build

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "kaiten"
SKILLS = sorted(path.parent for path in (PLUGIN / "skills").glob("*/SKILL.md"))


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


CLAUDE = load(PLUGIN / ".claude-plugin" / "plugin.json")
PORTABLE = load(PLUGIN / "plugin.json")  # Agent Plugins: ChatGPT and Codex
OPENAI = PORTABLE["extensions"]["com.openai"]["interface"]
REVIEW = PORTABLE["extensions"]["com.openai"]["review"]
ANTIGRAVITY = load(PLUGIN / ".antigravity-plugin" / "plugin.json")
GEMINI = load(ROOT / "gemini-extension.json")
MANIFESTS = {"claude": CLAUDE, "portable": PORTABLE, "antigravity": ANTIGRAVITY, "gemini": GEMINI}
CLAUDE_MARKETPLACE = load(ROOT / ".claude-plugin" / "marketplace.json")
CODEX_MARKETPLACE = load(ROOT / ".agents" / "plugins" / "marketplace.json")
REMOTE = load(ROOT / "server.json")["remotes"][0]
# Words that would present the plugin as a vendor's own, or as something other than Kaiten.
BORROWED = {"mcp", "plugin", "claude", "anthropic", "chatgpt", "openai", "gemini"}


def test_every_manifest_names_the_same_plugin_version_and_description():
    for client, manifest in MANIFESTS.items():
        assert manifest["name"] == "kaiten", client
        assert manifest["version"] == CLAUDE["version"], client
        assert manifest["description"] == CLAUDE["description"], client
    assert re.fullmatch(r"\d+\.\d+\.\d+", CLAUDE["version"])
    for marketplace in (CLAUDE_MARKETPLACE, CODEX_MARKETPLACE):
        [entry] = marketplace["plugins"]
        assert entry["name"] == "kaiten"
    assert CLAUDE_MARKETPLACE["plugins"][0]["description"] == CLAUDE["description"]


def test_the_plugin_is_shown_as_kaiten_and_named_after_no_one_else():
    shown = [
        CLAUDE["displayName"],
        ANTIGRAVITY["displayName"],
        OPENAI["displayName"],
        OPENAI["developerName"],
        CODEX_MARKETPLACE["interface"]["displayName"],
    ]
    assert set(shown) == {"Kaiten"}
    names = [m["name"] for m in MANIFESTS.values()]
    names += [CLAUDE_MARKETPLACE["name"], CODEX_MARKETPLACE["name"], *(s.name for s in SKILLS)]
    for name in names:
        words = set(re.split(r"[^a-z]+", name.lower()))
        assert not words & BORROWED, name


def test_the_listing_text_fits_the_directories_limits():
    assert len(OPENAI["displayName"]) <= 30
    assert len(OPENAI["shortDescription"]) <= 30
    assert len(OPENAI["longDescription"]) <= 4000
    assert 1 <= len(OPENAI["capabilities"]) <= 20
    assert all(len(capability) <= 120 for capability in OPENAI["capabilities"])
    assert len(set(OPENAI["defaultPrompt"])) == len(OPENAI["defaultPrompt"])
    assert OPENAI["defaultPrompt"] == ANTIGRAVITY["suggestedPrompts"]
    assert 1 <= len(OPENAI["defaultPrompt"]) <= 3
    assert all(len(prompt) <= 128 for prompt in OPENAI["defaultPrompt"])
    links = {
        CLAUDE["supportUrl"]: OPENAI["supportURL"],
        CLAUDE["privacyPolicyUrl"]: OPENAI["privacyPolicyURL"],
        CLAUDE["termsOfServiceUrl"]: OPENAI["termsOfServiceURL"],
    }
    assert all(a == b and a.startswith("https://") for a, b in links.items())


def test_both_marketplaces_point_at_the_plugin_folder():
    assert CLAUDE_MARKETPLACE["plugins"][0]["source"] == "./plugins/kaiten"
    local = {"source": "local", "path": "./plugins/kaiten"}
    assert CODEX_MARKETPLACE["plugins"][0]["source"] == local
    assert (ROOT / "plugins" / "kaiten" / ".claude-plugin" / "plugin.json").is_file()


def test_every_server_entry_is_the_hosted_server_of_server_json():
    assert REMOTE["type"] == "streamable-http"
    claude = load(PLUGIN / ".mcp.json")["mcpServers"]
    portable = load(PLUGIN / "mcp.json")["mcpServers"]
    antigravity = load(PLUGIN / "mcp_config.json")["mcpServers"]
    gemini = GEMINI["mcpServers"]
    for servers in (claude, portable, antigravity, gemini):
        assert list(servers) == ["kaiten"]
    assert claude["kaiten"] == {"type": "http", "url": REMOTE["url"]}
    # OpenAI's directory reads how the server signs people in from the portable entry itself.
    assert set(portable["kaiten"]) == {"type", "url", "extensions"}
    assert portable["kaiten"]["type"] == "streamable-http"
    assert portable["kaiten"]["url"] == REMOTE["url"]
    assert antigravity["kaiten"]["serverUrl"] == REMOTE["url"]
    assert gemini["kaiten"]["httpUrl"] == REMOTE["url"]


def test_the_portable_entry_says_how_the_hosted_server_signs_people_in():
    # The hosted server has no dynamic client registration: a client is known by its metadata document.
    extensions = load(PLUGIN / "mcp.json")["mcpServers"]["kaiten"]["extensions"]
    assert list(extensions) == ["com.openai"]
    auth = extensions["com.openai"]["auth"]
    assert set(auth) == {"type", "authorizationUrl", "tokenUrl", "client"}
    assert auth["type"] == "oauth" and auth["client"] == {"mode": "cimd"}
    authorize, token = auth["authorizationUrl"], auth["tokenUrl"]
    assert authorize.startswith("https://") and token.startswith("https://")
    assert authorize.split("/")[2] == token.split("/")[2]


def test_no_file_holds_a_credential():
    # Antigravity asks for the token when the plugin is turned on; the file names the variable only.
    server = load(PLUGIN / "mcp_config.json")["mcpServers"]["kaiten"]
    assert server["headers"] == {"Authorization": "Bearer ${KAITEN_API_TOKEN}"}
    assert [v["name"] for v in server["variables"]] == ["KAITEN_API_TOKEN"]
    for path in [*PLUGIN.rglob("*"), ROOT / "gemini-extension.json"]:
        if path.is_file() and path.suffix in {".json", ".md"}:
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"ksh_[A-Za-z0-9]{6,}", text), path
            assert not re.search(r"client_?secret", text, re.IGNORECASE), path


@pytest.mark.parametrize("skill", SKILLS, ids=lambda path: path.name)
def test_every_skill_has_the_front_matter_its_clients_read(skill: Path):
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "no front matter"
    front = yaml.safe_load(match.group(1))
    assert set(front) == {"name", "description"}
    assert front["name"] == skill.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", front["name"]) and len(front["name"]) <= 64
    assert isinstance(front["description"], str) and 1 <= len(front["description"]) <= 1024


async def test_every_tool_a_skill_names_is_offered_by_the_hosted_server():
    async with Client(build(hosted=True, writes=True)) as client:
        offered = {tool.name for tool in await client.list_tools()}
    named = set()
    for path in [*(skill / "SKILL.md" for skill in SKILLS), PLUGIN / "README.md"]:
        found = set(re.findall(r"\bkaiten_[a-z_]+\b", path.read_text(encoding="utf-8")))
        assert found <= offered, f"{path.relative_to(ROOT)} names {sorted(found - offered)}"
        named |= found
    assert len(SKILLS) == 7 and len(named) > 15


async def test_the_review_cases_are_complete_and_name_tools_the_hosted_server_offers():
    # OpenAI's first review of a plugin with a server takes exactly five positive and three negative cases.
    positive, negative = REVIEW["test_cases"]["positive"], REVIEW["test_cases"]["negative"]
    assert len(positive) == 5 and len(negative) == 3
    async with Client(build(hosted=True, writes=True)) as client:
        offered = {tool.name for tool in await client.list_tools()}
    for case in positive:
        assert set(case) == {"description", "prompt", "tools_triggered", "expected_behavior"}
        assert all(case.values())
        assert set(re.split(r",\s*", case["tools_triggered"])) <= offered, case["description"]
    for case in negative:
        assert set(case) == {"description", "prompt", "expected_behavior"} and all(case.values())
    for case in [*positive, *negative]:
        named = set(re.findall(r"\bkaiten_[a-z_]+\b", case["expected_behavior"]))
        assert named <= offered, case["description"]
    prompts = [case["prompt"] for case in [*positive, *negative]]
    assert len(set(prompts)) == len(prompts)
    # The plugin sells nothing, and no reviewer's access is written in a public file.
    assert REVIEW["commerce"] is False and REVIEW["commerce_description"]
    assert not {"test_credentials", "reviewer_instructions"} & set(REVIEW)


def words_outside_code(markdown: str) -> int:
    prose = re.sub(r"```.*?```", "", markdown, flags=re.DOTALL)
    return len(re.findall(r"[A-Za-z][\w'-]*", prose))


def test_the_folder_keeps_to_the_claude_directory_rules():
    assert words_outside_code((PLUGIN / "README.md").read_text(encoding="utf-8")) >= 40
    assert (PLUGIN / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()
    entries = list(PLUGIN.rglob("*"))
    assert len(entries) <= 512
    for path in entries:
        relative = path.relative_to(PLUGIN)
        assert not path.is_symlink(), relative
        assert re.fullmatch(r"[A-Za-z0-9._-]+", path.name), relative
        assert path.name not in {".DS_Store", "Thumbs.db", "desktop.ini", "__MACOSX"}, relative
        if path.is_file():
            assert path.suffix in {".json", ".md", ".png"} or path.name == "LICENSE", relative
            limit = 5 * 1024 * 1024 if path.suffix == ".png" else 256 * 1024
            assert path.stat().st_size < limit, relative


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR", path
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def test_every_icon_is_a_bundled_square_png():
    icons = {
        CLAUDE["icon"],
        OPENAI["logo"],
        OPENAI["composerIcon"],
        ANTIGRAVITY["logo"],
        "assets/icon.png",  # Agent Plugins finds the icon by this name
    }
    for icon in icons:
        width, height = png_size(PLUGIN / icon)
        assert width == height >= 128, icon
