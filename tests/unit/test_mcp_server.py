"""The MCP server, exercised through the SDK's in-memory client."""

import asyncio
import json
import shutil
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from worksthere import mcp_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "examples" / "profiles"
RECEIPTS = ROOT / "tests" / "fixtures" / "receipts"


def call(server, name, arguments):
    async def run():
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(run())


def payload(result):
    if result.structured_content is not None:
        content = result.structured_content
        return content.get("result", content) if isinstance(content, dict) else content
    return json.loads(result.content[0].text)


def server(tmp_path, *, allow_execution=False):
    return mcp_server.build_server(
        allow_execution=allow_execution, compare_builds=True, roots=[ROOT, tmp_path]
    )


def tools_of(server):
    async def run():
        async with Client(server) as client:
            return await client.list_tools()

    return {tool.name: tool for tool in asyncio.run(run()).tools}


def test_tools_are_listed_with_honest_annotations(tmp_path):
    tools = tools_of(server(tmp_path))
    assert set(tools) == {
        "check_project",
        "plan_check",
        "read_log",
        "list_profiles",
        "plan_reproducibility_check",
        "verify_reproducibility",
        "read_reproducibility_result",
    }
    assert tools["plan_reproducibility_check"].annotations.read_only_hint is True
    assert tools["verify_reproducibility"].annotations.read_only_hint is False
    assert tools["verify_reproducibility"].annotations.open_world_hint is True


def test_list_profiles(tmp_path):
    result = payload(call(server(tmp_path), "list_profiles", {}))
    names = {item["name"] for item in result}
    assert {"rust-cargo", "go", "maven", "node-pnpm", "generic"} <= names


def test_plan_runs_nothing_and_returns_a_binding_digest(tmp_path):
    arguments = {"path": str(FIXTURES / "rust-clean"), "skip_tests": True}
    first = payload(call(server(tmp_path), "plan_reproducibility_check", arguments))
    second = payload(call(server(tmp_path), "plan_reproducibility_check", arguments))
    assert first["nothing_executed"] is True
    assert first["profile"] == "rust-cargo"
    assert first["artifacts"] == ["target/release/hello-clean"]
    assert [c["argv"][:2] for c in first["commands"]] == [["cargo", "fetch"], ["cargo", "build"]]
    assert len(first["contract_digest"]) == 64
    assert first["contract_digest"] == second["contract_digest"]
    changed = payload(
        call(server(tmp_path), "plan_reproducibility_check", {**arguments, "vary": "tz"})
    )
    assert changed["contract_digest"] != first["contract_digest"]


def test_execution_is_refused_unless_the_operator_enabled_it(tmp_path):
    result = payload(
        call(
            server(tmp_path),
            "verify_reproducibility",
            {"path": str(FIXTURES / "make-clean"), "contract_digest": "0" * 64},
        )
    )
    assert result["error"] == "execution_disabled"
    assert "--allow-execution" in result["message"]


def test_paths_outside_the_allowed_roots_are_refused(tmp_path):
    outside = tmp_path.parent
    restricted = mcp_server.build_server(roots=[tmp_path], compare_builds=True)
    for tool in ("plan_reproducibility_check", "plan_check", "check_project", "read_log"):
        result = call(restricted, tool, {"path": str(outside)})
        assert result.is_error
        assert "outside the directories" in result.content[0].text


def test_unknown_variation_factor_is_a_tool_error(tmp_path):
    async def run():
        async with Client(server(tmp_path)) as client:
            return await client.call_tool(
                "plan_reproducibility_check",
                {"path": str(FIXTURES / "rust-clean"), "vary": "moon"},
            )

    result = asyncio.run(run())
    assert result.is_error and "unknown variation factor" in result.content[0].text


def test_read_result_exports_a_saved_receipt(tmp_path):
    copy = tmp_path / "receipt.json"
    shutil.copy(RECEIPTS / "rust-drift.json", copy)
    result = payload(
        call(server(tmp_path), "read_reproducibility_result", {"receipt_path": str(copy)})
    )
    assert result["verdict"] == "drift"
    assert result["safe_to_claim_reproducible"] is False
    sarif = payload(
        call(
            server(tmp_path),
            "read_reproducibility_result",
            {"receipt_path": str(copy), "format": "sarif"},
        )
    )
    assert sarif["version"] == "2.1.0"


def test_read_result_rejects_tampered_receipts(tmp_path):
    document = json.loads((RECEIPTS / "rust-drift.json").read_text(encoding="utf-8"))
    document["integrity"]["details"]["experiment"]["classification"] = "reproducible"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(document), encoding="utf-8")

    async def run():
        async with Client(server(tmp_path)) as client:
            return await client.call_tool("read_reproducibility_result", {"receipt_path": str(bad)})

    result = asyncio.run(run())
    assert result.is_error and "integrity" in result.content[0].text


def test_verify_requires_the_digest_the_plan_returned(tmp_path, monkeypatch):
    from worksthere import cli

    def refuse(*args, **kwargs):
        raise ValueError(
            "Approval does not match the current operation; generate and review a fresh plan."
        )

    monkeypatch.setattr(cli, "experiment_repository", refuse)

    async def run():
        async with Client(server(tmp_path, allow_execution=True)) as client:
            return await client.call_tool(
                "verify_reproducibility",
                {"path": str(FIXTURES / "make-clean"), "contract_digest": "f" * 64},
            )

    result = asyncio.run(run())
    assert result.is_error and "Approval does not match" in result.content[0].text
