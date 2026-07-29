# CamAI — nhận diện biển số từ NVR qua WebRTC

CamAI là ứng dụng giám sát chạy cục bộ trên máy tính Windows. Ứng dụng lấy luồng RTSP từ NVR Dahua-compatible, dùng **go2rtc** để phát WebRTC độ trễ thấp và dùng **FastALPR + ONNX Runtime + OpenCV** để phát hiện, đọc, chống trùng và lưu sự kiện biển số.

## CamAI V2

Bản nền tảng thương mại mới nằm trong [`platform`](platform/README.md): FastAPI + PostgreSQL/Redis/RabbitMQ/Celery, Next.js, RBAC, NVR discovery, tường camera 1–64 ô, tìm kiếm metadata, watchlist, playback theo sự kiện, worker AI độc lập và observability. MVP hiện tại được giữ nguyên để đối chiếu và chạy song song.

## Chức năng

- Xem trực tiếp camera bằng WebRTC; tự dự phòng MSE/MP4 và H.264 khi trình duyệt không phát được H.265.
- Nhận diện biển số hoàn toàn cục bộ, không gửi ảnh lên dịch vụ đám mây.
- Tự cắt ảnh biển số, lưu ảnh toàn cảnh có khung phát hiện và độ tin cậy OCR.
- Lọc sự kiện trùng theo biển số và khoảng thời gian cấu hình.
- Tìm theo biển số, lọc ngày, phân trang và thống kê nhanh.
- Thử nhận diện bằng ảnh JPEG/PNG/WebP từ giao diện.
- Tự kết nối lại khi NVR hoặc đường truyền RTSP bị gián đoạn.
- SQLite ở chế độ WAL; dữ liệu và model được giữ qua các lần nâng cấp container.

## Kiến trúc

```mermaid
flowchart LR
    NVR["NVR / RTSP"] --> G["go2rtc"]
    G -->|"WebRTC / WebSocket"| P["Gateway FastAPI nội bộ"]
    P --> UI["Giao diện CamAI"]
    G -->|"RTSP restream nội bộ"| CV["OpenCV + FastALPR"]
    CV --> DB["SQLite"]
    CV --> IMG["Ảnh sự kiện"]
    DB --> API["FastAPI"]
    IMG --> API
    API --> P
```

API go2rtc không được publish trực tiếp. Gateway FastAPI chỉ mở ứng dụng tại `127.0.0.1`; cổng `18555/tcp+udp` dành cho media WebRTC. Thông tin NVR chỉ nằm trong `.env`, file này đã bị loại khỏi Git.

## Chạy trên Windows

Yêu cầu:

- Windows 10/11 64-bit.
- Docker Desktop đang chạy (chế độ Linux containers).
- Khoảng 3 GB dung lượng trống cho image và model.
- Máy có thể truy cập NVR và Internet trong lần đầu để tải model ONNX.

Mở PowerShell tại thư mục dự án:

```powershell
.\scripts\start.ps1 -Rebuild
```

Ứng dụng sẽ mở tại [http://127.0.0.1:8080](http://127.0.0.1:8080). Lần đầu, việc build image và tải model có thể mất vài phút. Các lần sau chỉ cần:

```powershell
.\scripts\start.ps1
```

Dừng ứng dụng nhưng giữ nguyên dữ liệu:

```powershell
.\scripts\stop.ps1
```

## Cấu hình NVR

Sửa `.env` rồi khởi động lại bằng `docker compose up -d`:

```dotenv
NVR_HOST=ten-mien-hoac-ip
NVR_RTSP_PORT=554
NVR_USERNAME=admin
NVR_PASSWORD=mat-khau
NVR_CHANNEL=1
NVR_LIVE_SUBTYPE=1
NVR_AI_SUBTYPE=0
```

URL Dahua được sinh an toàn trong container theo mẫu:

```text
rtsp://USER:PASSWORD@HOST:PORT/cam/realmonitor?channel=1&subtype=0
```

Ký tự đặc biệt trong tên/mật khẩu được percent-encode tự động. Không đưa URL có mật khẩu vào `go2rtc.yaml` hoặc mã nguồn.

### Chất lượng và hiệu năng AI

```dotenv
AI_FPS=2
AI_MIN_OCR_CONFIDENCE=0.62
AI_MIN_DETECTION_CONFIDENCE=0.35
AI_EVENT_COOLDOWN_SECONDS=12
```

- `AI_FPS=2` phù hợp cho CPU phổ thông. Tăng lên 3–5 nếu xe chạy nhanh và máy đủ mạnh.
- Nên dùng main stream cho AI (`NVR_AI_SUBTYPE=0`) để biển số có đủ pixel.
- Nên cấu hình substream của NVR là H.264 để xem nhẹ CPU. CamAI vẫn thêm nhánh H.264 bằng FFmpeg nếu NVR chỉ xuất H.265.
- Để đọc tốt, biển số nên rộng tối thiểu khoảng 100 px, không cháy sáng, góc nghiêng thấp và shutter đủ nhanh.

## Truy cập từ máy khác trong LAN

Mặc định CamAI chỉ nghe trên máy hiện tại. Nếu thực sự cần truy cập trong mạng nội bộ:

1. Đổi `CAMAI_APP_BIND_ADDRESS=0.0.0.0`.
2. Đổi `CAMAI_WEBRTC_CANDIDATE` thành IP LAN của máy chạy CamAI, ví dụ `192.168.1.20:18555`.
3. Chỉ mở firewall cho mạng Private/LAN tin cậy.
4. Bổ sung HTTPS và xác thực ở reverse proxy trước khi dùng ngoài máy cục bộ.

Không mở cổng ứng dụng, `18555`, RTSP hoặc NVR trực tiếp ra Internet nếu chưa có VPN/TURN và lớp xác thực phù hợp.

## Dữ liệu và API

- Database: `data/camai.sqlite3`
- Ảnh sự kiện: `data/events/`
- Cache model: `model-cache/`
- OpenAPI: [http://127.0.0.1:8080/api/docs](http://127.0.0.1:8080/api/docs)

Các endpoint chính:

- `GET /api/health` — trạng thái go2rtc và worker AI.
- `GET /api/events` — danh sách, tìm kiếm, lọc ngày, phân trang.
- `GET /api/stats` — thống kê và trạng thái phiên nhận diện.
- `POST /api/recognize` — nhận diện ảnh tải lên (tối đa 10 MB).
- `POST /api/recognition/start|stop` — bật/tắt worker.

## Kiểm thử và chẩn đoán

```powershell
docker compose run --rm backend python -m unittest discover -s tests -v
docker compose ps
docker compose logs -f backend go2rtc
```

Kiểm tra NVR trực tiếp bằng FFprobe (thay thông tin phù hợp và tránh lưu lệnh chứa mật khẩu vào tài liệu/log):

```powershell
ffprobe -v error -rtsp_transport tcp -show_streams "rtsp://USER:PASSWORD@HOST:PORT/cam/realmonitor?channel=1&subtype=0"
```

Nếu video đen nhưng AI vẫn hoạt động, nguyên nhân thường là codec H.265 hoặc ICE candidate. Thử Edge/Chrome mới, kiểm tra `WEBRTC_CANDIDATE`, sau đó xem `docker compose logs go2rtc`. Nếu AI chưa sẵn sàng ở lần đầu, theo dõi log backend cho tới khi thấy `FastALPR model loaded`.

## Ghi chú triển khai thật

Bản này là MVP vận hành cục bộ. Trước khi dùng cho kiểm soát ra/vào hoặc nghiệp vụ cần độ chính xác cao, nên thu thập ảnh tại đúng vị trí lắp camera, đánh giá precision/recall theo ngày–đêm, tinh chỉnh vùng quan tâm (ROI), threshold và fine-tune model bằng biển số Việt Nam tại hiện trường.

Nguồn kỹ thuật chính: [go2rtc](https://github.com/AlexxIT/go2rtc), [FastALPR](https://github.com/ankandrew/fast-alpr), [OpenCV](https://docs.opencv.org/), [FFmpeg](https://ffmpeg.org/documentation.html).

## GPU, queue và benchmark video

`scripts/start.ps1` tự kiểm tra cả GPU NVIDIA trên Windows và NVIDIA
container runtime trong Docker Desktop. Khi cả hai sẵn sàng, script tự ghép
`docker-compose.gpu.yml`; nếu không, ONNX Runtime tự chạy CPU.

Các thiết lập mặc định của root MVP ưu tiên ít bỏ sót:

```dotenv
AI_DEVICE=auto
AI_FPS=2
AI_FULL_SCAN_INTERVAL_SECONDS=2
AI_MOTION_MIN_AREA_RATIO=0.001
AI_TRACK_TIMEOUT_SECONDS=1.5
VEHICLE_MODEL_PATH=/root/.cache/camai/yolo26s.pt
VEHICLE_DETECTION_CONFIDENCE=0.05
VEHICLE_NMS_IOU=0.50
VEHICLE_DETECTION_IMAGE_SIZE=1280
VEHICLE_MAX_DETECTIONS=500
VEHICLE_HALF_PRECISION=true
VEHICLE_TRACK_MAX_MISSED_FRAMES=4
AI_RESUME_QUEUE=true
AI_QUEUE_MAX_RETRIES=3
AI_FILE_LOOP=false
```

Queue được lưu trong `data/queue/`. Mục chỉ bị xóa sau khi xử lý thành công;
lỗi tạm thời được retry có backoff, còn mục hỏng quá giới hạn được chuyển vào
`data/queue_quarantine/`. Video tải lên chạy một lượt mặc định để không tạo sự
kiện lặp vô hạn.

Ultralytics được dùng theo giấy phép Enterprise của đơn vị vận hành. Không lưu khóa, hợp đồng hoặc thông tin giấy phép trong repository.

Chạy smoke benchmark có thể lặp lại trên video đã chép vào `data/`:

```powershell
docker compose -f docker-compose.yml -f docker-compose.gpu.yml run --rm backend `
  python -m app.benchmark /data/benchmarks/inbox/video-test-cam.mp4 `
  --sample-fps 2
```

Báo cáo JSON ghi SHA-256 của video, phiên bản model, execution provider,
cold-start, p50/p95 inference và các ứng viên biển số. Đây không phải benchmark
độ chính xác: nếu chưa có ground truth được gắn nhãn và version hóa, báo cáo sẽ
không đưa ra precision, recall hay tỷ lệ bỏ sót.
