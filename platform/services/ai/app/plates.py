from __future__ import annotations

import re
from dataclasses import dataclass


ALNUM = re.compile(r"[^A-Z0-9]")
STANDARD = re.compile(r"^(?:0[1-9]|[1-9]\d)[A-Z]{1,2}\d{4,5}$")
DIPLOMATIC = re.compile(r"^(?:0[1-9]|[1-9]\d)(?:NG|QT)\d{4,5}$")
MILITARY = re.compile(r"^[A-Z]2\d{4,6}$")

PROVINCES = {
    "11": "Cao Bằng", "12": "Lạng Sơn", "14": "Quảng Ninh", "15": "Hải Phòng", "16": "Hải Phòng",
    "17": "Thái Bình", "18": "Nam Định", "19": "Phú Thọ", "20": "Thái Nguyên", "21": "Yên Bái",
    "22": "Tuyên Quang", "23": "Hà Giang", "24": "Lào Cai", "25": "Lai Châu", "26": "Sơn La",
    "27": "Điện Biên", "28": "Hòa Bình", "29": "Hà Nội", "30": "Hà Nội", "31": "Hà Nội",
    "32": "Hà Nội", "33": "Hà Nội", "40": "Hà Nội", "34": "Hải Dương", "35": "Ninh Bình",
    "36": "Thanh Hóa", "37": "Nghệ An", "38": "Hà Tĩnh", "43": "Đà Nẵng", "47": "Đắk Lắk",
    "48": "Đắk Nông", "49": "Lâm Đồng", "50": "TP.HCM", "51": "TP.HCM", "52": "TP.HCM",
    "53": "TP.HCM", "54": "TP.HCM", "55": "TP.HCM", "56": "TP.HCM", "57": "TP.HCM",
    "58": "TP.HCM", "59": "TP.HCM", "60": "Đồng Nai", "61": "Bình Dương", "62": "Long An",
    "63": "Tiền Giang", "64": "Vĩnh Long", "65": "Cần Thơ", "66": "Đồng Tháp", "67": "An Giang",
    "68": "Kiên Giang", "69": "Cà Mau", "70": "Tây Ninh", "71": "Bến Tre", "72": "Bà Rịa - Vũng Tàu",
    "73": "Quảng Bình", "74": "Quảng Trị", "75": "Thừa Thiên Huế", "76": "Quảng Ngãi",
    "77": "Bình Định", "78": "Phú Yên", "79": "Khánh Hòa", "81": "Gia Lai", "82": "Kon Tum",
    "83": "Sóc Trăng", "84": "Trà Vinh", "85": "Ninh Thuận", "86": "Bình Thuận", "88": "Vĩnh Phúc",
    "89": "Hưng Yên", "90": "Hà Nam", "92": "Quảng Nam", "93": "Bình Phước", "94": "Bạc Liêu",
    "95": "Hậu Giang", "97": "Bắc Kạn", "98": "Bắc Giang", "99": "Bắc Ninh"
}



@dataclass(frozen=True, slots=True)
class PlateResult:
    text: str
    valid: bool
    province_code: str
    province_name: str
    plate_type: str


def normalize_plate(value: str) -> str:
    return ALNUM.sub("", value.upper())[:12]


def classify_plate(value: str, color: str = "unknown") -> PlateResult:
    text = normalize_plate(value)
    province = text[:2] if len(text) >= 2 and text[:2].isdigit() else ""
    if DIPLOMATIC.fullmatch(text):
        kind = "diplomatic"
    elif MILITARY.fullmatch(text):
        kind = "military"
    elif STANDARD.fullmatch(text):
        kind = "motorbike" if len(text) >= 9 and len(text[2:4].rstrip("0123456789")) >= 1 else "vehicle"
    else:
        kind = "unknown"
    if color in {"white", "yellow", "blue", "red"} and kind == "vehicle":
        kind = {"white": "civil", "yellow": "commercial", "blue": "government", "red": "military"}[color]
    return PlateResult(text=text, valid=kind != "unknown", province_code=province, province_name=PROVINCES.get(province, ""), plate_type=kind)
