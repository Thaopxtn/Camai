from __future__ import annotations

import re


NON_ALNUM = re.compile(r"[^A-Z0-9]")


def normalize_plate(value: str) -> str:
    """Return an uppercase compact plate value safe for matching and filenames."""
    return NON_ALNUM.sub("", value.upper())


def is_plausible_plate(value: str) -> bool:
    """Conservative validation that supports Vietnamese and international plates."""
    normalized = normalize_plate(value)
    if not 5 <= len(normalized) <= 12:
        return False
    digit_count = sum(character.isdigit() for character in normalized)
    alpha_count = sum(character.isalpha() for character in normalized)
    return digit_count >= 3 and alpha_count >= 1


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

