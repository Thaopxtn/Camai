from __future__ import annotations

import re
from dataclasses import dataclass


ALNUM = re.compile(r"[^A-Z0-9]")
STANDARD = re.compile(r"^(?:0[1-9]|[1-9]\d)[A-Z]{1,2}\d{4,5}$")
DIPLOMATIC = re.compile(r"^(?:0[1-9]|[1-9]\d)(?:NG|QT)\d{4,5}$")
MILITARY = re.compile(r"^[A-Z]{2}\d{4,6}$")


@dataclass(frozen=True, slots=True)
class PlateResult:
    text: str
    valid: bool
    province_code: str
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
    return PlateResult(text=text, valid=kind != "unknown", province_code=province, plate_type=kind)
