from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, case_sensitive=False)

    data_dir: Path = Path("/data")
    ai_rtsp_url: str = "rtsp://go2rtc:8554/ai"
    go2rtc_rtsp_base: str = "rtsp://go2rtc:8554"
    go2rtc_url: str = "http://go2rtc:1984/go2rtc"
    camera_name: str = "Camera cổng chính"
    camera_location: str = "NVR - Kênh 1"
    app_timezone: str = "Asia/Bangkok"

    ai_enabled: bool = True
    ai_device: Literal["auto", "cpu", "cuda"] = "auto"
    ai_fps: float = Field(default=2.0, ge=0.1, le=30.0)
    ai_max_frame_width: int = Field(default=1920, ge=640, le=3840)
    # Giải mã video bằng GPU (NVDEC). Cần NVIDIA_DRIVER_CAPABILITIES có "video".
    # Tự lùi về giải mã CPU nếu không dùng được.
    ai_hwaccel: bool = True
    # Bề ngang ảnh dùng để dò chuyển động. Dò ở ảnh nhỏ rẻ hơn nhiều lần mà
    # vẫn đủ để khoanh vùng (py-spy đo được khâu này chiếm 38% CPU khi chạy
    # ở độ phân giải đầy đủ). 0 = giữ nguyên cỡ gốc.
    ai_motion_width: int = Field(default=480, ge=0, le=1920)
    # Co giãn ngay trong ffmpeg thay vì trong Python. 0 = giữ nguyên cỡ gốc.
    ai_capture_width: int = Field(default=1280, ge=0, le=3840)
    # Đọc khung BGR thô thay vì MJPEG: bỏ được cặp mã hoá/giải mã JPEG thừa,
    # trong đó khâu giải mã nằm trong tiến trình Python (bị GIL bó).
    ai_raw_frames: bool = True
    ai_roi_y_min_ratio: float = Field(default=0.3, ge=0.0, le=0.9)
    ai_full_scan_interval_seconds: float = Field(default=2.0, ge=0.5, le=60.0)
    ai_motion_min_area_ratio: float = Field(default=0.001, ge=0.0, le=0.1)
    ai_min_ocr_confidence: float = Field(default=0.62, ge=0.0, le=1.0)
    # Chỉ nhận chuỗi đúng định dạng biển Việt Nam (2 số mã tỉnh + 1-2 chữ +
    # 4-6 số). Đối chiếu 15.359 bản ghi đã lưu: luật lỏng trước đây cho lọt
    # 32% chuỗi KHÔNG phải biển Việt Nam, phần lớn mở đầu bằng chữ cái. Đặt
    # False nếu cần đọc biển nước ngoài — đổi lại rác sẽ quay lại.
    ai_vietnam_plates_only: bool = True
    ai_min_detection_confidence: float = Field(default=0.35, ge=0.0, le=1.0)
    ai_event_cooldown_seconds: int = Field(default=12, ge=1, le=3600)
    ai_track_timeout_seconds: float = Field(default=1.5, ge=0.5, le=30.0)
    ai_reconnect_seconds: int = Field(default=5, ge=1, le=120)
    # Watchdog độc lập với vòng đọc khung. Vòng đọc đã tự reconnect khi ffmpeg
    # trả lỗi, còn watchdog xử lý trường hợp khó hơn: decoder/worker bị kẹt và
    # không trả lỗi nữa. Mỗi camera được khởi động lại riêng, có backoff để NVR
    # đang mất mạng không bị dội kết nối liên tục.
    ai_watchdog_enabled: bool = True
    ai_watchdog_stall_seconds: float = Field(default=45.0, ge=15.0, le=600.0)
    ai_watchdog_startup_grace_seconds: float = Field(
        default=90.0, ge=30.0, le=900.0
    )
    ai_watchdog_backoff_seconds: float = Field(default=30.0, ge=5.0, le=600.0)
    ai_watchdog_max_backoff_seconds: float = Field(
        default=300.0, ge=30.0, le=3600.0
    )
    ai_watchdog_max_parallel_restarts: int = Field(default=2, ge=1, le=8)
    vehicle_detection_enabled: bool = True
    vehicle_model_path: Path = Path(
        "/root/.cache/camai/yolo26s.pt"
    )
    vehicle_detection_confidence: float = Field(
        default=0.05, ge=0.01, le=1.0
    )
    vehicle_nms_iou: float = Field(default=0.50, ge=0.1, le=0.9)
    # 640 là cỡ chuẩn của YOLO. Ở 1280, khâu tiền/hậu xử lý (resize + NMS)
    # chạy trên CPU nặng gấp ~4 lần; với nhiều camera thì CPU thành nút thắt
    # chứ không phải GPU (đo được: GPU chỉ 39% mà mỗi lần suy luận mất 7s).
    vehicle_detection_image_size: int = Field(
        default=640, ge=320, le=2560
    )
    # 500 hộp/khung là quá thừa cho cảnh giao thông và làm NMS rất tốn CPU.
    vehicle_max_detections: int = Field(
        default=100, ge=1, le=3000
    )
    vehicle_half_precision: bool = True
    # Chạy nhận diện xe ở tiến trình RIÊNG. Cùng lô 8 ảnh, cùng GPU, đo khi
    # 21 camera đang chạy: tiến trình riêng 17,7ms/ảnh, trong tiến trình
    # chính 1256ms/ảnh — các luồng camera bỏ đói luồng suy luận ở GIL.
    vehicle_separate_process: bool = True
    # Số tiến trình suy luận, TÁCH RIÊNG theo loại: mỗi tiến trình chỉ nạp
    # mô hình nó phục vụ (nạp cả hai ở mọi tiến trình thì hết RAM). Nhận diện
    # xe chạy trên mọi khung nên cần nhiều hơn OCR (chỉ chạy ở vùng chuyển
    # động). Mỗi tiến trình xe ~1.3GB, mỗi tiến trình OCR ~0.9GB.
    # 2+2 là điểm cân bằng ĐO ĐƯỢC, thử tăng đều kém hơn:
    #   3 xe + 2 OCR trên 8 lõi : xe 282ms nhưng OCR 608ms, hàng đợi 82->208
    #   3 xe + 2 OCR trên 10 lõi: xe 308ms nhưng OCR 230ms, hàng đợi 34-54
    #   2 xe + 2 OCR            : xe 452ms, OCR 63-86ms, hàng đợi 0-5
    # Thêm tiến trình xe làm nhận diện xe nhanh lên nhưng bỏ đói OCR, và
    # tổng thông lượng giảm — nhiều tiến trình cùng tranh MỘT GPU thì chi
    # phí chuyển ngữ cảnh lấn át phần lợi.
    vehicle_inference_processes: int = Field(default=2, ge=1, le=8)
    plate_inference_processes: int = Field(default=2, ge=1, le=8)
    # Luồng mỗi tiến trình con. Ít thôi — nhiều luồng chỉ làm tranh GIL,
    # thà thêm tiến trình.
    vehicle_inference_threads: int = Field(default=4, ge=1, le=32)
    # Gom nhiều camera vào MỘT lệnh gọi model. Đo trên RTX 3060:
    # từng ảnh 86ms (12 ảnh/giây) -> lô 8-16 ảnh còn 13-17ms (~70 ảnh/giây).
    vehicle_batch_size: int = Field(default=8, ge=1, le=32)
    # Thời gian chờ gom lô. Với 20 camera × 2fps, yêu cầu đến mỗi ~24ms nên
    # cần chờ đủ lâu mới gom được lô đầy; đổi lại độ trễ tăng thêm chừng đó.
    vehicle_batch_wait_ms: float = Field(default=120.0, ge=0.0, le=500.0)
    # Bỏ qua nhận diện xe nếu hàng đợi GPU đã dài hơn ngưỡng này.
    # Hàng đợi FIFO dùng chung: N camera cùng đẩy yêu cầu thì khung hình bị
    # xử lý trễ vài giây -> hộp vẽ ra lệch hẳn so với video đang xem.
    # Bỏ bớt khung giữ cho hộp bám sát hình, thay vì xử lý muộn.
    vehicle_max_queue_wait_ms: float = Field(default=900.0, ge=0.0, le=10_000.0)
    vehicle_track_max_missed_frames: int = Field(default=4, ge=0, le=30)
    # Nguyên tắc hai ngưỡng (ByteTrack): detection yếu chỉ được phép NỐI TIẾP
    # track đang có, còn TẠO track mới thì phải đạt ngưỡng cao này. Nhờ vậy
    # vehicle_detection_confidence có thể để thấp mà không sinh hộp ảo.
    vehicle_track_init_confidence: float = Field(default=0.35, ge=0.01, le=1.0)
    # Số khung liên tiếp phải khớp trước khi hiện hộp (lọc nhiễu 1-2 khung).
    # Detection thật sự rõ có thể hiện ngay theo ngưỡng bên dưới để xe chạy
    # nhanh không đi qua gần hết khung rồi nhãn mới xuất hiện.
    vehicle_track_min_hits: int = Field(default=2, ge=1, le=10)
    vehicle_track_immediate_confidence: float = Field(
        default=0.65, ge=0.0, le=1.0
    )
    # Chỉ hiện hộp còn bám sát thực tế; vượt quá là hộp suy đoán đang trôi.
    vehicle_track_max_display_missed: int = Field(default=1, ge=0, le=10)
    # Ngưỡng IoU để coi hai track là trùng nhau trên cùng một xe.
    vehicle_track_duplicate_iou: float = Field(default=0.65, ge=0.1, le=0.99)
    # Ngưỡng điểm số tối thiểu để VẼ hộp ra màn hình (không ảnh hưởng tới việc
    # bám xe). Track được mở ở ngưỡng cao (vehicle_track_init_confidence=0.35)
    # nhưng sau đó chỉ cần detection yếu là nối tiếp được — cố ý, để track
    # không đứt khi xe bị che. Cái giá phải trả là track lạc bám vào nền và
    # trôi trên tường/lề đường với điểm rất thấp; người dùng thấy hộp ghi 29%
    # nằm giữa bức tường. Ngưỡng này chỉ chặn việc HIỆN chúng, track vẫn sống
    # để nối lại nếu xe xuất hiện trở lại.
    # So sánh với điểm ĐÃ LÀM MƯỢT chứ không phải điểm tức thời: một khung yếu
    # đơn lẻ không được phép làm hộp của xe thật nhấp nháy.
    vehicle_track_min_display_score: float = Field(default=0.30, ge=0.0, le=1.0)
    # Độ trễ của LUỒNG VIDEO so với thời gian thực (WebRTC/go2rtc tới trình
    # duyệt). Giao diện đẩy hộp tới trước đúng bằng độ trễ đường AI rồi TRỪ ĐI
    # con số này, vì phần video đang hiển thị cũng đã cũ sẵn chừng đó.
    #
    # ĐỔI NGHĨA 2026-08-09 — trước đây giá trị này bị CỘNG thêm vào độ trễ
    # đường AI, tức bù hai lần cho cùng một thứ. Đo 1.100 mẫu xe đang chạy:
    # hộp vượt lên trước xe +88,6px (trung vị), thừa ~0,8 giây; bỏ phần cộng
    # chồng thì còn +13,8px. Xe ĐỨNG IM vẽ đúng còn xe CHẠY vẽ sai chính là
    # dấu hiệu của lỗi này (vận tốc 0 thì nhân với bao nhiêu cũng đứng yên).
    #
    # Mặc định 0: đo được đường AI khớp tốt khi không trừ gì. Nếu nhìn thực tế
    # thấy hộp vẫn chạy TRƯỚC xe thì tăng dần (0,1 -> 0,3); nếu hộp TỤT LẠI SAU
    # xe thì giảm về 0.
    vehicle_tracking_video_lead_seconds: float = Field(
        default=0.0, ge=0.0, le=1.0
    )
    # Xe phải xuất hiện đủ số khung này mới bị coi là "không đọc được biển".
    unrecognized_min_track_hits: int = Field(default=4, ge=1, le=60)
    # Số lần đọc biển tối đa cho MỘT xe. Cắt ảnh theo hộp xe làm mỗi xe bị đọc
    # lại ở mọi khung cho tới khi ra biển: xe nằm trong khung 5 giây là 10-20
    # lượt OCR cho cùng một chiếc. Đo được 19 xe sinh ~38 lượt/giây trong khi
    # 2 tiến trình OCR chỉ kham ~11 lượt/giây -> hàng đợi phình tới 97.
    # ĐÃ THỬ SIẾT XUỐNG 5/2/1.25 — ĐỪNG LẶP LẠI. Hàng đợi về 0 rất đẹp nhưng
    # kết quả thật tệ hẳn: 15,1 -> 2,0 sự kiện/phút và xe trượt 28 -> 107. Đó là
    # tối ưu vào chỉ số trung gian (độ dài hàng đợi) thay vì mục tiêu (đọc được
    # biển). Việc chặn độ trễ đã có ai_queue_max_item_age_seconds lo, nên ở đây
    # cứ thử hào phóng: mục nào tới muộn sẽ tự bị bỏ.
    ocr_max_attempts_per_track: int = Field(default=12, ge=1, le=60)
    # Vài lần đầu luôn thử, kể cả xe chưa to lên: xe ở xa vẫn có thể đọc được.
    ocr_min_attempts_per_track: int = Field(default=4, ge=1, le=20)
    # Sau đó chỉ thử lại khi xe TO THÊM chừng này, tức đang tiến lại gần và ảnh
    # biển sẽ nét hơn hẳn — đọc lại cùng một cỡ ảnh chỉ tốn GPU cho cùng kết quả.
    ocr_retry_area_growth: float = Field(default=1.15, ge=1.0, le=4.0)
    # Bỏ qua xe QUÁ NHỎ để đọc nổi biển. Biển chiếm khoảng 1/3 bề ngang xe máy
    # và 1/5 bề ngang ô tô, mà biển nhỏ nhất từng đọc được đo là 37px — nên xe
    # hẹp hơn 64px thì biển chỉ còn ~13-21px, dưới ngưỡng đó khá xa.
    #
    # Đo trên 90 xe của 8 camera (bề ngang LỚN NHẤT trong đời mỗi track, ở
    # AI_CAPTURE_WIDTH=1920): trung vị 109px, 25% dưới 82px.
    #   64px  -> bỏ ~15% số xe   (mặc định: gần như không thể mất biển)
    #   80px  -> bỏ ~24%
    #   100px -> bỏ ~41%
    #   120px -> bỏ ~52%
    # Nâng lên tiết kiệm nhiều hơn nhưng có rủi ro. Đã có tiền lệ: siết số lần
    # đọc mỗi xe từ 12 xuống 5 làm sản lượng tụt 15,1 -> 2,0 sự kiện/phút.
    #
    # ĐÃ THỬ NÂNG LÊN 120 (2026-08-09) — KHÔNG GIỮ, và lý do đáng nhớ:
    # 23,6 sự kiện/phút với 22-34 xe, so với 26,0 với 24-36 xe ở mức 64 —
    # tức không lợi mà còn hơi kém. Quan trọng hơn: hàng đợi gần như KHÔNG
    # giảm (16-49 so với 9-55) dù bỏ ~52% số xe. Nghĩa là tải OCR không nằm ở
    # số LƯỢNG xe mà ở số LƯỢT đọc lại trên những xe to đã lọt ngưỡng. Muốn
    # giảm tải OCR phải động vào ocr_max_attempts_per_track / ocr_retry_area_
    # growth, chứ siết ngưỡng bề ngang là nhắm sai chỗ. 0 = tắt.
    ocr_min_vehicle_width_px: int = Field(default=64, ge=0, le=2000)
    # Bỏ mục chờ đọc biển đã quá cũ. Khi quá tải, hàng đợi phình tới 107 mục
    # (~10 giây trễ) trong khi track hết hạn sau ai_track_timeout_seconds (1,5s)
    # và việc ghép biển vào xe chỉ dung sai ~2s: đọc xong cũng không gắn được
    # vào xe nào, tốn GPU cho kết quả bỏ đi VÀ đẩy các khung mới ra sau hàng.
    # Bỏ mục cũ làm độ trễ bị chặn theo thiết kế, hàng đợi tự ổn định.
    # 0 = tắt (dùng cho video tải lên, nơi mốc thời gian không phản ánh thực tế).
    ai_queue_max_item_age_seconds: float = Field(default=3.0, ge=0.0, le=120.0)
    # Ngưỡng tin cậy RIÊNG cho cột "không đọc được biển".
    # vehicle_detection_confidence để rất thấp (0.05) nhằm không đứt khung
    # tracking, nhưng cột này cần xe thật để người dùng kiểm tra thủ công.
    unrecognized_min_score: float = Field(default=0.35, ge=0.01, le=1.0)
    # Thời gian chờ sau khi xe rời khung, phòng biển số được nhận diện đến trễ.
    unrecognized_grace_seconds: float = Field(default=6.0, ge=0.5, le=60.0)
    ai_cpu_threads: int = Field(default=2, ge=1, le=8)
    ai_resume_queue: bool = True
    ai_queue_max_items: int = Field(default=128, ge=1, le=10_000)
    # Số mục được chuyền thẳng trong bộ nhớ (không ghi JPEG ra đĩa). Nhiều
    # vùng chuyển động của CÙNG một khung chỉ tham chiếu chung một mảng nên
    # tốn ít hơn vẻ ngoài. Vượt ngưỡng thì quay lại ghi đĩa để vẫn chịu được
    # khởi động lại.
    ai_queue_memory_items: int = Field(default=4, ge=0, le=64)
    ai_queue_max_retries: int = Field(default=3, ge=0, le=20)
    ai_file_loop: bool = False
    upload_max_bytes: int = 10 * 1024 * 1024

    @property
    def database_path(self) -> Path:
        return self.data_dir / "camai.sqlite3"

    @property
    def event_dir(self) -> Path:
        return self.data_dir / "events"


settings = Settings()
