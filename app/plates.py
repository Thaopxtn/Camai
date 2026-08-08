from __future__ import annotations

import re


NON_ALNUM = re.compile(r"[^A-Z0-9]")

# Biển Việt Nam LUÔN mở đầu bằng hai chữ số mã tỉnh (11-99), rồi 1-2 chữ cái
# sê-ri, rồi 4-6 chữ số. Bao được cả ô tô (29A12345), xe máy (29X112345) và
# các sê-ri hai chữ như LD/DA.
VIETNAM_PLATE = re.compile(r"^[1-9][0-9][A-Z]{1,2}[0-9]{4,6}$")


def normalize_plate(value: str) -> str:
    """Return an uppercase compact plate value safe for matching and filenames."""
    return NON_ALNUM.sub("", value.upper())


def is_vietnamese_plate(value: str) -> bool:
    return bool(VIETNAM_PLATE.match(normalize_plate(value)))


def is_loose_plate(value: str) -> bool:
    """Luật lỏng: chỉ cần đủ dài, có vài chữ số và ít nhất một chữ cái."""
    normalized = normalize_plate(value)
    if not 5 <= len(normalized) <= 12:
        return False
    digit_count = sum(character.isdigit() for character in normalized)
    alpha_count = sum(character.isalpha() for character in normalized)
    return digit_count >= 3 and alpha_count >= 1


def is_plausible_plate(value: str, *, vietnam_only: bool = True) -> bool:
    """Lọc chuỗi OCR đọc ra trước khi lưu thành sự kiện.

    Mặc định BẮT BUỘC đúng định dạng Việt Nam. Luật lỏng trước đây chỉ đòi "dài
    5-12 ký tự, có 3 số và 1 chữ" nên lọt gần như mọi thứ: đối chiếu 15.359 bản
    ghi đã lưu thì 32% (4.988 bản) không phải biển Việt Nam. Chúng đến từ xe ở
    xa — biển chỉ 9-33px, OCR không đọc nổi nhưng vẫn đoán bừa ra một chuỗi.
    Dạng lọt nhiều nhất đều MỞ ĐẦU BẰNG CHỮ CÁI (AAA9999, AA99999, A9999), thứ
    không biển Việt Nam nào có.

    Kiểm tra 25 mẫu ngẫu nhiên bị luật chặt loại: không mẫu nào trông như biển
    thật. Vẫn để lối thoát vietnam_only=False phòng khi cần đọc biển nước ngoài.
    """
    if vietnam_only:
        return is_vietnamese_plate(value)
    return is_loose_plate(value)


def display_plate(value: str) -> str:
    """Format common Vietnamese plates while retaining unknown formats unchanged."""
    normalized = normalize_plate(value)

    # Common car form: 38A35210 -> 38A-352.10
    car_match = re.fullmatch(r"(\d{2})([A-Z])(\d{5})", normalized)
    if car_match:
        province, series, digits = car_match.groups()
        return f"{province}{series}-{digits[:3]}.{digits[3:]}"

    # Common motorbike form: 38P157793 -> 38-P1 577.93
    bike_match = re.fullmatch(r"(\d{2})([A-Z]\d)(\d{5})", normalized)
    if bike_match:
        province, series, digits = bike_match.groups()
        return f"{province}-{series} {digits[:3]}.{digits[3:]}"

    return normalized

