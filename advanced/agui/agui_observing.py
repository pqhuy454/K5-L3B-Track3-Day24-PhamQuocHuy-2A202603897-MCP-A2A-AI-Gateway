"""Bonus 2 - AG-UI: lớp quan sát bọc gateway và trace writer, không sửa `solve_case`.

`ObservingGateway` có cùng interface `call()` / `try_call()` với `ResilientGateway`; mỗi lời
gọi MCP thành TOOL_CALL_START -> ARGS -> END -> RESULT. `TOOL_CALL_RESULT` chỉ mang tóm tắt
(`evidence_ref`, `domain`, `found`, `retries`), KHÔNG mang dữ liệu khách hàng.

`ObservingTrace` vẫn ghi trace như cũ (vào file riêng của demo), rồi đẩy STEP_* và
STATE_DELTA vào hàng đợi.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from typing import Any

from ag_ui.core import (
    StateDeltaEvent,
    StepFinishedEvent,
    StepStartedEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)

from student_agent.resilience import (
    GatewayError,
    ResilientGateway,
    ToolOutcome,
    idempotency_key,
)
from student_agent.trace import TraceWriter


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(9)}"


class Sink:
    """Hàng đợi sự kiện giữa tác vụ điều tra và generator SSE. `None` là tín hiệu kết thúc."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[Any] = asyncio.Queue()

    def put(self, event: Any) -> None:
        self.queue.put_nowait(event)

    def close(self) -> None:
        self.queue.put_nowait(None)


class ObservingGateway:
    def __init__(self, inner: ResilientGateway, sink: Sink) -> None:
        self.inner = inner
        self.sink = sink

    @property
    def stats(self) -> Any:
        return self.inner.stats

    async def list_tools(self) -> list[str]:
        return await self.inner.list_tools()

    def forget_case(self, case_id: str) -> None:
        self.inner.forget_case(case_id)

    def _result(self, call_id: str, summary: dict[str, Any]) -> None:
        self.sink.put(ToolCallResultEvent(
            message_id=new_id("msg"), tool_call_id=call_id,
            content=json.dumps(summary, ensure_ascii=False), role="tool"))

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        call_id = new_id("call")
        self.sink.put(ToolCallStartEvent(tool_call_id=call_id, tool_call_name=tool_name))
        self.sink.put(ToolCallArgsEvent(
            tool_call_id=call_id, delta=json.dumps(arguments, ensure_ascii=False)))
        self.sink.put(ToolCallEndEvent(tool_call_id=call_id))
        retries_before = self.inner.stats.retries
        try:
            evidence = await self.inner.call(tool_name, case_id=case_id, **arguments)
        except GatewayError as exc:
            self._result(call_id, {"ok": False, "error_kind": str(exc.kind),
                                   "retries": self.inner.stats.retries - retries_before})
            raise
        except Exception as exc:
            self._result(call_id, {"ok": False, "error_kind": type(exc).__name__,
                                   "retries": self.inner.stats.retries - retries_before})
            raise
        data = evidence.get("data")
        found = data.get("found", True) if isinstance(data, dict) else None
        self._result(call_id, {"ok": True, "evidence_ref": evidence.get("evidence_ref"),
                               "domain": evidence.get("domain"), "found": found,
                               "retries": self.inner.stats.retries - retries_before})
        return evidence

    async def try_call(self, tool_name: str, *, case_id: str, **arguments: str) -> ToolOutcome:
        key = idempotency_key(case_id, tool_name, arguments)
        try:
            evidence = await self.call(tool_name, case_id=case_id, **arguments)
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, str(exc), key)
        return ToolOutcome(True, evidence, None, None, key)


TIMELINE_KEYS = ("event_type", "actor", "target", "decision_code", "tool_name",
                 "evidence_refs", "occurred_at")


class ObservingTrace:
    """Ghi trace như `TraceWriter`, rồi phát STEP_* và STATE_DELTA (`add /timeline/-`)."""

    def __init__(self, writer: TraceWriter, sink: Sink) -> None:
        self.writer = writer
        self.sink = sink
        self._open: dict[str, str] = {}  # actor -> stepName đang mở

    def emit(self, **kwargs: Any) -> dict[str, Any]:
        event = self.writer.emit(**kwargs)
        self._steps(event)
        entry = {key: event[key] for key in TIMELINE_KEYS if key in event}
        self.sink.put(StateDeltaEvent(delta=[{"op": "add", "path": "/timeline/-",
                                              "value": entry}]))
        return event

    def _steps(self, event: dict[str, Any]) -> None:
        kind = event["event_type"]
        if kind == "task_assigned" and event.get("target"):
            target = event["target"]
            if target in self._open:  # agent nhận việc mới khi việc cũ chưa có handoff
                self.sink.put(StepFinishedEvent(step_name=self._open.pop(target)))
            name = f"{target}:{event.get('decision_code', 'TASK')}"
            self._open[target] = name
            self.sink.put(StepStartedEvent(step_name=name))
        elif kind == "handoff" and event["actor"] in self._open:
            self.sink.put(StepFinishedEvent(step_name=self._open.pop(event["actor"])))

    def close_steps(self) -> None:
        """Đóng mọi step còn mở, để STEP_STARTED nào cũng có STEP_FINISHED khớp tên."""
        for actor in list(self._open):
            self.sink.put(StepFinishedEvent(step_name=self._open.pop(actor)))


def apply_json_patch(state: dict[str, Any], delta: list[Any]) -> dict[str, Any]:
    """Áp dụng tối thiểu JSON Patch (add, replace, remove) lên `state`, như frontend làm."""
    for raw in delta:
        op = raw if isinstance(raw, dict) else raw.model_dump(by_alias=True)
        parts = [p for p in op["path"].split("/") if p != ""]
        target: Any = state
        for part in parts[:-1]:
            target = target[int(part)] if isinstance(target, list) else target[part]
        last = parts[-1]
        if op["op"] in ("add", "replace"):
            if isinstance(target, list):
                if last == "-":
                    target.append(op["value"])
                elif op["op"] == "add":
                    target.insert(int(last), op["value"])
                else:
                    target[int(last)] = op["value"]
            else:
                target[last] = op["value"]
        elif op["op"] == "remove":
            if isinstance(target, list):
                del target[int(last)]
            else:
                del target[last]
        else:
            raise ValueError(f"unsupported patch op {op['op']!r}")
    return state
