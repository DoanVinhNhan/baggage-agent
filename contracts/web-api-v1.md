# Web API Contract v1 (Draft)

- **Phiên bản**: `1.0.0-draft`
- **Trạng thái**: Bản nháp đề xuất từ luồng Web App (Huệ) để thống nhất với Backend API (Mạnh).
- **Mục tiêu**: Khóa cấu trúc request/response cho `apps/web` dùng trên `MockAdapter` và làm chuẩn cho `apps/api` (`POST /api/v1/check`).
- **Quy ước chung**:
  - Thời gian theo chuẩn ISO 8601 UTC.
  - Mỗi request gửi tạo xử lý mới bắt buộc có `idempotency_key` để chống gửi trùng khi người dùng bấm đúp hoặc retry.
  - Giữ nguyên `raw_text` / `message` gốc để phục vụ kiểm toán.

## 1. Endpoint dự kiến

| Method   | Path               | Mô tả                                                                                                                    |
| -------- | ------------------ | -------------------------------------------------------------------------------------------------------------------------- |
| `POST` | `/api/v1/check`  | Gửi câu hỏi tự do, ảnh (tùy chọn), danh sách vật đã xác nhận hoặc câu trả lời bổ sung trong hội thoại. |
| `GET`  | `/api/v1/health` | Kiểm tra tình trạng sẵn sàng của API (không yêu cầu JWT, không lộ secret).                                      |

## 2. TypeScript Interface (Dùng trực tiếp cho `apps/web`)

```ts
export type BaggageType = "cabin" | "checked" | "unspecified";

export type IntentType =
  | "check_cabin_item"
  | "check_checked_item"
  | "check_cabin_baggage"
  | "check_checked_baggage";

/**
 * 6 trạng thái kết luận chính thức + 1 trạng thái trung gian xác nhận vật phẩm.
 */
export type DecisionStatus =
  | "allowed"
  | "conditional"
  | "prohibited"
  | "airline_approval_required"
  | "insufficient_info"
  | "manual_review"
  | "needs_confirmation";

export type EffectiveStatus =
  | "effective"
  | "expired"
  | "superseded"
  | "conflicting"
  | "unknown";

export interface ImageAttachmentInput {
  image_id: string;
  filename: string;
  mime_type: string;
  /** Base64 data URL hoặc URL tạm sau upload */
  content_ref: string;
}

export interface ConfirmedItemInput {
  item_id: string;
  raw_name: string;
  normalized_name?: string;
  quantity?: number;
  unit?: string;
  weight_kg?: number;
  volume_ml?: number;
  capacity_wh?: number;
  voltage_v?: number;
  capacity_mah?: number;
  dimensions_cm?: {
    length: number;
    width: number;
    height: number;
  };
  packaging?: string;
  selected: boolean;
}

export interface TripScope {
  airline?: string;
  operating_airline?: string;
  flight_number?: string;
  origin?: string;
  destination?: string;
  transit?: string[];
  travel_date?: string;
  cabin_class?: string;
  fare_family?: string;
}

export interface CheckBaggageRequest {
  conversation_id: string;
  idempotency_key: string;
  message: string;
  baggage_type?: BaggageType;
  intent?: IntentType;
  images?: ImageAttachmentInput[];
  confirmed_items?: ConfirmedItemInput[];
  trip_scope?: TripScope;
  total_weight_kg?: number;
  client_timestamp?: string;
}

export interface DetectedItem {
  item_id: string;
  raw_name: string;
  normalized_name: string;
  category?: string;
  quantity?: number;
  unit?: string;
  weight_kg?: number;
  volume_ml?: number;
  capacity_wh?: number;
  confidence: number;
  needs_confirmation: boolean;
  note?: string;
}

export interface BaggageSummaryMetrics {
  total_items: number;
  total_weight_kg?: number;
  max_weight_kg?: number;
  dimensions_cm?: {
    length: number;
    width: number;
    height: number;
  };
  max_dimensions_cm?: {
    length: number;
    width: number;
    height: number;
  };
  violating_item_ids: string[];
}

export interface PolicySource {
  source_id: string;
  title: string;
  authority: string;
  version: string;
  effective_status: EffectiveStatus;
  effective_from?: string;
  effective_to?: string;
  url?: string;
  excerpt?: string;
}

export interface CheckBaggageResponse {
  message_id: string;
  conversation_id: string;
  trace_id: string;
  timestamp: string;
  status: DecisionStatus;
  baggage_type: BaggageType;
  intent?: IntentType;
  scope?: TripScope;
  headline: string;
  explanation: string;
  conditions: string[];
  violations: string[];
  missing_fields: string[];
  next_question?: string | null;
  next_question_reason?: string | null;
  recommended_actions: string[];
  detected_items?: DetectedItem[];
  baggage_metrics?: BaggageSummaryMetrics;
  sources: PolicySource[];
  confidence?: number;
  requires_manual_review: boolean;
  conflict_warning?: string | null;
}

export interface ApiErrorResponse {
  error_code: string;
  message: string;
  retryable: boolean;
  trace_id?: string;
  details?: Record<string, unknown>;
}
```

## 3. Ví dụ payload hợp lệ

### 3.1. Request khởi tạo tự do

```json
{
  "conversation_id": "conv-20261216-001",
  "idempotency_key": "idem-001-turn-1",
  "message": "Chai nước hoa 50ml có được mang lên hành lý xách tay không?",
  "baggage_type": "cabin",
  "client_timestamp": "2026-12-16T13:30:00Z"
}
```

### 3.2. Response có điều kiện

```json
{
  "message_id": "msg-001",
  "conversation_id": "conv-20261216-001",
  "trace_id": "trace-abc-123",
  "timestamp": "2026-12-16T13:30:01Z",
  "status": "conditional",
  "baggage_type": "cabin",
  "intent": "check_cabin_item",
  "scope": {
    "airline": "Quy định chung an ninh hàng không"
  },
  "headline": "Được phép mang theo trong hành lý xách tay (có điều kiện)",
  "explanation": "Nước hoa dung tích 50ml nằm trong ngưỡng chất lỏng 100ml mỗi chai/lọ cho hành lý xách tay.",
  "conditions": [
    "Mỗi vật chứa chất lỏng không vượt quá 100ml.",
    "Tổng dung tích chất lỏng không vượt quá 1 lít, đựng trong túi nhựa trong suốt có khóa kéo."
  ],
  "violations": [],
  "missing_fields": [],
  "next_question": null,
  "recommended_actions": [
    "Đặt chai nước hoa vào túi zip trong suốt khi qua cửa soi chiếu an ninh."
  ],
  "sources": [
    {
      "source_id": "src-sec-liquids-01",
      "title": "Quy định mang chất lỏng, bình xịt, chất gel trong hành lý xách tay",
      "authority": "Cục Hàng không (Mẫu giả lập UI)",
      "version": "v2026.1",
      "effective_status": "effective",
      "effective_from": "2026-01-01"
    }
  ],
  "confidence": 0.96,
  "requires_manual_review": false,
  "conflict_warning": null
}
```

### 3.3. Ví dụ Error Response (503 / Timeout)

```json
{
  "error_code": "INTEGRATION_UNAVAILABLE",
  "message": "Hệ thống tra cứu quy định tạm thời quá tải hoặc mất kết nối. Vui lòng thử lại.",
  "retryable": true,
  "trace_id": "trace-err-503"
}
```

## 4. Điểm cần thống nhất với Mạnh

1. Đường dẫn endpoint chính thức (`/api/v1/check`) và format upload ảnh (`base64` trong JSON hay `multipart/form-data` / endpoint `/api/v1/uploads` riêng).
2. Danh sách `error_code` chuẩn (`VALIDATION_ERROR`, `RATE_LIMITED`, `INTEGRATION_UNAVAILABLE`, `UPSTREAM_TIMEOUT`).
3. Cơ chế map `trace_id` và `idempotency_key` ở header (`X-Trace-Id`, `Idempotency-Key`) hay trong body JSON.
