"""Test bonus AG-UI: thứ tự sự kiện, áp dụng STATE_DELTA, chat theo thread, RUN_ERROR.

Chạy: python -m pytest advanced/agui -q
Không cần server: dùng nguồn bằng chứng giả và solver giả. Không đọc outputs/ hay mock-data/.
"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder

sys.path.insert(0, str(Path(__file__).parent))
import agui_app  # noqa: E402
from agui_observing import apply_json_patch  # noqa: E402

from student_agent.contracts import Contracts  # noqa: E402
from student_agent.fallback import insufficient_evidence_output  # noqa: E402
from student_agent.resilience import ResilientGateway  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CASE = "L3A_MOCK_900"
CASES = {CASE: {"case_id": CASE, "customer_message": "synthetic", "referenced_order_ids": ["o1"]}}
REQUIRED = {"case_received", "task_assigned", "handoff", "verification_completed",
            "case_finalized"}


class FakeSource:
    def __init__(self, fail_first: bool = False) -> None:
        self.calls = 0
        self.fail_first = fail_first

    async def list_tools(self) -> list[str]:
        return ["get_order"]

    async def call(self, tool_name, *, case_id, **arguments):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise TimeoutError("injected timeout")
        return {"evidence_ref": f"ev_MOCK_fake{'x' * 16}{self.calls:04d}", "domain": "order",
                "data": {"order_id": arguments.get("order_id"), "customer_secret": "SECRET"}}


async def no_sleep(_: float) -> None:
    return None


def factory_for(source: FakeSource):
    @asynccontextmanager
    async def factory():
        yield ResilientGateway(source, sleep=no_sleep)
    return factory


async def stub_solver(case, gateway, trace):
    cid = case["case_id"]
    trace.emit(case_id=cid, event_type="task_assigned", actor="coordinator",
               target="order-agent", decision_code="LOOKUP_ORDER")
    outcome = await gateway.try_call("get_order", case_id=cid, order_id="o1")
    assert outcome.ok
    trace.emit(case_id=cid, event_type="tool_result_consumed", actor="order-agent",
               tool_name="get_order", evidence_refs=[outcome.evidence["evidence_ref"]])
    trace.emit(case_id=cid, event_type="handoff", actor="order-agent", target="coordinator",
               decision_code="ORDER_FOUND")
    trace.emit(case_id=cid, event_type="task_assigned", actor="coordinator",
               target="policy-agent", decision_code="LOOKUP_POLICY")  # không có handoff
    trace.emit(case_id=cid, event_type="verification_completed", actor="verifier",
               decision_code="PASS")
    return insufficient_evidence_output(cid, reason="TEST")


async def boom_solver(case, gateway, trace):
    raise NotImplementedError("Implement the L3A multi-agent workflow in solve_case()")


def make_service(tmp_path: Path, solver, source: FakeSource | None = None):
    return agui_app.AguiService(
        ROOT, solver=solver, gateway_factory=factory_for(source or FakeSource()), cases=CASES,
        trace_path=tmp_path / "agui-trace.jsonl",
        contracts=Contracts(ROOT / "contracts" / "schemas"))


def run_input(thread: str, content: str, props: dict | None = None) -> RunAgentInput:
    return RunAgentInput.model_validate({
        "threadId": thread, "runId": f"run_{abs(hash(content)) % 10**6}",
        "messages": [{"id": "m1", "role": "user", "content": content}],
        "state": {}, "tools": [], "context": [], "forwardedProps": props or {}})


def collect(service, ri) -> list:
    async def go():
        return [event async for event in service.events(ri)]
    return asyncio.run(go())


def kinds(events) -> list[str]:
    return [e.type.value for e in events]


def check_order(events) -> None:
    types = kinds(events)
    assert types[0] == "RUN_STARTED"
    assert types[-1] in ("RUN_FINISHED", "RUN_ERROR")
    assert sum(t in ("RUN_FINISHED", "RUN_ERROR") for t in types) == 1  # không gửi gì sau đó
    # TEXT_MESSAGE: START -> CONTENT+ -> END, cùng messageId
    open_messages: set[str] = set()
    for e in events:
        if e.type.value == "TEXT_MESSAGE_START":
            open_messages.add(e.message_id)
        elif e.type.value == "TEXT_MESSAGE_CONTENT":
            assert e.message_id in open_messages
        elif e.type.value == "TEXT_MESSAGE_END":
            assert e.message_id in open_messages
            open_messages.remove(e.message_id)
    assert not open_messages
    # Mỗi toolCallId có đủ START, ARGS, END, RESULT theo thứ tự
    per_call: dict[str, list[str]] = {}
    for e in events:
        if e.type.value.startswith("TOOL_CALL_"):
            per_call.setdefault(e.tool_call_id, []).append(e.type.value)
    for seq in per_call.values():
        assert seq == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
    # STEP_STARTED và STEP_FINISHED khớp stepName
    started = [e.step_name for e in events if e.type.value == "STEP_STARTED"]
    finished = [e.step_name for e in events if e.type.value == "STEP_FINISHED"]
    assert sorted(started) == sorted(finished)


def test_investigation_follows_event_order_rules(tmp_path):
    events = collect(make_service(tmp_path, stub_solver), run_input("t1", CASE, {"case_id": CASE}))
    check_order(events)
    assert kinds(events)[-1] == "RUN_FINISHED", getattr(events[-1], "message", None)
    assert "TOOL_CALL_RESULT" in kinds(events) and "STEP_STARTED" in kinds(events)


def test_state_replay_reaches_done_with_required_events(tmp_path):
    events = collect(make_service(tmp_path, stub_solver), run_input("t1", CASE, {"case_id": CASE}))
    state: dict = {}
    for e in events:
        if e.type.value == "STATE_SNAPSHOT":
            state = json.loads(json.dumps(e.snapshot))
        elif e.type.value == "STATE_DELTA":
            apply_json_patch(state, e.delta)
    assert state["status"] == "done"
    assert state["output"]["case_id"] == CASE
    assert REQUIRED <= {entry["event_type"] for entry in state["timeline"]}


def test_tool_result_carries_summary_only(tmp_path):
    events = collect(make_service(tmp_path, stub_solver), run_input("t1", CASE, {"case_id": CASE}))
    results = [json.loads(e.content) for e in events if e.type.value == "TOOL_CALL_RESULT"]
    assert results and results[0]["evidence_ref"].startswith("ev_MOCK_")
    assert set(results[0]) == {"ok", "evidence_ref", "domain", "found", "retries"}
    encoded = "".join(EventEncoder().encode(e) for e in events)
    assert "SECRET" not in encoded  # dữ liệu khách hàng không ra frontend


def test_retry_is_visible_and_run_still_finishes(tmp_path):
    service = make_service(tmp_path, stub_solver, FakeSource(fail_first=True))
    events = collect(service, run_input("t1", CASE, {"case_id": CASE}))
    check_order(events)
    result = json.loads(next(e.content for e in events if e.type.value == "TOOL_CALL_RESULT"))
    assert result["ok"] is True and result["retries"] >= 1
    assert kinds(events)[-1] == "RUN_FINISHED"


def test_follow_up_is_answered_from_existing_output(tmp_path):
    service = make_service(tmp_path, stub_solver)
    collect(service, run_input("t1", CASE, {"case_id": CASE}))
    events = collect(service, run_input("t1", "Hoàn bao nhiêu?"))
    check_order(events)
    answer = "".join(e.delta for e in events if e.type.value == "TEXT_MESSAGE_CONTENT")
    assert "0.00" in answer and "BRL" in answer
    assert kinds(events).count("TOOL_CALL_START") == 0  # không gọi lại MCP


def test_follow_up_without_investigation_is_run_error(tmp_path):
    events = collect(make_service(tmp_path, stub_solver), run_input("fresh", "Hoàn bao nhiêu?"))
    assert kinds(events) == ["RUN_STARTED", "RUN_ERROR"]


@pytest.mark.parametrize("solver", [boom_solver])
def test_solver_exception_becomes_run_error(tmp_path, solver):
    events = collect(make_service(tmp_path, solver), run_input("t1", CASE, {"case_id": CASE}))
    assert kinds(events)[-1] == "RUN_ERROR"
    assert "NotImplementedError" in events[-1].message
    check_order(events)


def test_unknown_case_is_rejected(tmp_path):
    events = collect(make_service(tmp_path, stub_solver),
                     run_input("t1", "x", {"case_id": "../secrets"}))
    assert kinds(events) == ["RUN_STARTED", "RUN_ERROR"]


def test_demo_trace_goes_to_its_own_file(tmp_path):
    collect(make_service(tmp_path, stub_solver), run_input("t1", CASE, {"case_id": CASE}))
    lines = (tmp_path / "agui-trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines and all(json.loads(line)["case_id"] == CASE for line in lines)
