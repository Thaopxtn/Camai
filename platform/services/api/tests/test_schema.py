import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas import EventIngest, NvrCreate, WatchlistCreate


def test_nvr_rejects_url_and_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        NvrCreate(
            name="NVR",
            vendor="dahua",
            host="http://example.com",
            username="admin",
            password="secret",
            unexpected=True,
        )


def test_watchlist_normalizes_plate() -> None:
    item = WatchlistCreate(plate_pattern="38A-614.47", category="blacklist", label="Kiểm tra")
    assert item.plate_pattern == "38A61447"


def test_event_preserves_raw_ocr_text() -> None:
    event = EventIngest(
        camera_id=uuid.uuid4(),
        event_type="plate_detected",
        occurred_at=datetime.now(timezone.utc),
        plate_text="38a-614.47",
        raw_plate_text=" 38a-614.47 ",
    )
    assert event.plate_text == "38A61447"
    assert event.raw_plate_text == "38A-614.47"


def test_event_rejects_snapshot_path_traversal() -> None:
    with pytest.raises(ValidationError):
        EventIngest(
            camera_id=uuid.uuid4(),
            event_type="plate_detected",
            occurred_at=datetime.now(timezone.utc),
            snapshot_storage_key="../secrets.env",
        )
