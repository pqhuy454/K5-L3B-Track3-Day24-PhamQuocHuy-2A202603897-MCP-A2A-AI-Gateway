"""Test bonus MCP Apps bằng client in-process (không cần server chạy).

Chạy: python -m pytest advanced/mcp_apps -q
Dữ liệu là giả lập trong thư mục tạm, không đọc outputs/ thật.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp import Client

sys.path.insert(0, str(Path(__file__).parent))
import case_review_server as crs  # noqa: E402

CASE = "L3A_MOCK_900"
REF_LINKED = "ev_MOCK_linked0000000000000000000000000000"
REF_LOST = "ev_MOCK_lost000000000000000000000000000000"


def pick(obj, *names):
    """Lấy field theo snake_case hoặc camelCase tuỳ phiên bản SDK."""
    for name in names:
        if isinstance(obj, dict) and name in obj:
            return obj[name]
        if hasattr(obj, name):
            return getattr(obj, name)
    return None


def structured(result):
    return pick(result, "structured_content", "structuredContent")


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    output = {
        "case_id": CASE,
        "assessment": {"primary_issue": "late_delivery_logistics",
                       "case_status": "action_required", "confidence": 0.88},
        "root_cause_analysis": {"responsible_parties": [
            {"party_type": "logistics_provider", "party_id": "carrier_x"}]},
        "evidence_refs": [REF_LINKED, REF_LOST],
        "data_conflicts": [{"field": "delivery_date", "sources": ["order", "shipment"],
                            "selected_source": "shipment",
                            "resolution_code": "SHIPMENT_TRACKING_AUTHORITATIVE"}],
        "financial_resolution": {"currency": "BRL", "recommended_refund_brl": 14.1,
                                 "refund_lines": [{"reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                                                   "amount_brl": 14.1, "entity_id": "order_x"}]},
    }
    (tmp_path / "outputs" / f"{CASE}.json").write_text(json.dumps(output), encoding="utf-8")
    events = [
        {"case_id": CASE, "event_type": "case_received", "actor": "coordinator",
         "occurred_at": "2026-12-11T15:00:00.000000Z"},
        {"case_id": CASE, "event_type": "tool_result_consumed", "actor": "order-agent",
         "tool_name": "get_order", "evidence_refs": [REF_LINKED],
         "occurred_at": "2026-12-11T15:00:01.000000Z"},
        {"case_id": "L3A_MOCK_901", "event_type": "case_received", "actor": "coordinator",
         "occurred_at": "2026-12-11T15:00:02.000000Z"},
    ]
    (tmp_path / "traces" / "trace.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return tmp_path


def run(root: Path, scenario):
    async def go():
        async with Client(crs.build_server(root)) as client:
            return await scenario(client)
    return asyncio.run(go())


async def call_or_error(client, name, arguments):
    """Trả về (result, None) hoặc (None, lỗi) tuỳ SDK báo lỗi bằng is_error hay exception."""
    try:
        result = await client.call_tool(name, arguments)
    except Exception as exc:  # noqa: BLE001 - SDK có thể ném MCPError
        return None, exc
    if pick(result, "is_error", "isError"):
        return None, result
    return result, None


def test_tools_expose_ui_metadata(root):
    async def scenario(client):
        return (await client.list_tools()).tools

    tools = {t.name: t for t in run(root, scenario)}
    assert {"review_case", "flag_case", "list_cases", "list_flagged"} <= set(tools)
    review_meta = pick(tools["review_case"], "meta", "_meta")
    flag_meta = pick(tools["flag_case"], "meta", "_meta")
    assert review_meta["ui"]["resourceUri"] == crs.UI_URI
    assert flag_meta["ui"]["resourceUri"] == crs.UI_URI
    assert flag_meta["ui"]["visibility"] == ["app"]


def test_ui_resource_has_app_mime_type(root):
    async def scenario(client):
        return await client.read_resource(crs.UI_URI)

    content = run(root, scenario).contents[0]
    assert pick(content, "mime_type", "mimeType") == "text/html;profile=mcp-app"
    assert "ui/initialize" in pick(content, "text")


def test_review_case_returns_data_and_flags_unlinked_evidence(root):
    async def scenario(client):
        return await client.call_tool("review_case", {"case_id": CASE})

    data = structured(run(root, scenario))
    assert data["assessment"]["primary_issue"] == "late_delivery_logistics"
    assert data["refund"]["recommended_refund_brl"] == 14.1
    assert data["data_conflicts"][0]["selected_source"] == "shipment"
    by_ref = {r["evidence_ref"]: r for r in data["evidence_refs"]}
    assert by_ref[REF_LINKED]["consumed_by"] == ["order-agent"]
    assert by_ref[REF_LOST]["linked"] is False
    assert "EVIDENCE_NOT_LINKED" in data["review_hints"]
    assert "DATA_CONFLICT" in data["review_hints"]
    assert len(data["timeline"]) == 2  # chỉ trace của case này


@pytest.mark.parametrize("bad", ["../secrets", "..\\secrets", "L3A_MOCK_900/../x", "a b", ""])
def test_path_traversal_is_rejected(root, bad):
    async def scenario(client):
        return await call_or_error(client, "review_case", {"case_id": bad})

    result, error = run(root, scenario)
    assert result is None and error is not None


def test_reason_code_must_match_pattern(root):
    async def scenario(client):
        return await call_or_error(client, "flag_case",
                                   {"case_id": CASE, "reason_code": "bad code"})

    result, error = run(root, scenario)
    assert result is None and error is not None


def test_flag_case_is_idempotent_and_does_not_touch_outputs(root):
    before = (root / "outputs" / f"{CASE}.json").read_bytes()

    async def scenario(client):
        args = {"case_id": CASE, "reason_code": "DATA_CONFLICT_REVIEW"}
        first = structured(await client.call_tool("flag_case", args))
        second = structured(await client.call_tool("flag_case", args))
        flagged = structured(await client.call_tool("list_flagged", {}))
        return first, second, flagged

    first, second, flagged = run(root, scenario)
    assert first["created"] is True
    assert second["created"] is False
    assert flagged["count"] == 1
    lines = (root / "review" / "flags.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert (root / "outputs" / f"{CASE}.json").read_bytes() == before


def test_list_cases(root):
    async def scenario(client):
        return structured(await client.call_tool("list_cases", {}))

    data = run(root, scenario)
    assert data["count"] == 1
    assert data["cases"][0]["case_id"] == CASE
