"""Bonus 1 - MCP Apps: server `case-review` để người vận hành duyệt kết quả của agent.

Server chỉ ĐỌC `outputs/` và `traces/trace.jsonl`. Nó không gọi Evidence Gateway và không
tạo hay sửa `ev_...`. Việc đánh dấu case ghi vào `review/flags.jsonl`, không sửa `outputs/`.

Chạy (từ thư mục gốc repo, đã activate .venv):
    python advanced/mcp_apps/case_review_server.py            # stdio
    python advanced/mcp_apps/case_review_server.py --http 8002  # Streamable HTTP
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer

from student_agent.cases import CASE_ID_PATTERN

UI_URI = "ui://case-review/review.html"
REASON_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
HTML_PATH = Path(__file__).with_name("review.html")

LOW_CONFIDENCE = 0.7
HIGH_REFUND_BRL = 100.0


def _check_case_id(case_id: str) -> str:
    if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
        raise ValueError("invalid case_id")
    return case_id


def _check_reason(reason_code: str) -> str:
    if not isinstance(reason_code, str) or not REASON_PATTERN.fullmatch(reason_code):
        raise ValueError("invalid reason_code: expected ^[A-Z][A-Z0-9_]{2,79}$")
    return reason_code


class CaseStore:
    """Đọc output và trace của một repo; ghi cờ duyệt vào `review/flags.jsonl`."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.outputs = self.root / "outputs"
        self.trace_file = self.root / "traces" / "trace.jsonl"
        self.flags_file = self.root / "review" / "flags.jsonl"

    def output_path(self, case_id: str) -> Path:
        _check_case_id(case_id)
        path = (self.outputs / f"{case_id}.json").resolve()
        if path.parent != self.outputs.resolve():  # chặn path traversal lần thứ hai
            raise ValueError("invalid case_id")
        return path

    def load_output(self, case_id: str) -> dict[str, Any]:
        path = self.output_path(case_id)
        if not path.is_file():
            raise ValueError(f"no output for case {case_id}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"output of {case_id} is not a JSON object")
        return data

    def trace_events(self, case_id: str) -> list[dict[str, Any]]:
        _check_case_id(case_id)
        if not self.trace_file.is_file():
            return []
        events = []
        for line in self.trace_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("case_id") == case_id:
                events.append(event)
        return events

    def flags(self) -> list[dict[str, Any]]:
        if not self.flags_file.is_file():
            return []
        rows = []
        for line in self.flags_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def add_flag(self, case_id: str, reason_code: str) -> bool:
        """Trả về True nếu tạo dòng mới, False nếu cặp (case_id, reason_code) đã có."""
        self.load_output(case_id)  # case phải có output
        if any(f["case_id"] == case_id and f["reason_code"] == reason_code for f in self.flags()):
            return False
        self.flags_file.parent.mkdir(parents=True, exist_ok=True)
        with self.flags_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"case_id": case_id, "reason_code": reason_code},
                                    ensure_ascii=False) + "\n")
        return True


def link_evidence(output: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mỗi evidence_ref ghi rõ agent nào đã `tool_result_consumed` nó, hoặc không liên kết."""
    consumers: dict[str, list[str]] = {}
    for event in events:
        if event.get("event_type") != "tool_result_consumed":
            continue
        for ref in event.get("evidence_refs") or []:
            actor = event.get("actor", "?")
            if actor not in consumers.setdefault(ref, []):
                consumers[ref].append(actor)
    rows = []
    for ref in output.get("evidence_refs", []):
        actors = consumers.get(ref, [])
        rows.append({"evidence_ref": ref, "consumed_by": actors, "linked": bool(actors)})
    return rows


def review_hints(output: dict[str, Any], evidence: list[dict[str, Any]]) -> list[str]:
    """Gợi ý khi nào nên để con người duyệt: confidence, số tiền, data_conflicts, ref lạc."""
    hints = []
    if output["assessment"]["confidence"] < LOW_CONFIDENCE:
        hints.append("LOW_CONFIDENCE")
    if output["financial_resolution"]["recommended_refund_brl"] >= HIGH_REFUND_BRL:
        hints.append("HIGH_REFUND")
    if output.get("data_conflicts"):
        hints.append("DATA_CONFLICT")
    if any(not row["linked"] for row in evidence):
        hints.append("EVIDENCE_NOT_LINKED")
    return hints


def build_review(store: CaseStore, case_id: str) -> dict[str, Any]:
    output = store.load_output(case_id)
    events = store.trace_events(case_id)
    evidence = link_evidence(output, events)
    timeline = [
        {key: event[key] for key in
         ("actor", "event_type", "decision_code", "occurred_at", "target", "tool_name")
         if key in event}
        for event in events
    ]
    flagged = [f["reason_code"] for f in store.flags() if f["case_id"] == case_id]
    return {
        "case_id": case_id,
        "assessment": output["assessment"],
        "refund": {
            "currency": output["financial_resolution"]["currency"],
            "recommended_refund_brl": output["financial_resolution"]["recommended_refund_brl"],
            "refund_lines": output["financial_resolution"]["refund_lines"],
        },
        "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
        "data_conflicts": output.get("data_conflicts", []),
        "timeline": timeline,
        "evidence_refs": evidence,
        "review_hints": review_hints(output, evidence),
        "flagged_reasons": flagged,
    }


def build_server(root: Path) -> MCPServer:
    store = CaseStore(root)
    apps = Apps()

    @apps.tool(resource_uri=UI_URI, description="Review one case: assessment, refund, parties, "
               "data conflicts, trace timeline and evidence-ref linkage.")
    def review_case(case_id: str) -> dict[str, Any]:
        return build_review(store, case_id)

    @apps.tool(resource_uri=UI_URI, visibility=["app"],
               description="Flag a case for human follow-up. Writes review/flags.jsonl only.")
    def flag_case(case_id: str, reason_code: str) -> dict[str, Any]:
        _check_case_id(case_id)
        _check_reason(reason_code)
        created = store.add_flag(case_id, reason_code)
        return {"case_id": case_id, "reason_code": reason_code, "created": created}

    apps.add_html_resource(UI_URI, HTML_PATH.read_text(encoding="utf-8"),
                           title="Case review", prefers_border=True)

    server = MCPServer("case-review", extensions=[apps],
                       instructions="Read-only review of agent outputs. Never calls the "
                       "Evidence Gateway.")

    @server.tool(description="List the cases that have an output, with issue and confidence.")
    def list_cases() -> dict[str, Any]:
        rows = []
        if store.outputs.is_dir():
            for path in sorted(store.outputs.glob("*.json")):
                if not CASE_ID_PATTERN.fullmatch(path.stem):
                    continue
                out = store.load_output(path.stem)
                rows.append({"case_id": path.stem,
                             "primary_issue": out["assessment"]["primary_issue"],
                             "confidence": out["assessment"]["confidence"],
                             "recommended_refund_brl":
                                 out["financial_resolution"]["recommended_refund_brl"]})
        return {"count": len(rows), "cases": rows}

    @server.tool(description="List the cases a reviewer flagged.")
    def list_flagged() -> dict[str, Any]:
        rows = store.flags()
        return {"count": len(rows), "flags": rows}

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP Apps case-review server")
    parser.add_argument("--root", default=".", help="repo root containing outputs/ and traces/")
    parser.add_argument("--http", type=int, default=0, help="serve Streamable HTTP on this port")
    args = parser.parse_args()
    server = build_server(Path(args.root))
    if args.http:
        import uvicorn
        from starlette.middleware.cors import CORSMiddleware

        # Như Evidence Gateway: stateless + JSON. CORS cho host chạy trong trình duyệt
        # (basic-host của ext-apps ở http://localhost:8080).
        app = server.streamable_http_app(stateless_http=True, json_response=True)
        app = CORSMiddleware(app, allow_origins=["http://localhost:8080", "http://127.0.0.1:8080"],
                             allow_methods=["*"], allow_headers=["*"],
                             expose_headers=["mcp-session-id"])
        uvicorn.run(app, host="127.0.0.1", port=args.http, log_level="info")
    else:
        server.run()


if __name__ == "__main__":
    main()
