# Architecture Record · Day 24 · Track 3

Tài liệu mô tả thiết kế của `src/student_agent/workflow.py`. Mọi mô tả là quyết định có thể kiểm chứng trong code; không ghi prompt hay chain-of-thought (workflow không dùng LLM).

## 1. System overview

Mỗi case đi qua một đường thẳng: coordinator đọc lời khiếu nại bằng luật từ khoá (`read_claim`), giao việc lần lượt cho các agent chuyên trách, mỗi agent gọi tool MCP của miền mình qua `ResilientGateway`, rồi verifier kiểm chéo trước khi ghép output.

```text
inputs/<case_id>.json
        │
   Coordinator (solve_case / investigate)
        │ task_assigned
        ├─► order-agent    ── get_order, get_order_items
        ├─► payment-agent  ── get_payments
        ├─► shipment-agent ── get_shipment
        ├─► refund-agent   ── get_refunds
        └─► policy-agent   ── get_policy(topic)
        │ handoff (+ tool_result_consumed cho từng evidence)
        ▼
     Verifier (không gọi tool) ── verification_completed
        │
        ▼
 outputs/<case_id>.json   traces/trace.jsonl
```

Coordinator chọn đường đi theo dữ liệu, không theo lời khách:

1. `order-agent` gọi `get_order`. Order không tồn tại thì kết luận `insufficient_evidence` ngay, chỉ trích dẫn ref này.
2. Nếu lời khách hỏi về trạng thái hoàn tiền: `refund-agent` đọc `get_refunds` (`failed` thì `refund_failed`; `pending` thì `refund_pending`).
3. Order `canceled` hoặc `unavailable`: `payment-agent` hoàn toàn bộ số đã capture.
4. Lời khách về giao hàng: `shipment-agent` so ngày giao, rồi xác định lỗi seller hay vận chuyển.
5. Còn lại: `payment-agent` so tổng capture với tiền hàng + phí ship (trùng, trả nhiều phần hợp lệ, thu thừa).

Số tiền hoàn, bên chịu trách nhiệm và hành động tuân theo nội dung `get_policy` (`refund`, `late_delivery`, `refund_sla`, `payments`, `data_sources`).

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | `case` (`case_id`, `received_at`, `referenced_order_ids`, `customer_message`) | Đọc ý định từ lời khách (chỉ là gợi ý), chọn đường đi, giao việc, ghép output. Không gọi tool. | `task_assigned` cho từng agent; nhận `handoff`; gọi verifier; trả output |
| Order/item | `order_id` | Xác nhận đơn tồn tại và trạng thái; lấy item, giá, phí ship, seller, `shipping_limit_date`. | `handoff` với `ORDER_FOUND` / `ORDER_NOT_FOUND` / `ITEMS_FOUND` / `NO_ITEMS` |
| Payment | `order_id` (và items do order-agent lấy) | Phân loại các lần capture: trùng (`authorization_id` và số tiền giống nhau), trả nhiều phần hợp lệ, thu thừa, đơn huỷ/không giao đã bị trừ tiền. | `handoff` với `DUPLICATE_CAPTURE`, `VALID_SPLIT`, `OVERCHARGE`, `CAPTURED_ON_VOID_ORDER`... |
| Shipment | `order_id` và order | So ngày lịch của `delivered_at` với ngày hẹn; so thời điểm `handed_to_carrier_at` với `shipping_limit_date` muộn nhất để chọn seller hay hãng vận chuyển; phát hiện xung đột ngày giao. | `handoff` với `LATE_SELLER`, `LATE_LOGISTICS`, `DELIVERED_ON_TIME`... |
| Refund | `order_id`, `received_at` của case | Đọc trạng thái hoàn tiền; so `received_at` với `expected_by` để biết còn trong hạn xử lý. | `handoff` với `REFUND_FAILED`, `REFUND_PENDING_IN_SLA`, `REFUND_PENDING_PAST_SLA`, `NO_REFUND_RECORD` |
| Policy | `topic` | Lấy luật nghiệp vụ áp dụng cho loại vấn đề. | `handoff` với `POLICY_APPLIED` / `POLICY_UNAVAILABLE` |
| Verifier | `Finding` và danh sách ref đã dùng | Kiểm chéo (mục 6); hạ cấp nếu không đạt. Không gọi tool. | `verification_completed` với `PASS` hoặc `DOWNGRADED_<lý do>` |

Quyền gọi tool (mỗi agent chỉ gọi tool của miền mình, không agent nào có quyền gọi tất cả):

| Actor | Tool |
| --- | --- |
| order-agent | `get_order`, `get_order_items` |
| payment-agent | `get_payments` |
| shipment-agent | `get_shipment` |
| refund-agent | `get_refunds` |
| policy-agent | `get_policy` |
| coordinator, verifier | không có |

Các tool `get_seller`, `get_customer`, `get_product` không được gọi vì `seller_id` đã có trong `get_order_items` và luật nghiệp vụ không cần chúng; gọi thêm chỉ làm giảm độ chính xác của evidence.

## 3. Giao tiếp giữa các agent

- **Envelope:** mỗi bước giao việc là một sự kiện `task_assigned` (`actor` = `coordinator`, `target` = tên agent, `decision_code` = mã việc, ví dụ `LOOKUP_ORDER`, `CHECK_PAYMENTS`). Agent trả kết quả bằng `handoff` (`actor` = agent, `target` = `coordinator`, `decision_code` = kết quả quan sát được). Kết quả nghiệp vụ (loại vấn đề, số tiền) đi qua đối tượng `Finding` trong bộ nhớ, không ghi vào trace.
- **Correlation:** mọi sự kiện, mọi lời gọi tool đều mang `case_id`; cache idempotency của gateway có `case_id` trong key nên evidence không chia sẻ giữa các case.
- **Điều kiện handoff:** agent chỉ `handoff` sau khi đã gọi xong (hoặc xác nhận không gọi được) các tool của mình; coordinator chỉ giao việc tiếp theo sau khi nhận `handoff`.
- **Timeout:** mỗi lời gọi tool bị cắt bởi `call_timeout` (60 giây, trong `resilience.py`); lỗi tạm thời được thử tối đa 3 lần (1 lần gọi đầu và tối đa 2 lần retry).
- **Tránh vòng lặp:** đường đi là tuyến tính, mỗi agent được giao tối đa một lần cho mỗi nhiệm vụ trên một nhánh, không agent nào giao việc cho agent khác, và coordinator không quay lại bước đã qua. Không có vòng lặp nào có thể không dừng.
- **Chỉ trace sự kiện quan sát được:** `decision_code` là mã ngắn; không ghi nội dung suy luận, lời khách hay dữ liệu cá nhân.

## 4. Evidence lifecycle

1. **Lấy:** `Ctx.fetch` gọi `gateway.try_call(tool, case_id=..., ...)`. Gateway kiểm tra phản hồi theo evidence contract (lỗi định dạng thành `GatewayError(invalid_response)` và không dùng dữ liệu đó).
2. **Ghi nhận:** khi nhận được evidence, `fetch` ngay lập tức ghi sự kiện `tool_result_consumed` (`actor` = agent, `tool_name`, `evidence_refs` = `[evidence_ref]`), thêm ref vào `ctx.refs` (giữ thứ tự, không trùng) và `ctx.consumed`.
3. **Map vào output:** `evidence_refs` của output chính là `ctx.refs`, nên mỗi ref trong output đều có một `tool_result_consumed` trong trace. Agent chỉ gọi tool cần cho nhánh đang xét, nên không có ref thừa; ref không được tự tạo hay sửa.
4. **Bằng chứng của sự vắng mặt:** `found=false` của order (hoặc shipment) vẫn là evidence và được trích dẫn khi kết luận `insufficient_evidence`.
5. **Không tái sử dụng giữa các case:** `Ctx` được tạo mới cho mỗi case; key của cache idempotency gồm `case_id`.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: thử tối đa 3 lần (tối đa 2 retry), exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Vì code dùng `try_call`, hết lần retry thì agent tự hạ cấp: `weak()` (`insufficient_evidence`, `needs_investigation`, confidence 0,3, hoàn 0 BRL). Riêng lỗi `get_policy` không làm đổi kết luận, chỉ thiếu ref policy. | `handoff` với `*_TOOL_UNAVAILABLE`, `SOURCE_UNAVAILABLE`, `POLICY_UNAVAILABLE`; `verification_completed` |
| Not found | Không: cache âm theo idempotency key | `found=false` của order thì `insufficient_evidence` với ref của chính evidence đó | `handoff` với `ORDER_NOT_FOUND`, `SHIPMENT_NOT_FOUND` |
| Response sai evidence contract | Không | `GatewayError(invalid_response)`; agent coi như nguồn không khả dụng và hạ cấp như dòng đầu | `handoff` với `*_UNAVAILABLE` |
| LLM lỗi / timeout / JSON hỏng | Không áp dụng: workflow không dùng LLM, chỉ dùng luật xác định | Không có | Không có |
| Source conflict | Không | Khi `order_delivered_customer_date` khác `shipment.delivered_at`: gọi `get_policy("data_sources")` (nguồn giao hàng có thẩm quyền là shipment), dùng shipment để kết luận, ghi `data_conflicts` (`field` = `delivery_date`, `sources` = `order`, `shipment`, `selected_source` = `shipment`, `resolution_code` = `SHIPMENT_TRACKING_AUTHORITATIVE`), confidence 0,88 thay vì 0,92 | `tool_result_consumed` cho `get_policy`, `handoff` của shipment-agent |
| Invalid specialist result | Không | Agent không đủ dữ liệu (ví dụ không có capture, không có item, tổng capture nhỏ hơn tiền hàng) trả `weak()`; verifier hạ cấp tiếp nếu phát hiện mâu thuẫn | `handoff` với `NO_CAPTURE_FOUND`, `NOT_ENOUGH_PAYMENT_DATA`, `UNDERPAID`...; `verification_completed` với `DOWNGRADED_<lý do>` |

Trong các lần đo ở `fault-rate` 0,05 và 0,2, mọi lỗi tiêm đều được `resilience.py` phân loại là `transient` (`failures` = `{"transient": 4}` ở `fault=0.2`), nên không cần đổi `TRANSIENT_MARKERS`. Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

Retry có giới hạn và idempotent. Dữ liệu thiếu không bao giờ được chuyển thành dữ liệu phỏng đoán.

## 6. Verification invariants

`verify()` chạy trước khi finalize và ghi `verification_completed`. Các kiểm tra trong code:

- **Evidence linkage:** mọi ref trong `ctx.refs` (cũng là `evidence_refs` của output) đã có `tool_result_consumed` (`REF_NOT_CONSUMED`).
- **Money totals:** `recommended_refund_brl` luôn được tính bằng tổng `refund_lines[].amount_brl` (làm tròn 2 chữ số) nên hai số khớp theo cách xây dựng; `no_action` không được có tiền hoàn (`NO_ACTION_WITH_REFUND`).
- **Action consistency:** `action_required` phải có ít nhất một hành động (`ACTION_REQUIRED_WITHOUT_ACTION`).
- **Confidence bounds:** confidence nằm trong [0, 1] (`CONFIDENCE_OUT_OF_RANGE`); `insufficient_evidence` phải có confidence tối đa 0,4 và hoàn 0 BRL (`INSUFFICIENT_EVIDENCE_OVERCONFIDENT`).
- **Cách xử lý khi không đạt:** hạ cấp (`needs_investigation`, confidence tối đa 0,4, xoá refund line, hành động `ESCALATE_FOR_MANUAL_REVIEW`), không sửa cho đẹp.

Các bất biến sau được đảm bảo bằng cách xây dựng và bằng công cụ có sẵn chứ không do `verify()` kiểm:

- **Entity scope:** `order_id` lấy từ `referenced_order_ids` (không đoán), mọi lời gọi truyền đúng `case_id`; server từ chối entity ngoài case.
- **Evidence ownership:** ref do server cấp cho key của người dùng; `day24 package` và `day24 verify` đối chiếu với `audit.jsonl`.
- **Schema:** `day24 validate` kiểm output và trace theo JSON Schema.
- **Responsibility/action consistency:** bên chịu trách nhiệm và hành động được gán cùng chỗ với loại vấn đề trong từng agent (ví dụ `late_delivery_seller` luôn đi với `party_type = seller` và `party_id` lấy từ item).

## 7. Reproducibility

- **Model/config:** không dùng LLM; toàn bộ quyết định là luật xác định trên evidence MCP, cộng với đọc ý định bằng từ khoá. Không có API key liên quan ngoài `MCP_API_KEY` của server chạy local (nằm trong `.env`, không commit).
- **Dependency:** `requires-python >= 3.11`; các thư viện và khoảng phiên bản khai báo trong `pyproject.toml` (ví dụ `mcp>=2,<3`, `jsonschema[format]>=4.25,<5`); cài bằng `python -m pip install -e ".[dev]"`. Không có file khoá phiên bản chính xác.
- **Concurrency:** `workflow.py` không đặt giới hạn song song; mỗi case dùng `Ctx` riêng. `cli.py` (không sửa) không dùng `asyncio.gather` hay `Semaphore` theo kết quả tìm kiếm trong mã.
- **Random seed:** workflow không có yếu tố ngẫu nhiên. Jitter của backoff dùng `random.Random()` không đặt seed và lỗi tiêm của `mock-server --fault-rate` ngẫu nhiên, nên số đo `retries` và `failures` ở `fault > 0` thay đổi giữa các lần chạy.
- **Lệnh chạy (Windows, khi `.exe` bị chặn):**

  ```powershell
  python -m student_agent.cli build-world --olist data/olist
  python -m student_agent.cli mock-server            # terminal riêng
  python -m student_agent.cli run --note "final"
  python -m student_agent.cli validate
  python -m student_agent.cli package
  python -m student_agent.cli verify --mssv 2A202603897
  ```

- **Giới hạn tài nguyên:** chạy trên CPU; với server không lỗi, 100 case xong trong vài chục giây; ở `fault-rate 0,2` mất khoảng 1,5 phút vì backoff.
