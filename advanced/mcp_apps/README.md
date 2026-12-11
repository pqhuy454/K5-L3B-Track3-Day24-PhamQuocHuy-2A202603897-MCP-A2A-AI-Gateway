# Bonus 1: MCP Apps, màn hình duyệt case

Server MCP `case-review` cho người vận hành duyệt kết quả của agent trước khi nộp. Server chỉ
đọc `outputs/` và `traces/trace.jsonl`, không gọi Evidence Gateway. Đề: `docs/advanced/01-mcp-apps.md`.

| Tool | Ai gọi | Việc |
|---|---|---|
| `review_case(case_id)` | model và UI | Trả assessment, refund, bên chịu trách nhiệm, `data_conflicts`, timeline trace, và mỗi `evidence_ref` kèm agent đã `tool_result_consumed` nó (hoặc "không liên kết"). Gắn UI `ui://case-review/review.html`. |
| `flag_case(case_id, reason_code)` | chỉ UI (`visibility=["app"]`) | Ghi `review/flags.jsonl`. Idempotent theo `(case_id, reason_code)`. Không sửa `outputs/`. |
| `list_cases()` | model | Liệt kê case có output. |
| `list_flagged()` | model | Liệt kê case đã đánh dấu. |

## Chạy test (không cần server)

Từ thư mục gốc repo, đã activate `.venv`:

```powershell
python -m pytest advanced/mcp_apps -q
```

## Chạy server

```powershell
python advanced/mcp_apps/case_review_server.py              # stdio
python advanced/mcp_apps/case_review_server.py --http 8002  # Streamable HTTP, http://127.0.0.1:8002/mcp
```

Cần có `outputs/` và `traces/` do `python -m student_agent.cli run` sinh ra. Đổi thư mục dữ liệu bằng `--root`.

## Demo trong host

Dùng `examples/basic-host` của repo `modelcontextprotocol/ext-apps`, trỏ tới `http://127.0.0.1:8002/mcp`,
gọi `review_case` cho 3 case rồi bấm "Đánh dấu case" ở 1 case. Kiểm tra `review/flags.jsonl` có đúng một dòng.

## Ràng buộc đã áp dụng

- `case_id` kiểm bằng `CASE_ID_PATTERN` rồi kiểm lại đường dẫn nằm trong `outputs/`, nên `../secrets` bị từ chối.
- `reason_code` phải khớp `^[A-Z][A-Z0-9_]{2,79}$`.
- HTML tự chứa, không tải script ngoài, dữ liệu chỉ vào DOM bằng `textContent`, chỉ nhận message có `event.source === window.parent`.
- UI không nhận `.env`, key, prompt hay chain-of-thought: server chỉ đưa các field của output và trace nêu trong bảng trên.

## Thảo luận ngắn

1. **Vì sao tách khỏi Evidence Gateway?** Gateway cấp `ev_...` và là nguồn bằng chứng; server duyệt chỉ đọc kết quả cuối. Tách ra thì người duyệt không thể tạo hay sửa bằng chứng, và quyền truy cập hai bên khác nhau.
2. **Khi nào duyệt trước khi hoàn tiền?** Server gợi ý qua `review_hints`: `LOW_CONFIDENCE` (< 0,7), `HIGH_REFUND` (>= 100 BRL), `DATA_CONFLICT`, `EVIDENCE_NOT_LINKED`. Ngưỡng 0,7 và 100 BRL là số tôi chọn, chưa có căn cứ từ đề.
3. **Dữ liệu không được qua `postMessage`:** API key, `.env`, prompt, chain-of-thought và dữ liệu cá nhân của khách ngoài phần cần duyệt.
