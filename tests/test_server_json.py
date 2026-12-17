# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""server.json, the MCP Registry's entry, describes the release pyproject.toml makes."""

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_server_json_names_the_release_and_the_readme_claims_it():
    server = json.loads((ROOT / "server.json").read_text())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert server["version"] == project["version"]
    assert [p["version"] for p in server["packages"]] == [project["version"]]
    assert [p["identifier"] for p in server["packages"]] == [project["name"]]
    # The registry checks the package's PyPI description, the README, for this line.
    assert f"mcp-name: {server['name']}" in (ROOT / project["readme"]).read_text()
