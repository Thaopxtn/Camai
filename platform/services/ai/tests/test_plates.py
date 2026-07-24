from app.plates import classify_plate, normalize_plate


def test_normalize_plate() -> None:
    assert normalize_plate("38A-614.47") == "38A61447"


def test_classify_standard_and_diplomatic() -> None:
    assert classify_plate("38A61447").valid
    assert classify_plate("80NG12345").plate_type == "diplomatic"


def test_rejects_noise() -> None:
    assert not classify_plate("UNKNOWN").valid
