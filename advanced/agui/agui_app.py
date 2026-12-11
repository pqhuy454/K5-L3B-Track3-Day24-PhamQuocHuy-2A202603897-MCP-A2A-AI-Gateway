"""Bonus 2 - AG-UI: backend SSE chạy `solve_case` của bạn và stream tiến trình lên giao diện.

Chạy (từ thư mục gốc repo, đã activate .venv, mock server đang chạy):
    python advanced/agui/agui_app.py --port 8003
rồi mở http://127.0.0.1:8003
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import re
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

from ag_ui.core import (
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from ag_ui.encoder import EventEncoder
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import agui_chat  # noqa: E402
from agui_observing import ObservingGateway, ObservingTrace, Sink, new_id  # noqa: E402

from student_agent.cases import load_case_set  # noqa: E402
from student_agent.config import Settings  # noqa: E402
from student_agent.contracts import Contracts  # noqa: E402
from student_agent.mcp_gateway import connect_gateway  # noqa: E402
from student_agent.resilience import ResilientGateway  # noqa: E402
from student_agent.trace import TraceWriter  # noqa: E402
from student_agent.workflow import solve_case  # noqa: E402

GatewayFactory = Callable[[], AbstractAsyncContextManager[ResilientGateway]]
CASE_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9_-]{2,63}")


def last_user_text(run_input: RunAgentInput) -> str:
    for message in reversed(run_input.messages):
        if getattr(message, "role", None) != "user":
            continue
        content = getattr(message, "content", "")
        if isinstance(content, str):
            return content
        return " ".join(getattr(part, "text", "") or "" for part in content)
    return ""


class AguiService:
    def __init__(self, root: Path, *, solver: Callable[..., Any] | None = None,
                 gateway_factory: GatewayFactory | None = None,
                 cases: dict[str, dict[str, Any]] | None = None,
                 trace_path: Path | None = None, contracts: Contracts | None = None) -> None:
        self.root = Path(root).resolve()
        self.contracts = contracts or Contracts(self.root / "contracts" / "schemas")
        self.cases = cases if cases is not None else load_case_set(self.root).cases
        self.solver = solver or solve_case
        # Trace của demo ghi ra file riêng, không trộn vào traces/trace.jsonl của bài nộp.
        self.writer = TraceWriter(trace_path or self.root / "traces" / "agui-trace.jsonl",
                                  self.contracts)
        self.gateway_factory = gateway_factory or self._default_factory()
        self.threads: dict[str, dict[str, Any]] = {}

    def _default_factory(self) -> GatewayFactory:
        @asynccontextmanager
        async def factory() -> AsyncIterator[ResilientGateway]:
            settings = Settings.load(self.root)
            async with connect_gateway(settings.mcp_endpoint, settings.team_api_key,
                                       self.contracts) as raw:
                yield ResilientGateway(raw)
        return factory

    # ---- luồng sự kiện ----
    async def events(self, run_input: RunAgentInput) -> AsyncIterator[Any]:
        yield RunStartedEvent(thread_id=run_input.thread_id, run_id=run_input.run_id)
        sink = Sink()
        task = asyncio.create_task(self._execute(run_input, sink))
        try:
            while True:
                event = await sink.queue.get()
                if event is None:
                    break
                yield event
        finally:
            # Người dùng đóng tab giữa chừng: huỷ lần điều tra đang chạy, không để treo nền.
            if not task.done():
                task.cancel()
            with contextlib.suppress(BaseException):
                await task

    async def _execute(self, run_input: RunAgentInput, sink: Sink) -> None:
        try:
            props = getattr(run_input, "forwarded_props", None)
            props = props if isinstance(props, dict) else {}
            text = last_user_text(run_input)
            case_id = props.get("case_id") or props.get("caseId")
            if case_id is None:
                case_id = next((t for t in CASE_TOKEN.findall(text) if t in self.cases), None)
            if case_id is not None:
                await self._investigate(run_input, sink, str(case_id))
            else:
                self._chat(run_input, sink, text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # không để lỗi làm treo stream
            sink.put(RunErrorEvent(message=f"{type(exc).__name__}: {exc}"))
        finally:
            sink.close()

    def _text(self, sink: Sink, text: str) -> None:
        message_id = new_id("msg")
        sink.put(TextMessageStartEvent(message_id=message_id, role="assistant"))
        for line in text.splitlines() or [""]:
            sink.put(TextMessageContentEvent(message_id=message_id, delta=line + "\n"))
        sink.put(TextMessageEndEvent(message_id=message_id))

    def _chat(self, run_input: RunAgentInput, sink: Sink, text: str) -> None:
        known = self.threads.get(run_input.thread_id)
        if known is None:
            sink.put(RunErrorEvent(
                message="Chưa có kết quả điều tra trong thread này. Hãy chạy một case trước."))
            return
        self._text(sink, agui_chat.answer(text, known["output"]))
        sink.put(RunFinishedEvent(thread_id=run_input.thread_id, run_id=run_input.run_id))

    async def _investigate(self, run_input: RunAgentInput, sink: Sink, case_id: str) -> None:
        if case_id not in self.cases:
            sink.put(RunErrorEvent(message=f"case_id không hợp lệ: {case_id!r}"))
            return
        trace = ObservingTrace(self.writer, sink)
        try:
            sink.put(StateSnapshotEvent(snapshot={"status": "running", "case_id": case_id,
                                                  "timeline": [], "output": None}))
            async with self.gateway_factory() as inner:
                gateway = ObservingGateway(inner, sink)
                trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
                try:
                    output = await self.solver(self.cases[case_id], gateway, trace)
                finally:
                    gateway.forget_case(case_id)
            self.contracts.validate_output(output, f"output of {case_id}")
            if output.get("case_id") != case_id:
                raise ValueError("solver returned a mismatched case_id")
            trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            trace.close_steps()
            sink.put(RunErrorEvent(message=f"{type(exc).__name__}: {exc}"))
            return
        trace.close_steps()
        sink.put(StateDeltaEvent(delta=[{"op": "replace", "path": "/output", "value": output},
                                        {"op": "replace", "path": "/status", "value": "done"}]))
        self._text(sink, agui_chat.summary_line(output))
        self.threads[run_input.thread_id] = {"case_id": case_id, "output": output}
        sink.put(RunFinishedEvent(thread_id=run_input.thread_id, run_id=run_input.run_id))


def build_app(root: Path, **kwargs: Any) -> Starlette:
    service = AguiService(root, **kwargs)
    encoder = EventEncoder()

    async def index(_: Request) -> HTMLResponse:
        return HTMLResponse((HERE / "index.html").read_text(encoding="utf-8"))

    async def case_list(_: Request) -> JSONResponse:
        return JSONResponse(sorted(service.cases))

    async def agent(request: Request) -> Any:
        try:
            run_input = RunAgentInput.model_validate(await request.json())
        except Exception as exc:
            return JSONResponse({"error": f"invalid RunAgentInput: {exc}"}, status_code=400)

        async def stream() -> AsyncIterator[str]:
            async for event in service.events(run_input):
                yield encoder.encode(event)

        return StreamingResponse(stream(), media_type=encoder.get_content_type(),
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    app = Starlette(routes=[Route("/", index), Route("/cases", case_list),
                            Route("/agent", agent, methods=["POST"])])
    app.state.service = service
    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="AG-UI demo backend")
    parser.add_argument("--root", default=".", help="repo root (case-set.json, contracts/, .env)")
    parser.add_argument("--port", type=int, default=8003)
    args = parser.parse_args()
    uvicorn.run(build_app(Path(args.root)), host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
