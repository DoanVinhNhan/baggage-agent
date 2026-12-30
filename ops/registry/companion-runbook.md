# Runbook - Registry Companion cho team_2_baggage

Runbook vận hành Registry Lifecycle Companion để giữ Agent `team_2_baggage` ở trạng thái ONLINE trên Agent Registry. Căn cứ: Hướng dẫn kết nối Agent Registry v1.7 (`human-doc/agent-registry-guide.pdf`). Thông tin Agent Card xem `agent-card.md`.

## 1. Companion làm gì và không làm gì

| Companion làm | Companion không làm |
| --- | --- |
| Re-register Agent Card bằng ownership credential | Không tự khởi động Agent |
| Gửi heartbeat khoảng 10 giây một lần (TTL khoảng 30 giây) | Không xin JWT từ Identity |
| Gọi Health URL local; chỉ heartbeat khi nhận HTTP 2xx | Không nhận hoặc xử lý message Broker |
| Thử unregister khi dừng bằng Ctrl+C (giữ nguyên card) | Không dùng file `.identity-secret` |

ONLINE chỉ xác nhận lease còn hiệu lực, không chứng minh nghiệp vụ hoạt động đúng.

## 2. Quy tắc bắt buộc

- Mỗi Agent ID chỉ chạy **một** Companion. Trước khi chạy, xác nhận trong nhóm rằng không có máy nào khác đang chạy Companion cho `team_2_baggage`.
- Không bấm **Hủy đăng ký** trên Dashboard để dừng Agent: nút này xóa card và ownership, không thu hồi Identity client.
- Không xóa Agent để tạo lại khi mất khóa; xem mục 8.
- Không commit, chụp màn hình, dán vào chat hoặc log nội dung file `.credential`, `.identity-secret`, Join Token hoặc JWT.
- Không nhập `https://pull.invalid` làm Health URL.

## 3. Thành phần và vị trí

Đường dẫn dưới đây là quy ước; mỗi máy tự chọn vị trí, miễn là **nằm ngoài repo**.

| Thành phần | Vị trí quy ước | Ghi chú |
| --- | --- | --- |
| Repo Agent | `<REPO_DIR>` | Chứa `apps/api/main.py` |
| Companion Kit | `<TOOLS_DIR>/registry-companion-kit/` | Ngoài repo |
| Agent Card JSON | `<SECRETS_DIR>/agent-team_2_baggage.json` | Ngoài repo |
| Ownership credential | `<SECRETS_DIR>/agent-team_2_baggage.credential` | Cùng thư mục với JSON |
| Identity client secret | `<SECRETS_DIR>/agent-team_2_baggage.identity-secret` | Companion không dùng |
| Health URL | `http://127.0.0.1:8010/health` | Chỉ bind local |
| Registry | `https://103-180-134-53.sslip.io` | Dashboard, `/docs`, `/v1/agents` |

`AGENT_CREDENTIAL_FILE` trong JSON là đường dẫn tương đối `agent-team_2_baggage.credential`, nên JSON và `.credential` phải nằm cùng thư mục. Nếu tách thư mục, sửa giá trị này trong JSON.

Companion Kit tải từ repo của nhóm Registry:

```text
https://raw.githubusercontent.com/HPHind110/agent-registry/main/downloads/registry-companion-kit.zip
```

## 4. Yêu cầu trước khi chạy

- Python 3.11+ và kết nối Internet.
- Đã cài Agent theo `apps/api/README.md` (`.venv`, `pip install -e ".[dev]"`, file `.env`).
- Có đủ file JSON và `.credential` trong `<SECRETS_DIR>`.

## 5. Thiết lập lần đầu

1. Giải nén toàn bộ `registry-companion-kit.zip` vào `<TOOLS_DIR>/registry-companion-kit/`.
2. Khởi động Agent từ `<REPO_DIR>`:

   ```powershell
   .\.venv\Scripts\python.exe apps/api/main.py
   ```

3. Mở cửa sổ PowerShell khác, kiểm tra health trả `status: ok` và `agent_id: team_2_baggage`:

   ```powershell
   Invoke-RestMethod "http://127.0.0.1:8010/health"
   ```

4. Chạy `registry-companion-start.cmd` (Linux: `sh ./registry-companion-start.sh`) trong thư mục Companion Kit.
5. Khi launcher hỏi:
   - Dashboard JSON path: `<SECRETS_DIR>/agent-team_2_baggage.json`
   - Agent health URL: `http://127.0.0.1:8010/health`
6. Launcher kiểm tra thành công thì lưu profile và chạy Companion. Giữ cửa sổ mở.
7. Xác nhận theo mục 7.

## 6. Vận hành hằng ngày

### Khởi động

1. Chạy Agent (`apps/api/main.py`) và kiểm tra `/health` trả 200.
2. Mở launcher đã lưu ở lần thiết lập đầu.
3. Xác nhận ONLINE theo mục 7.

Thứ tự bắt buộc: Agent trước, Companion sau. Companion không tự khởi động Agent.

### Dừng

1. Nhấn Ctrl+C ở cửa sổ Companion để Companion thử unregister (card và ownership được giữ).
2. Dừng Agent bằng Ctrl+C ở cửa sổ API.

### Đổi cấu hình

Khi đổi vị trí JSON hoặc Health URL: dừng Companion, mở launcher và chọn **New setup**, nhập lại thông tin.

## 7. Kiểm tra trạng thái

```powershell
$registry = "https://103-180-134-53.sslip.io"
Invoke-RestMethod "$registry/v1/agents/team_2_baggage" | Select-Object agent_id, status, last_heartbeat, lease_expires_at
foreach ($capability in "baggage_agent", "baggage_check", "baggage_allowance", "baggage_packing_advice") {
    Invoke-RestMethod "$registry/v1/agents?capability=$capability" | Select-Object agent_id, status
}
```

Đạt khi:

- `status` là `ONLINE`.
- `last_heartbeat` tăng khoảng 10 giây sau mỗi lần gọi lại.
- Discovery theo từng mã trong bốn capability trả về `team_2_baggage`.

| Trạng thái | Ý nghĩa |
| --- | --- |
| ONLINE | Lease còn hiệu lực, heartbeat chưa trễ |
| SUSPECT | Heartbeat bị trễ nhưng lease chưa hết |
| UNREACHABLE | Đã hết lease |
| UNREGISTERED | Agent đã unregister hoặc lease bị thu hồi qua quản trị |

## 8. Xử lý sự cố

| Hiện tượng | Nguyên nhân thường gặp | Cách xử lý |
| --- | --- | --- |
| Launcher báo health check thất bại | Agent chưa chạy, sai port hoặc sai path | Chạy Agent, kiểm tra `Invoke-RestMethod "http://127.0.0.1:8010/health"` |
| `/health` trả 503 | Một readiness check của Agent thất bại | Xem field `checks` trong body, sửa thành phần báo `fail` |
| SUSPECT / UNREACHABLE | Agent hoặc Companion đã tắt, mất mạng | Kiểm tra hai cửa sổ còn chạy, kiểm tra mạng, khởi động lại theo mục 6 |
| UNREGISTERED | Đã Ctrl+C Companion, hoặc Registry thu hồi lease (ví dụ sau khi cấp lại khóa) | Chạy lại Companion; Companion tự re-register |
| Registry trả HTTP 401 | Ownership credential sai hoặc đã bị thay | Kiểm tra đúng file `.credential`; nếu mất khóa, xem mục 9 |
| Heartbeat trả HTTP 409 | Lease cần re-register | Companion tự phục hồi khi đủ điều kiện; nếu lặp lại, dừng và chạy lại Companion |
| Discovery không thấy Agent | Agent không ONLINE hoặc sai capability | Kiểm tra mục 7 và danh sách capability trong `agent-card.md` |
| ONLINE nhưng không nhận message | Lỗi phía worker, JWT hoặc cấu hình Broker | Không thuộc Companion; kiểm tra worker Broker |

## 9. Mất hoặc lộ khóa

Nhắn riêng nhóm Registry kèm tên nhóm và Agent ID `team_2_baggage`. Không gửi khóa hiện có trong yêu cầu hỗ trợ.

- **Mất hoặc lộ ownership credential:** dừng Companion, xin file `.credential` thay thế, lưu đè tại vị trí cũ (hoặc sửa `AGENT_CREDENTIAL_FILE` trong JSON), chạy lại Agent và Companion, kiểm tra ONLINE. Khóa cũ mất hiệu lực.
- **Mất hoặc lộ Identity client secret:** nhờ Registry phối hợp Identity thay secret; cập nhật cấu hình xin JWT. Không cần thay ownership credential.
- **Mất cả hai khóa:** liên hệ Registry xử lý ownership trước.

Không cần Join Token mới và không xóa Agent để đăng ký lại. Re-register không cấp khóa mới.

## 10. Liên hệ hỗ trợ

Khi báo lỗi cho nhóm Registry, gửi: tên nhóm, Agent ID, thời điểm (UTC), thao tác đang làm, mã HTTP hoặc dòng lỗi. Che mọi chuỗi giống khóa trước khi gửi log hoặc ảnh chụp.
