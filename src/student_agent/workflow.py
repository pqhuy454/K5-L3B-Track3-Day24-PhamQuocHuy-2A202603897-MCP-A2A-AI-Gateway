"""L3A multi-agent workflow: coordinator + specialist agents + verifier.

Every fact comes from MCP evidence (gateway). Rules follow the business policies returned
by ``get_policy`` (refund, late_delivery, refund_sla, payments, data_sources). Missing or
unreachable evidence degrades the conclusion instead of guessing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .resilience import ResilientGateway
from .trace import TraceWriter

SCHEMA_VERSION = "day24-l3a-output-v2"
TOL = 0.005
CONF_CLEAR = 0.92
CONF_CONFLICT = 0.88
CONF_WEAK = 0.3
MAX_WEAK_CONF = 0.4


# ---------------------------------------------------------------- helpers

def money(value: float) -> float:
    return round(value + 1e-9, 2)


def parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)


def party(party_type: str, party_id: str | None = None) -> dict[str, Any]:
    return {"party_type": party_type, "party_id": party_id}


def uniq(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v for v in values if v))


def read_claim(message: str) -> str:
    """Rule-based reading of the customer's wording. The claim is a hint, never a fact."""
    m = message.lower()
    if "haven't received my refund" in m or "where is the refund" in m:
        return "refund_status"
    if "never received" in m:
        return "not_received"
    payment_words = (
        "twice", "same charge", "more than one charge", "more than the price",
        "does not match", "payment of my order",
    )
    if any(word in m for word in payment_words):
        return "payment"
    if any(word in m for word in ("late", "promised date", "shipping")):
        return "delivery"
    if "out of stock" in m or "unavailable" in m:
        return "unavailable"
    if "cancel" in m:
        return "canceled"
    return "unknown"


# ---------------------------------------------------------------- state

@dataclass
class Finding:
    issue: str
    status: str
    confidence: float
    cause: str
    parties: list[dict[str, Any]]
    lines: list[dict[str, Any]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    payment_refs: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def refund(self) -> float:
        return money(sum(line["amount_brl"] for line in self.lines))


@dataclass
class Ctx:
    case: dict[str, Any]
    gateway: ResilientGateway
    trace: TraceWriter
    order_id: str | None = None
    refs: list[str] = field(default_factory=list)
    consumed: set[str] = field(default_factory=set)
    items: list[dict[str, Any]] = field(default_factory=list)
    shipment_ids: list[str] = field(default_factory=list)

    @property
    def cid(self) -> str:
        return self.case["case_id"]

    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.cid, event_type="task_assigned", actor="coordinator",
                        target=agent, decision_code=code)

    def handoff(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.cid, event_type="handoff", actor=agent,
                        target="coordinator", decision_code=code)

    async def fetch(self, agent: str, tool: str, **args: str) -> dict[str, Any] | None:
        """Call one MCP tool for ``agent``; None when the source stays unreachable."""
        outcome = await self.gateway.try_call(tool, case_id=self.cid, **args)
        if not outcome.ok or outcome.evidence is None:
            return None
        ref = outcome.evidence["evidence_ref"]
        self.trace.emit(case_id=self.cid, event_type="tool_result_consumed", actor=agent,
                        tool_name=tool, evidence_refs=[ref])
        if ref not in self.refs:
            self.refs.append(ref)
        self.consumed.add(ref)
        return outcome.evidence["data"]


def weak(cause: str, status: str = "needs_investigation") -> Finding:
    return Finding("insufficient_evidence", status, CONF_WEAK, cause, [party("unknown")],
                   actions=["ESCALATE_FOR_MANUAL_REVIEW"])


# ---------------------------------------------------------------- specialist agents

async def policy_agent(ctx: Ctx, topic: str) -> dict[str, Any] | None:
    ctx.assign("policy-agent", f"LOOKUP_POLICY_{topic.upper()}")
    data = await ctx.fetch("policy-agent", "get_policy", topic=topic)
    ctx.handoff("policy-agent", "POLICY_APPLIED" if data else "POLICY_UNAVAILABLE")
    return data


async def order_agent(ctx: Ctx, oid: str) -> dict[str, Any] | None:
    ctx.assign("order-agent", "LOOKUP_ORDER")
    data = await ctx.fetch("order-agent", "get_order", order_id=oid)
    if data is None:
        ctx.handoff("order-agent", "ORDER_TOOL_UNAVAILABLE")
    else:
        ctx.handoff("order-agent", "ORDER_FOUND" if data.get("found", True) else "ORDER_NOT_FOUND")
    return data


async def items_agent(ctx: Ctx, oid: str) -> list[dict[str, Any]] | None:
    ctx.assign("order-agent", "LOOKUP_ITEMS")
    data = await ctx.fetch("order-agent", "get_order_items", order_id=oid)
    if data is None:
        ctx.handoff("order-agent", "ITEMS_TOOL_UNAVAILABLE")
        return None
    ctx.items = list(data.get("items") or [])
    ctx.handoff("order-agent", "ITEMS_FOUND" if ctx.items else "NO_ITEMS")
    return ctx.items


def captured_of(pay: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in (pay.get("payments") or []) if p.get("status") == "captured"]


async def refund_agent(ctx: Ctx, oid: str) -> Finding | None:
    """Refund status question. None means: no refund record, keep investigating."""
    ctx.assign("refund-agent", "CHECK_REFUNDS")
    data = await ctx.fetch("refund-agent", "get_refunds", order_id=oid)
    if data is None:
        ctx.handoff("refund-agent", "REFUND_TOOL_UNAVAILABLE")
        return weak("REFUND_SOURCE_UNAVAILABLE")
    refunds = data.get("refunds") or []
    if not refunds:
        ctx.handoff("refund-agent", "NO_REFUND_RECORD")
        return None
    refund = max(refunds, key=lambda r: r.get("requested_at") or "")
    await policy_agent(ctx, "refund_sla")
    pay_refs = [refund["payment_reference"]] if refund.get("payment_reference") else []
    status = refund.get("status")
    if status == "failed":
        ctx.handoff("refund-agent", "REFUND_FAILED")
        return Finding(
            "refund_failed", "action_required", CONF_CLEAR, "REFUND_FAILED_BY_PROVIDER",
            [party("payment_provider")],
            lines=[{"reason_code": "REFUND_REISSUE", "amount_brl": money(refund["amount"]),
                    "entity_id": refund["refund_id"]}],
            actions=["REISSUE_FULL_REFUND"], payment_refs=pay_refs)
    if status == "pending":
        received = parse_ts(ctx.case.get("received_at"))
        expected = parse_ts(refund.get("expected_by"))
        within = received is not None and expected is not None and received <= expected
        ctx.handoff("refund-agent", "REFUND_PENDING_IN_SLA" if within else "REFUND_PENDING_PAST_SLA")
        if within:
            return Finding("refund_pending", "no_action", CONF_CLEAR, "REFUND_PROCESSING",
                           [party("platform")], actions=["INFORM_CUSTOMER_EXPECTED_DATE"],
                           payment_refs=pay_refs)
        return Finding("refund_pending", "needs_investigation", 0.6, "REFUND_PAST_SLA",
                       [party("platform")], actions=["ESCALATE_OVERDUE_REFUND"],
                       payment_refs=pay_refs)
    ctx.handoff("refund-agent", "REFUND_STATUS_UNKNOWN")
    return weak("REFUND_STATUS_UNKNOWN")


async def paid_but_void_agent(ctx: Ctx, oid: str, status: str) -> Finding:
    """Order canceled/unavailable: refund everything that was captured."""
    unavailable = status == "unavailable"
    if unavailable:
        await items_agent(ctx, oid)  # empty items is itself evidence (no seller to blame)
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    pay = await ctx.fetch("payment-agent", "get_payments", order_id=oid)
    if pay is None:
        ctx.handoff("payment-agent", "PAYMENT_TOOL_UNAVAILABLE")
        return weak("PAYMENT_SOURCE_UNAVAILABLE")
    captured = captured_of(pay)
    if not captured:
        ctx.handoff("payment-agent", "NO_CAPTURE_FOUND")
        return weak("NO_CAPTURED_PAYMENT")
    ctx.handoff("payment-agent", "CAPTURED_ON_VOID_ORDER")
    await policy_agent(ctx, "refund")
    total = money(sum(p["payment_value"] for p in captured))
    return Finding(
        "unavailable_order_paid" if unavailable else "canceled_order_paid",
        "action_required", CONF_CLEAR,
        "ITEM_UNAVAILABLE_AFTER_CAPTURE" if unavailable else "ORDER_CANCELED_AFTER_CAPTURE",
        [party("platform")],
        lines=[{"reason_code": "UNAVAILABLE_ORDER_REFUND" if unavailable else "CANCELED_ORDER_REFUND",
                "amount_brl": total, "entity_id": oid}],
        actions=["REFUND_FULL_CAPTURED_AMOUNT"],
        payment_refs=[p["payment_reference"] for p in captured])


async def payment_agent(ctx: Ctx, oid: str) -> Finding:
    """Duplicate capture / valid split / overcharge, by comparing captures with the order total."""
    items = await items_agent(ctx, oid)
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    pay = await ctx.fetch("payment-agent", "get_payments", order_id=oid)
    if pay is None or items is None:
        ctx.handoff("payment-agent", "SOURCE_UNAVAILABLE")
        return weak("PAYMENT_SOURCE_UNAVAILABLE")
    captured = sorted(captured_of(pay), key=lambda p: p.get("captured_at") or "")
    if not captured or not items:
        ctx.handoff("payment-agent", "NOT_ENOUGH_PAYMENT_DATA")
        return weak("PAYMENT_DATA_MISSING")
    total = money(sum(p["payment_value"] for p in captured))
    expected = money(sum(i["price"] + i["freight_value"] for i in items))
    all_refs = [p["payment_reference"] for p in captured]
    await policy_agent(ctx, "payments")

    seen: dict[tuple[str, float], dict[str, Any]] = {}
    duplicates: list[dict[str, Any]] = []
    for p in captured:
        key = (p["authorization_id"], money(p["payment_value"]))
        if key in seen:
            duplicates.append(p)
        else:
            seen[key] = p
    if duplicates:
        ctx.handoff("payment-agent", "DUPLICATE_CAPTURE")
        return Finding(
            "duplicate_charge", "action_required", CONF_CLEAR, "DUPLICATE_CAPTURE",
            [party("payment_provider")],
            lines=[{"reason_code": "DUPLICATE_CAPTURE_REFUND",
                    "amount_brl": money(d["payment_value"]), "entity_id": d["payment_reference"]}
                   for d in duplicates],
            actions=["REFUND_DUPLICATE_CAPTURE"],
            payment_refs=[d["payment_reference"] for d in duplicates])
    if len(captured) > 1 and abs(total - expected) < TOL:
        ctx.handoff("payment-agent", "VALID_SPLIT")
        return Finding("valid_split_payment", "no_action", CONF_CLEAR, "VALID_SPLIT_PAYMENT",
                       [party("unknown")], payment_refs=all_refs)
    if total > expected + TOL:
        ctx.handoff("payment-agent", "OVERCHARGE")
        return Finding(
            "payment_mismatch", "action_required", CONF_CLEAR, "OVERCHARGE",
            [party("payment_provider")],
            lines=[{"reason_code": "OVERCHARGE_REFUND", "amount_brl": money(total - expected),
                    "entity_id": captured[-1]["payment_reference"]}],
            actions=["REFUND_OVERCHARGE_DIFFERENCE"], payment_refs=all_refs)
    if abs(total - expected) < TOL:
        ctx.handoff("payment-agent", "PAYMENT_MATCHES_ORDER")
        return Finding("unsupported_claim", "no_action", CONF_CLEAR,
                       "PAYMENT_MATCHES_ORDER_TOTAL", [party("customer")], payment_refs=all_refs)
    ctx.handoff("payment-agent", "UNDERPAID")
    return weak("CAPTURED_BELOW_ORDER_TOTAL")


async def shipment_agent(ctx: Ctx, order: dict[str, Any], oid: str) -> Finding:
    """Late-delivery questions. Carrier tracking is authoritative over the order record."""
    ctx.assign("shipment-agent", "CHECK_SHIPMENT")
    ship = await ctx.fetch("shipment-agent", "get_shipment", order_id=oid)
    if ship is None:
        ctx.handoff("shipment-agent", "SHIPMENT_TOOL_UNAVAILABLE")
        return weak("SHIPMENT_SOURCE_UNAVAILABLE")
    if not ship.get("found", True):
        ctx.handoff("shipment-agent", "SHIPMENT_NOT_FOUND")
        return weak("SHIPMENT_NOT_FOUND")
    if ship.get("shipment_id"):
        ctx.shipment_ids.append(ship["shipment_id"])

    conflicts: list[dict[str, Any]] = []
    order_delivered = parse_ts(order.get("order_delivered_customer_date"))
    ship_delivered = parse_ts(ship.get("delivered_at"))
    if order_delivered and ship_delivered and order_delivered != ship_delivered:
        await policy_agent(ctx, "data_sources")
        conflicts.append({"field": "delivery_date", "sources": ["order", "shipment"],
                          "selected_source": "shipment",
                          "resolution_code": "SHIPMENT_TRACKING_AUTHORITATIVE"})
    confidence = CONF_CONFLICT if conflicts else CONF_CLEAR

    await policy_agent(ctx, "late_delivery")
    estimated = parse_ts(ship.get("estimated_delivery_date") or order.get("order_estimated_delivery_date"))
    if ship_delivered is None or estimated is None:
        ctx.handoff("shipment-agent", "NOT_DELIVERED_YET")
        return weak("DELIVERY_NOT_CONFIRMED")
    if ship_delivered.date() <= estimated.date():
        ctx.handoff("shipment-agent", "DELIVERED_ON_TIME")
        return Finding("unsupported_claim", "no_action", confidence, "DELIVERED_WITHIN_ESTIMATE",
                       [party("customer")], conflicts=conflicts)

    items = await items_agent(ctx, oid)
    if not items:
        ctx.handoff("shipment-agent", "ITEMS_MISSING")
        return weak("ITEMS_MISSING_FOR_RESPONSIBILITY")
    handed = parse_ts(ship.get("handed_to_carrier_at"))
    limit = max(parse_ts(i["shipping_limit_date"]) for i in items)  # type: ignore[type-var]
    freight = money(sum(i["freight_value"] for i in items))
    if handed is None:
        ctx.handoff("shipment-agent", "HANDOFF_TIME_MISSING")
        return weak("HANDOFF_TIME_MISSING")
    line = [{"reason_code": "LATE_DELIVERY_FREIGHT_REFUND", "amount_brl": freight, "entity_id": oid}]
    if handed > limit:
        ctx.handoff("shipment-agent", "LATE_SELLER")
        return Finding("late_delivery_seller", "action_required", confidence,
                       "SELLER_LATE_HANDOFF",
                       [party("seller", sid) for sid in uniq([i["seller_id"] for i in items])],
                       lines=line, actions=["REFUND_FREIGHT"], conflicts=conflicts)
    ctx.handoff("shipment-agent", "LATE_LOGISTICS")
    return Finding("late_delivery_logistics", "action_required", confidence, "CARRIER_DELAY",
                   [party("logistics_provider", ship.get("carrier_id"))],
                   lines=line, actions=["REFUND_FREIGHT"], conflicts=conflicts)


# ---------------------------------------------------------------- coordinator

async def investigate(ctx: Ctx, claim: str, oid: str) -> Finding:
    order = await order_agent(ctx, oid)
    if order is None:
        return weak("ORDER_SOURCE_UNAVAILABLE")
    if not order.get("found", True):
        return weak("ORDER_NOT_FOUND")
    status = order.get("order_status")

    if claim == "refund_status":
        finding = await refund_agent(ctx, oid)
        if finding is not None:
            return finding
    if status in ("canceled", "unavailable"):
        return await paid_but_void_agent(ctx, oid, status)
    if claim in ("canceled", "unavailable"):
        return Finding("unsupported_claim", "no_action", CONF_CLEAR, "ORDER_STATUS_CONTRADICTS_CLAIM",
                       [party("customer")])
    if claim in ("delivery", "not_received"):
        return await shipment_agent(ctx, order, oid)
    return await payment_agent(ctx, oid)


def verify(ctx: Ctx, finding: Finding) -> Finding:
    """Cross-check before finalizing. A failed check downgrades the conclusion."""
    problems: list[str] = []
    if any(ref not in ctx.consumed for ref in ctx.refs):
        problems.append("REF_NOT_CONSUMED")
    if finding.status == "no_action" and finding.refund > 0:
        problems.append("NO_ACTION_WITH_REFUND")
    if finding.status == "action_required" and not finding.actions:
        problems.append("ACTION_REQUIRED_WITHOUT_ACTION")
    if finding.issue == "insufficient_evidence" and (
        finding.refund > 0 or finding.confidence > MAX_WEAK_CONF
    ):
        problems.append("INSUFFICIENT_EVIDENCE_OVERCONFIDENT")
    if not 0.0 <= finding.confidence <= 1.0:
        problems.append("CONFIDENCE_OUT_OF_RANGE")
    if problems:
        finding.status = "needs_investigation"
        finding.confidence = min(max(finding.confidence, 0.0), MAX_WEAK_CONF)
        finding.lines = []
        finding.actions = ["ESCALATE_FOR_MANUAL_REVIEW"]
    ctx.trace.emit(case_id=ctx.cid, event_type="verification_completed", actor="verifier",
                   target="coordinator",
                   decision_code="PASS" if not problems else f"DOWNGRADED_{problems[0]}"[:80],
                   evidence_refs=ctx.refs[:20])
    return finding


def build_output(ctx: Ctx, finding: Finding) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": ctx.cid,
        "assessment": {
            "primary_issue": finding.issue,
            "case_status": finding.status,
            "confidence": round(finding.confidence, 2),
        },
        "affected_entities": {
            "order_ids": [ctx.order_id] if ctx.order_id and ctx.refs else [],
            "item_ids": uniq([i["item_id"] for i in ctx.items]),
            "seller_ids": uniq([i["seller_id"] for i in ctx.items]),
            "payment_references": uniq(finding.payment_refs),
            "shipment_ids": uniq(ctx.shipment_ids),
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": finding.cause, "rank": 1}],
            "responsible_parties": finding.parties,
        },
        "evidence_refs": list(ctx.refs),
        "data_conflicts": finding.conflicts,
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": finding.refund,
            "refund_lines": finding.lines,
        },
        "resolution_actions": uniq(finding.actions),
    }


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinator: read the claim, delegate to specialists, verify, assemble the output."""
    ctx = Ctx(case, gateway, trace)
    claim = read_claim(case.get("customer_message", ""))
    ids = case.get("referenced_order_ids") or []
    if ids:
        ctx.order_id = ids[0]
        finding = await investigate(ctx, claim, ctx.order_id)
    else:
        finding = weak("NO_ORDER_REFERENCED")
    return build_output(ctx, verify(ctx, finding))
