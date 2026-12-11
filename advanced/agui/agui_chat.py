"""Chat sau điều tra: trả lời CHỈ từ output đã có, bằng luật từ khoá (không dùng LLM).

Vì không gọi LLM nên không cần `llm_gateway.py` hay rule fallback riêng: luật này đã là
đường duy nhất. Câu không khớp luật nào nhận câu trả lời gợi ý các câu hỏi được hỗ trợ.
"""

from __future__ import annotations

from typing import Any

HELP = ("Tôi chỉ trả lời từ kết quả điều tra đã có. Bạn có thể hỏi: hoàn bao nhiêu, ai chịu "
        "trách nhiệm, bằng chứng nào, có xung đột dữ liệu không, kết luận là gì, độ tin cậy.")

REFUND_WORDS = ("hoàn", "hoan", "refund", "bao nhiêu", "bao nhieu", "tiền", "tien", "how much")
PARTY_WORDS = ("ai ", "trách nhiệm", "trach nhiem", "lỗi", "responsible", "who", "chịu")
EVIDENCE_WORDS = ("bằng chứng", "bang chung", "evidence", "ref", "nguồn", "nguon")
CONFLICT_WORDS = ("xung đột", "xung dot", "conflict", "mâu thuẫn", "lệch")
CONFIDENCE_WORDS = ("tin cậy", "tin cay", "confidence", "chắc", "chac")
SUMMARY_WORDS = ("kết luận", "ket luan", "vấn đề", "van de", "summary", "issue", "tóm tắt")


def _has(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


def summary_line(output: dict[str, Any]) -> str:
    a = output["assessment"]
    refund = output["financial_resolution"]["recommended_refund_brl"]
    return (f"{output['case_id']}: {a['primary_issue']} ({a['case_status']}), "
            f"confidence {a['confidence']}, khuyến nghị hoàn {refund:.2f} BRL.")


def answer(question: str, output: dict[str, Any]) -> str:
    text = f" {question.lower()} "
    fin = output["financial_resolution"]
    if _has(text, CONFLICT_WORDS):
        conflicts = output.get("data_conflicts") or []
        if not conflicts:
            return "Không có xung đột dữ liệu nào được ghi nhận cho case này."
        return "; ".join(f"{c['field']}: nguồn {', '.join(c['sources'])}, chọn {c['selected_source']} "
                         f"({c['resolution_code']})" for c in conflicts)
    if _has(text, EVIDENCE_WORDS):
        refs = output.get("evidence_refs") or []
        return (f"Có {len(refs)} bằng chứng: " + ", ".join(refs)) if refs else "Không có bằng chứng."
    if _has(text, PARTY_WORDS):
        parties = output["root_cause_analysis"].get("responsible_parties") or []
        if not parties:
            return "Chưa xác định được bên chịu trách nhiệm."
        return "Bên chịu trách nhiệm: " + ", ".join(
            f"{p['party_type']} {p['party_id']}" for p in parties)
    if _has(text, REFUND_WORDS):
        lines = fin.get("refund_lines") or []
        detail = "; ".join(f"{ln['reason_code']} {ln['amount_brl']:.2f} BRL (đối tượng {ln['entity_id']})"
                           for ln in lines)
        base = f"Khuyến nghị hoàn {fin['recommended_refund_brl']:.2f} {fin['currency']}."
        return f"{base} Gồm: {detail}." if detail else base
    if _has(text, CONFIDENCE_WORDS):
        return f"Độ tin cậy của kết luận là {output['assessment']['confidence']}."
    if _has(text, SUMMARY_WORDS):
        return summary_line(output)
    return HELP
