"""Danh mục tham số chỉnh được từ giao diện, kèm HƯỚNG DẪN đo được.

Vì sao có tệp này: mọi tham số quan trọng của camai đều đã được đo bằng thực
nghiệm, nhưng kết quả đo nằm rải trong chú thích mã — người dùng không đọc mã
thì không có cách nào biết nên chỉnh tới đâu, và chỉnh sai thì hậu quả rất
nặng mà lại im lặng (siết trần đọc lại từ 12 xuống 5 từng làm sản lượng tụt
15,1 -> 2,0 sự kiện/phút mà không có cảnh báo nào).

Mỗi mục mang theo:
  - `giai_thich`: tham số này làm gì, nói bằng lời người dùng
  - `huong_dan` : số đo thật và ngưỡng an toàn, để tự thử mà không phá hệ thống
  - `canh_bao`  : những lần thử ĐÃ THẤT BẠI, để khỏi lặp lại
  - `can_khoi_dong_lai`: đổi xong có phải dựng lại tiến trình con không
"""

from __future__ import annotations

from typing import Any


# Mỗi phần tử: khoá cấu hình -> mô tả. Thứ tự ở đây là thứ tự hiện trên trang.
TUNABLES: list[dict[str, Any]] = [
    # ---------------------------------------------------------------- Đọc biển
    {
        "khoa": "ocr_max_attempts_per_track",
        "nhom": "Đọc biển số",
        "ten": "Số lần đọc tối đa mỗi xe",
        "kieu": "int",
        "min": 1,
        "max": 60,
        "don_vi": "lượt",
        "giai_thich": (
            "Một xe đi qua khung hình được thử đọc biển nhiều lần. Càng nhiều "
            "lần thì càng dễ bắt được khoảnh khắc biển rõ nhất, nhưng cũng "
            "càng tốn năng lực máy."
        ),
        "huong_dan": (
            "Đo 2026-08-09 lúc đường vắng (9-10 xe): 12 lượt cho 13,2 sự "
            "kiện/phút, 20 lượt cho 18,2 — hơn 38%. Hàng đợi vẫn 0-6 nên chưa "
            "chạm trần. Muốn thử cao hơn thì tăng từng bước 4 và xem hàng đợi."
        ),
        "canh_bao": (
            "ĐỪNG SIẾT XUỐNG THẤP. Đã thử hạ 12 -> 5: hàng đợi về 0 rất đẹp "
            "nhưng sản lượng tụt 15,1 -> 2,0 sự kiện/phút và số xe trượt tăng "
            "28 -> 107. Hàng đợi ngắn KHÔNG phải mục tiêu; số biển đọc được "
            "mới là."
        ),
    },
    {
        "khoa": "ocr_min_attempts_per_track",
        "nhom": "Đọc biển số",
        "ten": "Số lần đọc luôn thử cho mỗi xe",
        "kieu": "int",
        "min": 1,
        "max": 20,
        "don_vi": "lượt",
        "giai_thich": (
            "Mấy lần đầu luôn được thử, kể cả khi xe chưa tiến lại gần. Xe ở "
            "xa đôi khi vẫn đọc được nếu góc đẹp."
        ),
        "huong_dan": "Để 4. Hạ xuống 1-2 sẽ bỏ lỡ xe đọc được từ xa.",
        "canh_bao": "",
    },
    {
        "khoa": "ocr_retry_area_growth",
        "nhom": "Đọc biển số",
        "ten": "Xe phải to thêm bao nhiêu mới đọc lại",
        "kieu": "float",
        "min": 1.0,
        "max": 4.0,
        "buoc": 0.01,
        "don_vi": "lần",
        "giai_thich": (
            "Sau vài lần đầu, chỉ đọc lại khi xe đã tiến lại gần và to thêm "
            "chừng này. Đọc lại cùng một cỡ ảnh chỉ tốn máy cho cùng kết quả."
        ),
        "huong_dan": (
            "1,08 nghĩa là xe to thêm 8% thì đọc lại — đo được cho sản lượng "
            "cao hơn mức 1,15 cũ. Số càng NHỎ thì đọc càng dày, tốn máy hơn."
        ),
        "canh_bao": "",
    },
    {
        "khoa": "ocr_min_vehicle_width_px",
        "nhom": "Đọc biển số",
        "ten": "Bề ngang xe tối thiểu để thử đọc",
        "kieu": "int",
        "min": 0,
        "max": 2000,
        "don_vi": "px",
        "giai_thich": (
            "Xe hẹp hơn mức này thì bỏ qua, vì biển sẽ quá nhỏ để đọc nổi. "
            "Đặt 0 để tắt, thử đọc mọi xe."
        ),
        "huong_dan": (
            "Biển nhỏ nhất từng đọc được đo là 37px ngang. Biển chiếm khoảng "
            "1/3 bề ngang xe máy và 1/5 của ô tô. Đo trên 90 xe: 64px bỏ ~15% "
            "số xe, 100px bỏ ~41%, 120px bỏ ~52%."
        ),
        "canh_bao": (
            "Đã thử nâng 64 -> 120 và KHÔNG lợi: sản lượng 23,6 so với 26,0, "
            "hàng đợi gần như không giảm. Tải thật nằm ở những xe TO bị đọc "
            "lại nhiều lần, không nằm ở xe nhỏ."
        ),
    },
    {
        "khoa": "ai_queue_max_item_age_seconds",
        "nhom": "Đọc biển số",
        "ten": "Bỏ mục chờ quá lâu",
        "kieu": "float",
        "min": 0.0,
        "max": 120.0,
        "buoc": 0.5,
        "don_vi": "giây",
        "giai_thich": (
            "Ảnh chờ đọc lâu hơn mức này thì vứt. Đọc xong cũng không ghép "
            "được vào xe nào nữa vì xe đã đi mất."
        ),
        "huong_dan": (
            "3 giây. Đây chính là thứ THỰC SỰ chặn được độ trễ khi quá tải — "
            "hiệu quả hơn hẳn việc thêm tiến trình. Đặt 0 để tắt (chỉ dùng cho "
            "video tải lên, nơi mốc thời gian không phản ánh thực tế)."
        ),
        "canh_bao": "",
    },
    {
        "khoa": "ai_vietnam_plates_only",
        "nhom": "Đọc biển số",
        "ten": "Chỉ nhận biển đúng định dạng Việt Nam",
        "kieu": "bool",
        "giai_thich": (
            "Chuỗi đọc ra phải có dạng biển Việt Nam (2 chữ số mã tỉnh, 1-2 "
            "chữ cái, 4-6 chữ số) mới được lưu."
        ),
        "huong_dan": (
            "Bật. Khi tắt, 32% dữ liệu lưu được là rác do xe ở xa đoán bừa ra "
            "chuỗi ký tự. Chỉ tắt nếu cần đọc biển nước ngoài."
        ),
        "canh_bao": "",
    },
    {
        "khoa": "ai_event_cooldown_seconds",
        "nhom": "Đọc biển số",
        "ten": "Khoảng cách giữa hai lần ghi cùng một biển",
        "kieu": "int",
        "min": 1,
        "max": 3600,
        "don_vi": "giây",
        "giai_thich": (
            "Cùng một biển đọc lại trong khoảng này thì không ghi thành sự "
            "kiện mới, tránh một xe sinh hàng chục bản ghi."
        ),
        "huong_dan": "12 giây hợp với đường phố. Bãi đỗ nên để cao hơn.",
        "canh_bao": "",
    },
    # ------------------------------------------------------------- Nhận diện xe
    {
        "khoa": "ai_fps",
        "nhom": "Nhận diện xe",
        "ten": "Số khung hình xử lý mỗi giây",
        "kieu": "float",
        "min": 0.1,
        "max": 30.0,
        "buoc": 0.5,
        "don_vi": "khung/giây",
        "giai_thich": (
            "Mỗi giây lấy bao nhiêu khung ra để dò xe. Cao hơn thì hộp bám xe "
            "mượt hơn và ít bỏ lỡ xe chạy nhanh, nhưng tốn máy tuyến tính."
        ),
        "huong_dan": (
            "2,0 cho 8 camera. Đây là núm ảnh hưởng tải MẠNH NHẤT: nhân đôi "
            "là nhân đôi toàn bộ công việc dò xe."
        ),
        "canh_bao": "",
    },
    {
        "khoa": "vehicle_track_min_display_score",
        "nhom": "Nhận diện xe",
        "ten": "Điểm tối thiểu để VẼ hộp xe",
        "kieu": "float",
        "min": 0.0,
        "max": 1.0,
        "buoc": 0.05,
        "giai_thich": (
            "Hộp có điểm tin cậy thấp hơn mức này thì không vẽ ra màn hình. "
            "Chỉ ảnh hưởng việc hiển thị, KHÔNG ảnh hưởng việc đọc biển."
        ),
        "huong_dan": (
            "0,30 loại được những hộp ghi 29% trôi trên tường và lề đường. "
            "Đo được 115/1128 hộp có điểm dưới 0,30. Đặt 0 để hiện tất cả."
        ),
        "canh_bao": "",
    },
    {
        "khoa": "vehicle_tracking_video_lead_seconds",
        "nhom": "Nhận diện xe",
        "ten": "Bù lệch giữa hộp và video",
        "kieu": "float",
        "min": 0.0,
        "max": 1.0,
        "buoc": 0.05,
        "don_vi": "giây",
        "giai_thich": (
            "Hộp được vẽ sớm hơn chừng này để bù thời gian máy xử lý. Xe đứng "
            "im không bị ảnh hưởng; chỉ xe đang chạy mới lộ ra lệch."
        ),
        "huong_dan": (
            "Nếu hộp chạy TRƯỚC xe thì giảm; nếu hộp bị TỤT LẠI SAU xe thì "
            "tăng. Độ trễ xử lý đo được là 153-436ms."
        ),
        "canh_bao": "",
    },
    {
        "khoa": "vehicle_detection_image_size",
        "nhom": "Nhận diện xe",
        "ten": "Cỡ ảnh đưa vào bộ dò xe",
        "kieu": "int",
        "min": 320,
        "max": 2560,
        "buoc": 32,
        "don_vi": "px",
        "can_khoi_dong_lai": True,
        "giai_thich": "Ảnh được thu về cỡ này trước khi dò xe.",
        "huong_dan": "640 là cỡ chuẩn của mô hình.",
        "canh_bao": (
            "Ở 1280, khâu chuẩn bị ảnh chạy trên CPU nặng gấp ~4 lần và CPU "
            "thành nút thắt chứ không phải GPU (đo được: GPU mới 39% mà mỗi "
            "lần suy luận đã mất 7 giây)."
        ),
    },
    # ------------------------------------------------------------- Năng lực máy
    {
        "khoa": "plate_inference_processes",
        "nhom": "Năng lực máy",
        "ten": "Số tiến trình đọc biển",
        "kieu": "int",
        "min": 1,
        "max": 8,
        "can_khoi_dong_lai": True,
        "giai_thich": (
            "Số bản sao của bộ đọc biển chạy song song. Đây là cách DUY NHẤT "
            "tăng năng lực đọc biển."
        ),
        "huong_dan": (
            "Mỗi tiến trình cho ~12 lần gọi/giây và tốn ~1,15GB RAM. Đo được: "
            "2 tiến trình cho hàng đợi 9-55 và OCR 239-2935ms; 3 tiến trình "
            "cho hàng đợi 0-4 và OCR 231-249ms."
        ),
        "canh_bao": (
            "Thêm luồng thay vì thêm tiến trình thì VÔ ÍCH: bên trong mỗi "
            "tiến trình có khoá tuần tự bắt buộc (6 luồng cho 11,4 lần "
            "gọi/giây, bằng đúng 1 luồng). Gom lô cũng không lãi (chỉ 1,24 lần)."
        ),
    },
    {
        "khoa": "vehicle_inference_processes",
        "nhom": "Năng lực máy",
        "ten": "Số tiến trình dò xe",
        "kieu": "int",
        "min": 1,
        "max": 8,
        "can_khoi_dong_lai": True,
        "giai_thich": "Số bản sao của bộ dò xe chạy song song.",
        "huong_dan": "Mỗi tiến trình tốn ~2GB RAM.",
        "canh_bao": (
            "Đã thử tăng 2 -> 3 và KÉM HƠN: dò xe nhanh lên nhưng bỏ đói khâu "
            "đọc biển, tổng thông lượng giảm. Nhiều tiến trình tranh MỘT GPU "
            "thì chi phí chuyển ngữ cảnh lấn át phần lợi."
        ),
    },
    {
        "khoa": "vehicle_batch_wait_ms",
        "nhom": "Năng lực máy",
        "ten": "Thời gian chờ gom lô ảnh",
        "kieu": "float",
        "min": 0.0,
        "max": 500.0,
        "buoc": 10.0,
        "don_vi": "ms",
        "can_khoi_dong_lai": True,
        "giai_thich": (
            "Chờ chừng này để gom nhiều camera vào một lần gọi mô hình, đổi "
            "lại độ trễ tăng thêm đúng chừng đó."
        ),
        "huong_dan": (
            "Hạ 120 -> 30 làm độ trễ dò xe giảm 250ms -> 161ms, nhưng ĐO ĐỐI "
            "CHỨNG cho thấy sản lượng biển KHÔNG đổi. Chỉ hạ nếu bạn cần hộp "
            "bám sát video hơn."
        ),
        "canh_bao": "",
    },
]

NHOM_THU_TU = ["Đọc biển số", "Nhận diện xe", "Năng lực máy"]
BANG_TRA = {muc["khoa"]: muc for muc in TUNABLES}


def ep_kieu(khoa: str, gia_tri: Any) -> Any:
    """Ép giá trị về đúng kiểu và kẹp trong khoảng cho phép.

    Kẹp thay vì báo lỗi: giá trị ngoài khoảng đến từ ô nhập của người dùng,
    và kẹp về biên thì dễ hiểu hơn là từ chối không giải thích.
    """
    muc = BANG_TRA.get(khoa)
    if muc is None:
        raise KeyError(khoa)
    kieu = muc["kieu"]
    if kieu == "bool":
        if isinstance(gia_tri, str):
            return gia_tri.strip().lower() in {"1", "true", "yes", "on", "có"}
        return bool(gia_tri)
    so = float(gia_tri)
    if "min" in muc:
        so = max(float(muc["min"]), so)
    if "max" in muc:
        so = min(float(muc["max"]), so)
    return int(round(so)) if kieu == "int" else so
