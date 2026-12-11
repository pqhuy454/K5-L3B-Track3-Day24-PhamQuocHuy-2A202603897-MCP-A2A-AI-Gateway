# Bonus 2: AG-UI, timeline điều tra và chat theo thời gian thực

Web app hai khung chạy `solve_case` của bài chính và stream tiến trình qua SSE theo giao thức AG-UI.
Đề: `docs/advanced/02-ag-ui.md`. `solve_case` không bị sửa: hai lớp quan sát bọc gateway và trace writer.

| File | Việc |
|---|---|
| `agui_observing.py` | `ObservingGateway` (mỗi lời gọi MCP thành `TOOL_CALL_START/ARGS/END/RESULT`), `ObservingTrace` (ghi trace rồi phát `STEP_*` và `STATE_DELTA`), `apply_json_patch` |
| `agui_chat.py` | Trả lời câu hỏi tiếp theo chỉ từ output đã có, bằng luật từ khoá (không dùng LLM) |
| `agui_app.py` | Backend Starlette: `POST /agent` (SSE), `GET /cases`, `GET /` |
| `index.html` | Hai khung: timeline điều tra và chat. Tự parse SSE bằng `fetch` + `ReadableStream`, tự áp JSON Patch |
| `test_agui.py` | Test thứ tự sự kiện, replay state, chat, `RUN_ERROR`, retry |

## Chạy test (không cần server)

Từ thư mục gốc repo, đã activate `.venv` và cài `pip install -e ".[dev,advanced]"`:

```powershell
python -m pytest advanced/agui -q
```

## Chạy demo

Terminal 1: server bằng chứng, có lỗi tiêm để thấy retry:

```powershell
python -m student_agent.cli mock-server --fault-rate 0.05
```

Terminal 2:

```powershell
python advanced/agui/agui_app.py --port 8003
```

Mở http://127.0.0.1:8003, chọn hoặc gõ một `case_id` (ví dụ `L3A_MOCK_021`), bấm "Điều tra". Timeline hiện
step, lời gọi MCP (có nhãn `retry xN` khi lời gọi bị retry) và trace. Sau khi xong, hỏi ở khung chat:
"Hoàn bao nhiêu?", "Ai chịu trách nhiệm?", "Bằng chứng nào?".

Trace của demo ghi vào `traces/agui-trace.jsonl`, không trộn vào `traces/trace.jsonl` của bài nộp.

## Ràng buộc đã áp dụng

- `RUN_STARTED` đầu tiên; kết thúc bằng đúng một `RUN_FINISHED` hoặc `RUN_ERROR`, sau đó không gửi gì.
- `TEXT_MESSAGE_START` -> `CONTENT`+ -> `END` cùng `messageId`; mỗi `toolCallId` có đủ 4 sự kiện;
  mọi `STEP_STARTED` có `STEP_FINISHED` khớp `stepName` (step còn mở được đóng trước khi kết thúc).
- `TOOL_CALL_RESULT` chỉ mang `ok`, `evidence_ref`, `domain`, `found`, `retries`, không mang dữ liệu khách hàng.
- `solve_case` ném lỗi (kể cả `NotImplementedError`) thì stream kết thúc bằng `RUN_ERROR` có thông báo rõ.
- Không stream prompt, chain-of-thought hay API key.

## Thảo luận ngắn

1. **Vì sao `TOOL_CALL_RESULT` chỉ mang tóm tắt?** Frontend chỉ cần biết lời gọi có thành công và bằng chứng nào; dữ liệu đầy đủ (thông tin khách, đơn hàng) không cần rời backend và có thể lộ qua tab trình duyệt.
2. **`STATE_SNAPSHOT` so với `STATE_DELTA`:** snapshot ở đầu lần chạy và khi client cần đồng bộ lại (kết nối lại, mất sự kiện); delta cho mỗi thay đổi nhỏ (một trace event). Bản demo chỉ gửi snapshot đầu run.
3. **Người dùng đóng tab giữa chừng:** `AguiService.events` huỷ tác vụ điều tra trong khối `finally`, nên lần điều tra không chạy nền vô chủ.

## Hạn chế

- Chat dùng luật từ khoá nên chỉ hiểu một số cách hỏi; câu khác nhận gợi ý các câu được hỗ trợ.
- Trạng thái thread lưu trong bộ nhớ, mất khi khởi động lại backend.
- Bản demo không có nút huỷ lần điều tra; việc huỷ chỉ xảy ra khi kết nối bị đóng.
