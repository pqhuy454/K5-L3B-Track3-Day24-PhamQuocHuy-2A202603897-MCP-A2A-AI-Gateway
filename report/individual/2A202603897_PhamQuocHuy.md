# Báo cáo Day 24 · Track 3 · Phạm Quốc Huy · 2A202603897

Fork: https://github.com/pqhuy454/K5-L3B-Track3-Day24-PhamQuocHuy-2A202603897-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `49154ab` (commit lúc 2026-12-10T17:33:59+07:00, tức 10:33:59Z, sớm hơn lần chạy `fault=...` đầu tiên trong `results/runs.csv` lúc 10:36:32Z)

Cơ sở tính: lần chạy `--note "dev"` có `requests` = 342 (trung bình 3,42 lời gọi mỗi case, vì mỗi case gọi số tool khác nhau). Giả sử mỗi lần gọi tới server lỗi độc lập với xác suất `F` và `ResilientGateway` thử tối đa 3 lần (1 lần gọi đầu và tối đa 2 lần retry): số retry kỳ vọng trên mỗi request là `F + F²`; xác suất một request hết cả 3 lần thử là `F³`.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm; `server_calls` bằng `requests` (342). |
| `fault=0.05` | khoảng 18 (0,0525 × 342) | 0 | Xác suất hết 3 lần là 0,05³ = 0,000125, kỳ vọng khoảng 0,04 lời gọi thất bại trên 342 request. |
| `fault=0.2` | khoảng 82 (0,24 × 342) | 0 | Xác suất hết 3 lần là 0,2³ = 0,008, kỳ vọng khoảng 2,7 lời gọi thất bại. Code dùng `gateway.try_call`, nên agent tự hạ cấp case sang `needs_investigation` thay vì ném `GatewayError` cho CLI; vì vậy `fallback_cases` có thể vẫn là 0 dù có lời gọi thất bại (chỉ số `failures` sẽ cho thấy). |

Khi có lỗi, `server_calls` dự đoán bằng `requests` + `retries`, vì mỗi lần retry là một lời gọi thêm tới server.

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

Đối chiếu dựa trên `results/runs.csv`, `workflow_sha` = `6390748149f3`, mỗi điều kiện đo một lần:

- `fault=0`: đúng dự đoán (`retries` = 0, `fallback_cases` = 0, `server_calls` = `requests` = 342).
- `fault=0.05`: `retries` dự đoán khoảng 18, đo được 27 (cao hơn 50%). `failures` = 0 và `fallback_cases` = 0 đúng dự đoán. Với phân phối Poisson trung bình 18 (độ lệch chuẩn khoảng 4,2), 27 cách trung bình khoảng 2,1 độ lệch chuẩn. Tôi chỉ đo một lần nên chưa có cơ chế nào ngoài dao động ngẫu nhiên để giải thích chênh lệch này, và không kết luận chắc.
- `fault=0.2`: `retries` dự đoán khoảng 82, đo được 86. Số lời gọi hết cả 3 lần dự đoán khoảng 2,7, đo được 4 (`failures` = `{"transient": 4}`). `fallback_cases` dự đoán 0, đo được 0.
- Chỗ dự đoán thiếu: tôi chưa tính đến việc `requests` giảm khi một tool thất bại. Ở `fault=0.2`, `requests` = 340 (thay vì 342), vì agent hạ cấp case và bỏ các lời gọi tiếp theo của case đó.
- Chỗ dễ hiểu nhầm: `fallback_cases` = 0 không có nghĩa là không có case nào bị ảnh hưởng. Code dùng `gateway.try_call` nên lỗi không đến CLI. Ở `fault=0.2` có 2 case bị hạ cấp sang `insufficient_evidence` do lỗi (xem mục 1), nhưng `fallback_cases` vẫn là 0.

Hai dòng `results/runs.csv` lúc 10:36:57Z (`note` = `fault=0.05`) và 10:37:11Z (`note` = `fault=0.2`) là hai lần chạy nhầm. Lệnh `day24 mock-server --fault-rate ...` báo lỗi `[Errno 10048] ... only one usage of each socket address`, vì server cũ (fault-rate 0) vẫn đang chạy ở cổng 8001, nên cả hai lần đều gọi vào server không lỗi (`retries` = 0, `failures` = 0). Tôi không sửa hai dòng này vì `runs.csv` do lệnh sinh ra. Sau khi tắt server cũ và kiểm tra server mới khởi động đúng `fault_rate`, tôi chạy lại `fault=0.05` (10:39:10Z) và `fault=0.2` (10:47:52Z). Mục 1 dùng hai lần chạy lại này.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `6390748149f3` | 342 | 342 | 0 | 0 | 0 |
| `fault=0.05` | `6390748149f3` | 342 | 369 | 27 | 0 | 0 |
| `fault=0.2` | `6390748149f3` | 340 | 426 | 86 | 4 (`transient`) | 0 |

Bảng lấy các dòng hợp lệ: `fault=0` lúc 10:36:32Z, `fault=0.05` lúc 10:39:10Z, `fault=0.2` lúc 10:47:52Z. Hai dòng chạy nhầm lúc 10:36:57Z và 10:37:11Z (xem mục 0) bị loại.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Ở `fault=0.05`, 27 lần retry che hết lỗi: 0 trên 342 request thất bại hẳn. Ở `fault=0.2`, nếu không retry thì mỗi request thất bại với xác suất 0,2 (khoảng 68 trên 340 request); có retry (thử tối đa 3 lần) chỉ còn 4 trên 340 request thất bại (1,2%), nên `failures` = 4. Retry vẫn che được phần lớn lỗi ở `fault=0.2` nhưng không che hết, và lỗi bắt đầu lọt ra đúng ở mức này (không có ở `fault=0.05`).
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? Mỗi lần retry là một lời gọi tới server mà không tính thêm vào `requests`. Ở `fault=0.05`, `server_calls` − `requests` = 369 − 342 = 27 = `retries`. Ở `fault=0.2`, 426 − 340 = 86 = `retries`. Mỗi request thất bại hẳn tốn 3 lời gọi server (1 lần đầu và 2 lần retry), nên 4 request thất bại chiếm 8 trong 86 retry; 78 retry còn lại thuộc các request cuối cùng thành công (một request có thể retry 2 lần, trong đó 1 lần retry vẫn thất bại, rồi mới thành công).
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? Không có case nào ở danh sách `fallback_cases` (0), vì code dùng `gateway.try_call` và agent tự hạ cấp thay vì ném lỗi cho CLI. 4 lời gọi thất bại (đọc từ `traces/trace.jsonl`) ảnh hưởng 4 case:
  - `L3A_MOCK_034`: `payment-agent` không lấy được `get_payments`; kết luận đổi từ `valid_split_payment` (lần chạy `dev`) sang `insufficient_evidence`, confidence 0,3, hoàn 0 BRL. Kết luận cũ có hoàn 0 BRL nên không mất tiền hoàn, nhưng nhãn đã đổi.
  - `L3A_MOCK_062`: `refund-agent` không lấy được `get_refunds`; kết luận đổi từ `refund_failed` (hoàn 69,46 BRL) sang `insufficient_evidence`, hoàn 0 BRL. Mất khoản hoàn 69,46 BRL.
  - `L3A_MOCK_012` và `L3A_MOCK_063`: `get_policy` thất bại; `policy-agent` trả `POLICY_UNAVAILABLE`, nhưng kết luận vẫn giữ (`canceled_order_paid` và `late_delivery_seller`) vì kết luận dựa trên dữ liệu order, payment, shipment, không dựa trên nội dung policy. Hai case này chỉ thiếu ref của policy trong `evidence_refs`.

## 2. Naive so với resilient (`day24 simulate`)

Kết quả `python -m student_agent.cli simulate` (giả lập offline, không cần server):

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- `transient_timeout`: hệ naive gọi gateway trực tiếp, gặp `TimeoutError` ở `get_payments` sau 2 lời gọi và crash cả lần chạy. Hệ resilient hoàn thành (OK) với 3 lời gọi, trong đó 1 lần retry. Cơ chế sửa là vòng retry trong `ResilientGateway._call_with_retry` (`resilience.py`): lỗi được phân loại là transient (timeout, 5xx, 429) thì gọi lại tối đa `max_attempts` = 3 lần với exponential backoff và jitter, mỗi lần gọi bị cắt bởi `call_timeout`.
- `duplicate_calls`: hệ naive gọi server 5 lần cho cùng một nhóm yêu cầu; hệ resilient chỉ gọi 2 lần (dedup 3 lời gọi). Cơ chế sửa là cache theo `idempotency_key(case_id, tool, args)` (SHA-256 của yêu cầu ở dạng chuẩn): cùng key thì chỉ gọi server một lần, các lời gọi song song dùng chung lời gọi đang chạy.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

**`L3A_MOCK_007`** (số liệu từ lần chạy `final`, `outputs/L3A_MOCK_007.json`).

- Lời khách: "I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?" Khách nói đã trả tiền nhưng không nêu số tiền hay vấn đề cụ thể.
- Agent và tool: coordinator giao việc cho `order-agent` (`task_assigned`, `LOOKUP_ORDER`). `order-agent` gọi `get_order` và nhận `ev_MOCK_hFQVRoFWs7rSveweIhtqF3u3NyZvD-JH` với `data.found = false`. Agent ghi `tool_result_consumed` rồi `handoff` với `ORDER_NOT_FOUND`. Coordinator dừng tại đây: không gọi `get_payments` hay `get_shipment`, vì đơn không tồn tại thì không có gì để tra tiếp.
- Kết luận: `primary_issue` = `insufficient_evidence`, `case_status` = `needs_investigation`, confidence 0,3, hoàn 0 BRL, hành động `ESCALATE_FOR_MANUAL_REVIEW`. `evidence_refs` chỉ có 1 ref ở trên (bằng chứng của sự vắng mặt).
- Vì sao không phải `unsupported_claim`: `unsupported_claim` cần có evidence nói ngược lời khách (ví dụ khách nói giao trễ nhưng shipment giao đúng hạn). Ở đây evidence chỉ cho biết đơn không có trong hệ thống, không chứng minh khách sai, nên không đủ cơ sở để kết luận khiếu nại vô căn cứ.
- Confidence 0,3 theo bất biến của verifier: `insufficient_evidence` phải có confidence tối đa 0,4 và hoàn 0 BRL.
- Điều tôi không biết: khách có thể gõ nhầm mã đơn hoặc đơn thuộc hệ thống khác; evidence không phân biệt được các khả năng này.

### 3.2 Một case có `data_conflicts`

**`L3A_MOCK_021`** (lần chạy `final`, `outputs/L3A_MOCK_021.json`).

- Lời khách: "Order be8e82214fcaada34c6b645f54e20737 arrived 22 days late. I want compensation."
- Agent, tool và ref theo thứ tự gọi: `order-agent` gọi `get_order` (`ev_MOCK_xtMSeJETY3c0YHudhJXLQhi88QoITQSo`); `shipment-agent` gọi `get_shipment` (`ev_MOCK_Q4cw0ZJkqhxgQJD_bVn4O8yKQbeNbzwd`); `policy-agent` gọi `get_policy("data_sources")` (`ev_MOCK_mJmR__vyrLTBuPgnfyb9QmTqqP4PTrmJ`) và `get_policy("late_delivery")` (`ev_MOCK_q2yB_rNDoJXF5bCOCWgrs1V6Bja0M4LW`); `order-agent` gọi `get_order_items` (`ev_MOCK_Gc6Tl2OSL49t27ZSGS7kbsKFH1fRAqBL`).
- Xung đột: `order_delivered_customer_date` = 2018-01-08 17:35:24, còn `shipment.delivered_at` = 2018-01-09 19:35:24. Hai nguồn lệch nhau. Policy `data_sources` quy định dữ liệu vận chuyển (shipment) có thẩm quyền hơn bản ghi order, nên tôi chọn shipment và ghi `data_conflicts`: `field` = `delivery_date`, `sources` = `order`, `shipment`, `selected_source` = `shipment`, `resolution_code` = `SHIPMENT_TRACKING_AUTHORITATIVE`.
- Tính toán: ngày hẹn là 2017-12-18; ngày giao theo shipment là 2018-01-09, trễ 22 ngày lịch (khớp lời khách); theo order thì trễ 21 ngày. Seller bàn giao cho hãng lúc 2017-11-29 18:59:01, sớm hơn `shipping_limit_date` muộn nhất (2017-12-04 03:31:44), nên lỗi thuộc hãng vận chuyển (`carrier_loggi`), không phải seller.
- Kết luận: `late_delivery_logistics`, `action_required`, hoàn 14,10 BRL (tổng `freight_value`, entity là `order_id`), confidence 0,88 (thấp hơn 0,92 của các case không có xung đột, vì có hai nguồn bất đồng).
- Điều đáng chú ý: kết luận loại lỗi (logistics) và việc đơn trễ đều không phụ thuộc nguồn nào được chọn; chỉ số ngày trễ khớp lời khách khi dùng shipment (22), nên lựa chọn theo policy cũng khớp với phản ánh của khách.

### 3.3 Một case bạn làm sai hoặc không chắc

**`L3A_MOCK_017`** (lần chạy `final`, `outputs/L3A_MOCK_017.json`). Đây là case tôi không chắc, không phải case tôi biết là sai.

- Lời khách: "Why do I see more than one charge for order 27e4b27a4dcfd36a9ef0fdfb2fd1d476? Refund the extra." Khách đòi hoàn khoản "thừa".
- Agent, tool và ref: `order-agent` gọi `get_order` (`ev_MOCK_H0PU_czCXFq8iA6rpV2N6eCZgGSbNWP6`) và `get_order_items` (`ev_MOCK_9s2RIvxyNa8zaKRp03yiJxK66YPO-lSX`); `payment-agent` gọi `get_payments` (`ev_MOCK_r85btL3ElUNZB8jTyFwnnLnGfKpMQLJQ`); `policy-agent` gọi `get_policy("payments")` (`ev_MOCK_DDjic2l_hTZzwFFyTw9FfZYkRjtlwZlw`).
- Dữ liệu: có 2 lần capture 8,49 BRL và 147,33 BRL với hai `authorization_id` khác nhau (tổng 155,82). Item có giá 125,90 và phí ship 29,92 (tổng 155,82). Tổng capture bằng đúng tiền hàng + phí ship. Policy `payments`: nhiều capture là hợp lệ khi tổng bằng giá cộng ship; chỉ coi là trùng khi cùng `authorization_id` và cùng số tiền (ở đây khác cả hai).
- Kết luận: `valid_split_payment`, `no_action`, hoàn 0 BRL, confidence 0,92, `resolution_actions` rỗng. Khách đòi hoàn nhưng dữ liệu cho thấy không có khoản thu thừa.
- Vì sao tôi không chắc:
  1. Confidence 0,92 có thể quá cao. Tôi chỉ có một nguồn (policy), chưa gọi `get_refunds` để chắc chắn không có hoàn tiền nào đã xử lý, và không có đáp án để đối chiếu. Điểm hiệu chỉnh (calibration) phạt confidence cao khi kết luận sai.
  2. Code của tôi để `resolution_actions` rỗng cho hầu hết case `no_action` (trừ `refund_pending` trong hạn, có hành động `INFORM_CUSTOMER_EXPECTED_DATE`), nên khách đòi hoàn tiền nhưng không nhận được hành động nào (ví dụ giải thích rằng hai lần trừ tiền là hợp lệ). Tôi không biết scorer có kỳ vọng một hành động ở đây hay không.
  3. Khoản 8,49 BRL rất nhỏ so với 147,33 BRL; tôi không có evidence nào giải thích vì sao khoản trừ được chia như vậy.
- Sẽ sửa thế nào: nếu có thêm thời gian, gọi `get_refunds` để loại trừ hoàn tiền đã có, hạ confidence xuống khoảng 0,8 cho nhóm `valid_split_payment` mà khách vẫn khiếu nại, và thêm hành động như `INFORM_CUSTOMER_SPLIT_PAYMENT_VALID`. Tôi không sửa vì các thay đổi này làm đổi code sau lần `final` và chưa có bằng chứng định lượng rằng chúng cải thiện điểm.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Trong lần chạy `final`, 100 case chia gần đều theo loại (mỗi loại trong 10 loại có 9 case, `canceled_order_paid` có 10), và mỗi tình huống tiêm (trùng capture, thu thừa, xung đột ngày giao, refund `failed`) có dạng dữ liệu rõ ràng, nên luật của tôi khớp tay các case đã kiểm. Số liệu của tôi không cho biết độ chính xác trên dữ liệu thật, nơi các loại vấn đề không phân bố đều và dữ liệu mờ hơn. Luật hoàn tiền cũng đơn giản hơn thực tế (hoàn toàn bộ số đã capture, hoặc tổng `freight_value`). |
| Lời khiếu nại sinh từ mẫu câu | `read_claim` trong `workflow.py` đọc ý định bằng từ khoá (ví dụ `twice`, `more than the price`, `haven't received my refund`). Nó chỉ hoạt động vì lời khiếu nại sinh từ một số mẫu câu cố định bằng tiếng Anh. Với khiếu nại thật (nhiều ngôn ngữ, mơ hồ, nhiều vấn đề trong một tin nhắn), từ khoá sẽ bỏ sót hoặc chọn sai nhánh; khi không khớp từ khoá nào, code chỉ rơi về nhánh kiểm tra thanh toán. Tôi không đo được tỷ lệ phân loại sai trên lời khách thật. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi tiêm là độc lập theo xác suất `F` trên mỗi lời gọi, còn hệ thống thật hay lỗi theo cụm (cả một dịch vụ ngừng hoạt động). Mỗi điều kiện tôi chỉ đo một lần: `retries` ở `fault=0.05` là 27 so với dự đoán khoảng 18, và `failures` ở `fault=0.2` là 4 so với dự đoán khoảng 2,7. Với số đo đơn lẻ như vậy tôi không kết luận được chắc về ngưỡng `fault` mà retry thôi hiệu quả. |
| Chấm bằng scorer so với đáp án có sẵn | Tôi không có đáp án, chỉ đối chiếu kết quả với policy bằng cách tính tay một số case. Điểm scorer cao chỉ cho thấy kết quả khớp đáp án sinh sẵn, không cho thấy nhân viên chăm sóc khách hàng đồng ý. Các lựa chọn của tôi không có căn cứ trong đề (ví dụ `resolution_actions` rỗng cho hầu hết case `no_action`, `entity_id` của refund line khi thu thừa, confidence 0,92) chỉ được biết đúng hay sai sau khi chấm. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **AI:** Claude Code (mô hình Claude Sonnet 5.5, trong VS Code). Việc AI làm: đọc tài liệu của repo và tổng hợp thành `PROJECT_GUIDELINE.md`; đề xuất và viết `src/student_agent/workflow.py` (coordinator, các agent chuyên trách, verifier, trace); soạn `ARCHITECTURE.md`; soạn nội dung báo cáo này; phân tích dữ liệu và kết quả chạy tôi dán lại. Việc tôi làm: chạy các lệnh trên máy mình (cài đặt, tải dữ liệu, `run`, `validate`, `simulate`, `pytest`, `package`, `verify`), quyết định điều kiện và thứ tự thí nghiệm, tự commit dự đoán trước lần chạy `fault=...` đầu tiên, và duyệt từng thay đổi file trước khi AI ghi. Ngoại lệ: sau khi tôi đồng ý, Claude Code đã tự chạy lệnh xoá 3 file tạm `probe.txt`, `probe_raw.txt`, `summary.txt`.
- **Tài liệu đã đọc:** `README.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, `CHECKPOINTS.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `report/individual/TEMPLATE.md`, `contracts/schemas/l3a-output-v2.schema.json`, `contracts/schemas/trace-event-v1.schema.json` và `contracts/scoring/scoring-policy-v2.json`.
- **Người đã trao đổi:** không có ghi nhận trao đổi ý tưởng với người khác trong quá trình làm bài này.

## 6. Bonus (nếu làm)

**MCP Apps: đã làm.** Code, test và README nằm trong `advanced/mcp_apps/`:

- Server `case-review`: `advanced/mcp_apps/case_review_server.py`, UI HTML tự chứa `advanced/mcp_apps/review.html`. Tool `review_case` (gắn `ui://case-review/review.html`), `flag_case` (`visibility=["app"]`, idempotent, ghi `review/flags.jsonl`, không sửa `outputs/`), `list_cases`, `list_flagged`.
- Test bằng client in-process (`from mcp import Client`): `advanced/mcp_apps/test_case_review.py`, kết quả `11 passed`. Các test kiểm tra: metadata UI của tool, MIME `text/html;profile=mcp-app`, `review_case` phát hiện evidence ref không có `tool_result_consumed`, `case_id` như `../secrets` bị từ chối, `flag_case` đánh dấu hai lần chỉ tạo một dòng.
- Demo trong host `basic-host` của repo `modelcontextprotocol/ext-apps`: tôi duyệt 3 case (`L3A_MOCK_021`, `L3A_MOCK_007`, `L3A_MOCK_062`) và đánh dấu cả 3. Ảnh: `advanced/mcp_apps/screenshots/review-021.png`, `review-021-timeline.png` (UI case 021) và `flag-duplicate.png` (bấm đánh dấu lần hai, UI báo "Đã có cờ này từ trước, không tạo dòng mới", `review/flags.jsonl` vẫn một dòng cho case đó).
- Giới hạn của demo: cả 3 cờ dùng lý do mặc định `LOW_CONFIDENCE` của ô chọn, nên chỉ chứng minh cơ chế đánh dấu, không phải đánh giá nghiệp vụ (case 021 có confidence 0,88, không thấp). Ngưỡng gợi ý duyệt trong `review_hints` (confidence dưới 0,7, hoàn từ 100 BRL) là số tôi chọn, đề không quy định.
- Khi chạy với host, tôi phải sửa nhánh `--http` của server (chế độ stateless, JSON và CORS cho `http://localhost:8080`) vì lần đầu host báo `Failed to connect to any servers`.

**AG-UI: đã làm.** Code, test và README nằm trong `advanced/agui/`:

- Lớp quan sát (không sửa `solve_case`): `advanced/agui/agui_observing.py`. `ObservingGateway` biến mỗi lời gọi MCP thành `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`, `TOOL_CALL_RESULT`; kết quả chỉ mang `ok`, `evidence_ref`, `domain`, `found`, `retries`, không mang dữ liệu khách hàng. `ObservingTrace` ghi trace như cũ rồi phát `STEP_*` và `STATE_DELTA` (`add /timeline/-`).
- Backend SSE: `advanced/agui/agui_app.py` (`POST /agent`). Chạy `solve_case` của bài chính trong một `asyncio.Task`; lỗi của solver thành `RUN_ERROR`; đóng kết nối thì huỷ tác vụ. Trace của demo ghi vào `traces/agui-trace.jsonl`, không trộn vào trace nộp bài.
- Chat: `advanced/agui/agui_chat.py`, trả lời chỉ từ output đã có bằng luật từ khoá, không dùng LLM.
- Giao diện hai khung: `advanced/agui/index.html`, tự parse SSE từ `fetch` và tự áp JSON Patch.
- Test: `advanced/agui/test_agui.py`, kết quả `9 passed`. Các test kiểm tra: thứ tự sự kiện (`RUN_STARTED` đầu, đúng một `RUN_FINISHED` hoặc `RUN_ERROR` cuối, `TEXT_MESSAGE_*` và `TOOL_CALL_*` đủ bộ, `STEP_*` khớp tên); replay `STATE_SNAPSHOT` và `STATE_DELTA` ra `status="done"`, `output.case_id` đúng, timeline có đủ 5 loại event bắt buộc; câu hỏi tiếp theo cùng `threadId` được trả lời từ output và không gọi lại MCP; solver ném `NotImplementedError` thì stream kết thúc bằng `RUN_ERROR`; dữ liệu khách không lọt vào sự kiện; một lời gọi bị retry vẫn hoàn tất.
- Demo: chạy mock server với lỗi tiêm và backend `agui_app.py`, điều tra `L3A_MOCK_021` bằng `solve_case` thật. Ảnh: `advanced/agui/screenshots/timeline.png` (5 step và 5 lời gọi MCP, trace đến `verification_completed`), `advanced/agui/screenshots/chat.png` (hỏi "Hoàn bao nhiêu?", "Ai chịu trách nhiệm?", "Bằng chứng nào?", trả lời khớp `outputs/L3A_MOCK_021.json`), `advanced/agui/screenshots/retry.png` (lời gọi `get_order_items` có nhãn `retry x1` mà lần điều tra vẫn hoàn tất, kết luận không đổi).
- Khác với đề: đề gợi ý demo bằng `--fault-rate 0.05`; ở mức đó lần điều tra đầu tiên của tôi không gặp retry nào, nên ảnh `retry.png` chụp với `--fault-rate 0.2`.
- Hạn chế: test dùng nguồn bằng chứng giả và solver giả, còn `solve_case` thật chỉ được kiểm bằng demo thủ công. Chat dùng luật từ khoá nên chỉ hiểu một số cách hỏi. Trạng thái thread lưu trong bộ nhớ, mất khi khởi động lại backend. Chỉ gửi `STATE_SNAPSHOT` ở đầu lần chạy.
