# Kiến trúc Baggage Assistant

[Baggage Assistant](../src/flight_baggage_agent/application/orchestrators/baggage_assistant.py) điều phối hội thoại và tư vấn chuẩn bị hành lý theo chuyến đi. [Baggage Agent](../src/flight_baggage_agent/application/orchestrators/baggage_agent.py) quản lý kiện, tính hạn mức và đối chiếu quy định vận chuyển. Khi hành khách hỏi một món vừa được gợi ý có thể mang trong hành lý xách tay hay không, Assistant chuyển câu hỏi cho Baggage Agent và dùng kết quả để trả lời trong cùng phiên.

Mở phiên tư vấn bằng [`flight-baggage-assistant`](../README.md#baggage-assistant). [CLI của Assistant](../src/flight_baggage_agent/interfaces/cli/assistant.py) khởi tạo model điều phối và Baggage Agent. Hàm `build_assistant` nhận cổng `Partners` từ ứng dụng. Khi chưa gắn cổng này, các công cụ đối tác được ẩn và Assistant vẫn có thể gọi Baggage Agent. Dữ liệu mô phỏng chỉ dùng trong kiểm thử.

## Hai chiều giao tiếp

```mermaid
flowchart LR
    User["Hành khách"] --> Ask["BaggageAssistant.ask"]
    Ask <--> Model["Model điều phối"]
    Ask -->|load_skill| Skills["Hướng dẫn nghiệp vụ"]
    Ask -->|consult_baggage_agent| Core["BaggageAgent"]
    Ask -->|weather, travel, food, news| Port["Partners"]
    Port <--> Peers["Nhà cung cấp đang khả dụng"]
    Core --> Data["Kho quy định và phiên hành lý"]
    Caller["Nhóm gọi"] -->|baggage_agent, baggage_check, baggage_allowance| Check["BaggageAssistant.check"]
    Caller -->|baggage_packing_advice| Advice["BaggageAssistant.advise"]
    Advice <--> Model
    Advice --> Skills
    Advice --> Port
    Advice --> Core
    Check --> Core
```

| Điểm vào | Ai sử dụng? | Kết quả |
| --- | --- | --- |
| `ask(question, state, images=...)` | Ứng dụng hội thoại với hành khách. Model có thể trả lời ngay, hỏi thêm hoặc chọn công cụ. | `AssistantReply.message` là lời tư vấn cuối. `answer` giữ kết quả chuyên môn cuối được chấp nhận nếu có. `facts` chứa các phản hồi đối tác được chấp nhận trong lượt. |
| `check(question, state, images=..., capability=...)` | Ứng dụng cần dịch vụ hành lý trực tiếp. Gọi thẳng Baggage Agent, bỏ qua model điều phối và việc tìm đối tác. | `Answer` đã qua kiểm tra hoặc lỗi để ứng dụng gọi xử lý. Mặc định kiểm tra tổng hợp qua `baggage_agent`. Chọn `baggage_check` hoặc `baggage_allowance` để giới hạn phạm vi từng lượt. |
| `advise(question, state, via=..., trace_id=...)` | Nhóm khác cần tư vấn theo chuyến đi. Dùng chung vòng điều phối với `ask`, lọc các Agent đã tham gia yêu cầu. | Lời tư vấn, câu hỏi làm rõ nếu cần, kết quả đối tác và căn cứ chuyên môn. |

**Khi nhóm 2 gọi nhóm khác**, điều phối tự soạn câu hỏi. Backend tìm bên cung cấp công cụ, gửi câu hỏi và chuyển nội dung nhận được về cho model.

**Khi nhóm khác hỏi nhóm 2**, [hợp đồng v1](../contracts/v1/README.md) công bố bốn mã dịch vụ. Travel có thể gửi lịch đi bộ và hỏi `baggage_packing_advice`. Assistant vẫn được hỏi Weather, Food hoặc một nhà cung cấp du lịch khác. Khi khách hỏi tiếp về một vật cụ thể hoặc cân nặng còn dư, nhóm gọi có thể đổi sang `baggage_check` hoặc `baggage_allowance` và giữ hội thoại.

[`answer_request`](../src/flight_baggage_agent/interfaces/broker/baggage_handler.py) nhận payload, bên gửi, trace và một `AssistantSession` do bên tích hợp quản lý. Kết quả tách `contributors` (dịch vụ cung cấp ngữ cảnh trong lượt) khỏi `sources` (căn cứ chuyên môn). `mock` đánh dấu phản hồi có sử dụng đối tác mô phỏng. Đây là điểm ghép bằng Python. Kết nối Broker thật chưa được nghiệm thu.

Lệnh [`flight-baggage-agent`](../README.md#baggage-agent) mở phiên trực tiếp với Baggage Agent để gửi ảnh, tra cứu quy định và quản lý các kiện hành lý.

## Ai quyết định điều gì?

[System prompt](../src/flight_baggage_agent/application/skills/assistant.md) chung của lớp điều phối gồm hai câu. Khi tư vấn cho nhóm khác, `advise` bổ sung hướng dẫn bảo vệ dữ liệu, giữ căn cứ và dùng `ask_for_details` khi cần hỏi thêm.

> Bạn là nhân viên tư vấn hành lý hàng không. Bạn hỗ trợ hành khách chuẩn bị hành lý phù hợp với chuyến đi và kiểm tra các điều kiện vận chuyển hàng không.

**Model** đọc câu hỏi và ngữ cảnh, chọn công cụ, đặt câu hỏi cho từng Agent rồi đọc kết quả trước khi quyết định bước tiếp theo. Khi đã đủ thông tin, model tự viết câu trả lời. Backend trả nguyên văn nội dung hợp lệ qua `AssistantReply.render()`.

**Backend** dựng danh sách công cụ khả dụng, kiểm tra tham số, thực thi lời gọi, nối phiên, đối chiếu mã tin nhắn và giới hạn số vòng. Một bước có thể chứa nhiều lời gọi. Backend hiện thực thi lần lượt theo thứ tự model đưa ra. Trong chế độ `parallel`, Baggage Agent đọc và đối chiếu tài liệu theo từng vấn đề.

### Skill được nạp khi có nhu cầu

Backend đưa tên và mô tả các skill khả dụng vào `load_skill(name)`. Model đọc phần hướng dẫn chi tiết khi gọi công cụ này. Backend kiểm tra lại điều kiện lúc nạp và ẩn skill đã nạp trong lượt. Điều kiện hiển thị nằm trong [assistant_skills.py](../src/flight_baggage_agent/application/queries/assistant_skills.py).

| Skill | Tình huống sử dụng | Khi nào xuất hiện? |
| --- | --- | --- |
| [advise-passenger](../src/flight_baggage_agent/application/skills/advise-passenger/SKILL.md) | Khách bổ sung thông tin, thay đổi ý định, so sánh phương án hoặc hỏi tiếp về món đã nhắc. | Luôn có ở đầu lượt. |
| [advise-baggage-preparation](../src/flight_baggage_agent/application/skills/advise-baggage-preparation/SKILL.md) | Chọn đồ theo điểm đến, thời gian ở lại, thời tiết và hoạt động. | Có `weather` hoặc `travel`. |
| [assess-travel-purchases](../src/flight_baggage_agent/application/skills/assess-travel-purchases/SKILL.md) | Chọn quà mang về, cân nhắc bao bì, khối lượng và chặng thực sự mang món đó. | Có `food`. |

Cả `ask` và `advise` đều áp dụng bảng này sau khi lọc nhà cung cấp. Ví dụ, nếu chỉ nhóm thời tiết hoạt động, model thấy hai skill đầu. Nếu tất cả đối tác đều vắng mặt, model vẫn có thể nạp `advise-passenger` và gọi `consult_baggage_agent`. Riêng `news` không mở thêm skill.

### Công cụ Agent nhận một câu hỏi

[Mô tả công cụ](../src/flight_baggage_agent/application/queries/assistant_tools.py) gồm chức năng trong bảng và câu “Hãy nhập câu hỏi hoàn chỉnh để sử dụng.” Mỗi công cụ Agent nhận duy nhất trường `question`. Ở luồng liên nhóm, `ask_for_details` kết thúc lượt với câu hỏi cần chuyển về cho bên gọi. Backend tự chọn địa chỉ và tạo mã tin nhắn.

| Công cụ | Chức năng | Capability nhận diện theo thứ tự ưu tiên | Nhóm trong demo |
| --- | --- | --- | --- |
| `consult_baggage_agent` | Kiểm tra vật phẩm, quản lý hành lý và tra cứu quy định hàng không. | Gọi Baggage Agent trong tiến trình | 2 |
| `weather` | Cung cấp dự báo thời tiết theo địa điểm và thời gian. | `forecast`, `rainfall_risk` | 13 |
| `travel` | Cung cấp thông tin điểm đến, hoạt động và gợi ý lịch trình du lịch. | `destination_info`, `build_itinerary`, `travel_plan`, `plan_trip` | 4, 5, 9 |
| `food` | Gợi ý đặc sản địa phương để mang về làm quà. | `food_recommendation`, `suggest_dish` | 8 |
| `news` | Tìm tin tức và thông báo mới theo chủ đề. | `news_search` | 10 |

Các số nhóm và tên Agent trong [dữ liệu mẫu](../tests/fixtures/messages/assistant-partners.json) phục vụ thử nghiệm. [Bộ chọn dịch vụ](../src/flight_baggage_agent/application/queries/assistant_services.py) xét capability và tình trạng hoạt động. Một đối tác cần có `online` và `healthy` cùng đúng, `expires_at` còn hạn và `agent_id` khác `team_2_baggage`.

Với `advise`, đường gọi `via` chứa các bên đã chuyển yêu cầu, bên gửi và nhóm 2. Không gọi lại một ID đã có trên đường này. Khi đủ bốn ID, các công cụ đối tác được ẩn. Assistant vẫn có thể gọi Baggage Agent trong cùng tiến trình.

Mỗi vòng, backend cập nhật lại danh sách công cụ và kiểm tra tình trạng lần nữa ngay trước khi gửi. Khi nhiều nhóm cùng cung cấp một dịch vụ, backend ưu tiên bên vừa trò chuyện về dịch vụ đó, sau đó xét thứ tự capability và `agent_id`. Nếu bên được chọn mất kết nối hoặc phản hồi sai, backend có thể thử bên khả dụng tiếp theo. Khi không còn bên phù hợp, model nhận lỗi của công cụ để quyết định tiếp.

## Một cuộc trò chuyện nhiều lượt

Sơ đồ minh họa một đường đi có thể xảy ra. Model cũng có thể hỏi khách về ngày đi ngay từ đầu. Ngày và dự báo bên dưới là dữ liệu giả lập.

```mermaid
sequenceDiagram
    participant U as Hành khách
    participant A as Baggage Assistant
    participant W as Weather Agent
    participant B as Baggage Agent
    U->>A: Mình bay ra Hà Nội chơi, mang gì cho gọn nhỉ?
    A->>W: Thời tiết Hà Nội sắp tới thế nào?
    W-->>A: Bạn muốn xem dự báo từ ngày nào đến ngày nào?
    A-->>U: Bạn ở Hà Nội từ ngày nào đến ngày nào?
    U->>A: Từ 2 đến 4 tháng 1 năm 2027.
    A->>W: Hà Nội từ 02/01/2027 đến 04/01/2027 có mưa không?
    W-->>A: Dự báo có mưa, khoảng 14–19°C.
    A-->>U: Mang áo khoác nhẹ, giày đế bám và ô gấp nhé.
    U->>A: Ô của mình đầu nhọn bọc kim loại, cho vào ba lô xách tay được không?
    A->>B: Ô gấp đầu nhọn bọc kim loại trong ba lô xách tay trên chuyến bay đến Hà Nội cần kiểm tra điều kiện gì?
    B-->>A: Kết quả đối chiếu hoặc câu hỏi làm rõ
    A-->>U: Tư vấn riêng về chiếc ô theo căn cứ hiện có
```

Weather Agent có thể hỏi lại bằng văn bản như khi trò chuyện với người dùng. Nếu lịch sử đã có ngày, điều phối có thể trả lời Weather ngay trong lượt. Nếu chưa biết, model hỏi khách và dùng dữ kiện bổ sung ở lượt sau. Chuỗi tin nhắn này dùng chung cơ chế cho mọi dịch vụ.

Với câu hỏi tiếp theo về chiếc ô, thông tin mưa giải thích vì sao khách muốn mang ô. Baggage Agent kiểm tra điều kiện vận chuyển dựa trên kho quy định. Ngày ở Hà Nội chưa xác định được ngày bay hoặc hãng khai thác.

## Ngữ cảnh nằm ở đâu?

Ứng dụng tạo một `AssistantSession` riêng cho mỗi hội thoại và dùng lại đối tượng đó khi khách hỏi tiếp. Trạng thái hiện nằm trong bộ nhớ của tiến trình.

| Phạm vi | Dữ liệu giữ lại | Dữ liệu được chuyển tiếp |
| --- | --- | --- |
| Hành khách và điều phối | `history` giữ tối đa 5 cặp câu hỏi và câu trả lời gần nhất. | Model nhận lịch sử theo vai trò người dùng và trợ lý, ngày hiện tại, số lượt, câu hỏi mới, số ảnh và bản tóm tắt hành trình, các kiện hành lý và số lượt kiểm tra của Baggage Agent. |
| Điều phối và các công cụ | `exchanges` giữ tối đa 10 cặp hỏi đáp công cụ còn hạn trong 5 lượt gần nhất. | Model thấy tên công cụ, lượt, câu hỏi và nội dung trả về. Với đoạn dài hơn 2.000 ký tự, giữ phần đầu và cuối để còn thấy câu hỏi bổ sung. |
| Baggage Agent | `state.core` là `Session` riêng gồm hành trình, kiện, lịch sử chuyên môn, bộ nhớ nguồn và ảnh. | Nhận câu hỏi do model chọn và ảnh của lượt hiện tại nếu có. Khi thành công, model điều phối đọc `Answer.render()`, gồm nội dung và nguồn đi kèm. |
| Từng đối tác | `conversations` lưu mã hội thoại, mã phản hồi gần nhất và lượt dùng theo dịch vụ, tách theo `agent_id`. | Đối tác nhận câu hỏi mới và thông tin nối phiên. Backend không tự chuyển toàn bộ lịch sử khách, ảnh hay hội thoại với nhóm khác. |

Ví dụ, sau câu “Mình bay Vietjet từ Hà Nội về Đà Nẵng, mua gì về làm quà nhỉ?”, khách có thể hỏi tiếp “Vé có 7 kg xách tay, đồ mình đang 6,2 kg rồi, thêm hộp chè lam nửa ký có ổn không?”. Điều phối có thể dùng hãng và chặng đã biết để hỏi Baggage Agent mà không cần gọi lại `food`. Nếu nửa ký đã tính cả hộp thì tổng là 6,7 kg, còn 0,3 kg theo hạn mức khách nêu. Phép tính này chỉ trả lời phần khối lượng. Việc áp dụng quy định cho vật phẩm và chuyến bay cần đối chiếu riêng.

### Nối đúng phiên giữa các nhóm

[Cổng Partners](../src/flight_baggage_agent/application/ports/partners.py) có hai phương thức, `health()` để tìm dịch vụ và `query(endpoint, request)` để hỏi một bên cung cấp. `Request` và `Reply` dùng phiên bản nội bộ `"1"`. Nội dung nghiệp vụ là văn bản tự nhiên trong `question` và `text`. Câu trả lời và câu hỏi ngược đều đi qua `text`.

| Trường | Quy tắc |
| --- | --- |
| `conversation_id` | Dùng lại khi hỏi tiếp cùng một Agent trong phiên khách. Chuyển sang Agent khác thì dùng phiên riêng của bên đó. |
| `trace_id` | Chung cho các trao đổi với đối tác trong một lượt khách. Lượt khách tiếp theo có mã mới. |
| `message_id` | Mỗi tin nhắn có mã riêng. |
| `reply_to` | Yêu cầu đầu tiên để trống. Yêu cầu sau trỏ đến phản hồi trước của chính đối tác. Phản hồi trỏ về yêu cầu đang chờ. |
| `timestamp`, `expires_at` | Thời gian có múi giờ. Phản hồi có thể có hạn sử dụng. Backend loại kết quả đã hết hạn khi nhận và khi dựng lại ngữ cảnh công cụ. |

Backend đối chiếu phiên bản, bên trả lời, hội thoại, lượt và yêu cầu trước khi nhận nội dung. Mã hội thoại cũ được dọn khi đối tác không còn xuất hiện trong 5 lượt gần nhất. Assistant có kiểm tra một số mẫu định danh và URL trong câu hỏi gửi ngoài. Khi dùng dữ liệu thật vẫn cần kiểm soát dữ liệu cá nhân ở lớp tích hợp.

### Thay đổi trạng thái hành lý

Điều phối có thể chuyển nguyên câu của khách hoặc soạn câu riêng cho Baggage Agent. Backend chạy trên bản sao của phiên chuyên môn. Nếu câu do model viết lại làm thay đổi danh sách kiện, backend loại thay đổi và yêu cầu chuyển nguyên văn ý của khách. Có thêm kiểm tra một số trường hợp tự suy hạng vé.

Mỗi lượt làm việc trên bản sao của `AssistantSession`. Khi ghi lại, backend so sánh `revision` dưới khóa. Nếu một lượt khác đã cập nhật phiên, kết quả đến muộn không ghi đè dữ liệu mới. Cơ chế này áp dụng trong cùng đối tượng điều phối. Khi triển khai nhiều tiến trình cần xử lý phiên ở tầng lưu trữ chung.

## Kết quả chuyên môn và xử lý lỗi

- **Kiểm tra nguồn.** Baggage Assistant yêu cầu Baggage Agent bật `strict=True`. `kind=policy` đánh dấu câu trả lời về quy định có trích dẫn. Giá trị này không biểu thị khách được phép mang vật phẩm. Các loại khác gồm `clarify`, `insufficient`, `calculation` và `inventory`. Bản `draft` bị loại.
- **Trả lời khách.** Lời khuyên soạn đồ có thể kết thúc mà không trích nguồn. [Bộ kiểm tra](../src/flight_baggage_agent/application/queries/assistant_tools.py) phát hiện mã trích dẫn chưa được cấp trong lượt và một số dạng kết luận thiếu căn cứ. Kiểm tra theo mẫu vẫn có thể bỏ sót diễn giải sai. Dự báo, tin tức và gợi ý từ đối tác chỉ bổ sung ngữ cảnh.
- **Công cụ gặp lỗi.** Backend trả lỗi cho model nếu tham số sai, câu hỏi trùng trong lượt hoặc không lấy được kết quả hợp lệ. Model có thể đổi câu hỏi, hỏi khách hoặc trả lời với dữ kiện còn dùng được.
- **Tổng hợp bị gián đoạn.** Khi còn lượt phục hồi, backend chuyển lại kết quả đã có cho model. Nếu vẫn thiếu câu trả lời hợp lệ, `advise` báo lỗi để tầng tích hợp xử lý và giữ nguyên phiên. Với `ask`, khách nhận thông báo thử lại. Phiên vẫn có thể lưu kết quả chuyên môn hoặc phản hồi đối tác đã được chấp nhận. Khi chưa nhận kết quả nào và lượt thất bại, phiên giữ nguyên.

| Giới hạn mặc định của `ask` | Giá trị |
| --- | --- |
| Câu hỏi của khách và câu hỏi cho từng Agent | Tối đa 12.000 ký tự mỗi câu, từ chối nội dung trống |
| Chọn công cụ | 4 vòng, tối đa 6 lời gọi trong một vòng |
| Câu hỏi trong một lượt khách | Tối đa 4 câu cho dịch vụ ngoài và 2 câu cho Baggage Agent. Một câu dịch vụ ngoài có thể thử nhiều nhà cung cấp. |
| Tổng hợp và phục hồi | Sau vòng công cụ cuối vẫn có một bước chỉ trả lời bằng văn bản. Có thêm 1 lần phục hồi cho cả lượt. |
| Thời gian | Sau 300 giây, backend ngừng bắt đầu bước mới. Lớp kết nối cần tự giới hạn thời gian chờ của từng yêu cầu đang chạy. |

## Kiểm thử với đối tác mô phỏng

[Chương trình kiểm thử](../scripts/demo/assistant.py) dùng `SamplePartners` và cố định ngày của điều phối ở 30/12/2026 để chạy dữ liệu mẫu. Có thể chọn các ca sau bằng `--case`.

| Ca | Điều cần quan sát |
| --- | --- |
| `none`, `one-13`, `many` | So sánh công cụ khi không có nhóm ngoài, chỉ có Weather hoặc có nhiều nhóm. Dùng thêm `--compare` để đặt cùng một câu hỏi cho các ca được chọn. |
| `one-4`, `one-5`, `one-8`, `one-9`, `one-10`, `one-13` | Bật riêng từng nhóm. `--case one` chạy cả sáu ca độc lập và phát sinh nhiều lượt gọi model. |
| `follow-up` | Khách hỏi thời tiết rồi bổ sung ngày. Kiểm tra câu hỏi gửi ra ngoài và cách nối phiên nếu đối tác hỏi lại. |
| `direct` | Khách hỏi về pin dự phòng xách tay rồi chuyển sang ký gửi. Kiểm tra model có giữ nguyên vật, thông số và chặng hay không. |
| `new-bag` | Khách tạo kiện, hỏi giả định bỏ bớt đồ rồi yêu cầu đọc lại kiện thực tế. Kiểm tra danh sách đã lưu. |

Sau khi [cài đặt](../README.md#cài-đặt), chạy một ca mẫu hai lượt. Lệnh đầu **gọi OpenRouter có tính phí**. Lệnh thứ hai chỉ đọc tệp đã ghi và tạo báo cáo tại máy.

```bash
LLM_MODEL=deepseek/deepseek-v4.1-flash uv run --env-file .env \
  python -m scripts.demo.assistant --run-model --case follow-up --report tmp/assistant-demo
uv run python -m scripts.demo.assistant_report tmp/assistant-demo
```

Mở `tmp/assistant-demo/index.html` hoặc `results.md`. Mỗi tệp JSON tương ứng một lượt khách. Đọc `decision` để xem model chọn công cụ nào, `partner` hoặc `expert` để đối chiếu nội dung gửi và nhận, `observation` để biết model thực sự nhìn thấy gì, sau cùng là `result`. Với Baggage Agent, `expert.received.render` chứa toàn bộ câu trả lời đã kết xuất khi có kết quả. Phần này giúp phân biệt nội dung chuyên môn với lời tư vấn cuối cùng.

`--report` chỉ áp dụng cho ca mẫu, không dùng cùng `--chat` hoặc `--question`. Giữ báo cáo ngoài Git. [Unit test điều phối](../tests/unit/application/test_baggage_assistant.py) kiểm tra chọn công cụ, nối phiên, đổi đối tác, tách dữ liệu giữa khách, bảo vệ kiện, phục hồi lỗi và xuất báo cáo mà không gọi model thật.

## Điểm bàn giao tích hợp

| Phạm vi | Cần đối chiếu |
| --- | --- |
| Hệ thống · Mạnh | Ghép `answer_request` với worker, gắn `Partners` với discovery và giao nhận thật, giữ riêng phiên theo bên gửi. Kiểm tra luồng chờ phản hồi, 401, 403, gửi lặp, retry và ACK. |
| Nghiệp vụ và dữ liệu · Nhân, Huy | Kiểm tra từng kết luận chuyên môn cùng nguồn đúng chặng. Phân biệt gợi ý của đối tác với quy định vận chuyển. |
| Ứng dụng · Huệ | Kiểm tra chuyển dịch vụ giữa các lượt, hiển thị câu hỏi bổ sung, cờ mô phỏng và nguồn. |

Xem [hướng dẫn tích hợp](integration-guide.md) và [tiêu chí nghiệm thu](testing-and-acceptance.md).
