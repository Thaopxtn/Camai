from datetime import datetime, timezone

from app.models import Camera, Nvr, Playback
from app.playback import nvr_live_source, nvr_playback_source
from app.security import encrypt_secret


def make_nvr(vendor: str) -> Nvr:
    return Nvr(
        name="Test NVR",
        vendor=vendor,
        host="nvr.internal",
        http_port=8001,
        tcp_port=37771,
        rtsp_port=551,
        username_encrypted=encrypt_secret("operator"),
        password_encrypted=encrypt_secret("a@b:c"),
    )


def make_playback() -> Playback:
    return Playback(
        camera_id=None,
        start_at=datetime(2026, 7, 19, 3, 4, 5, tzinfo=timezone.utc),
        end_at=datetime(2026, 7, 19, 3, 4, 20, tzinfo=timezone.utc),
    )


def test_dahua_playback_uses_local_nvr_time_and_encoded_credentials() -> None:
    source = nvr_playback_source(make_nvr("dahua"), Camera(name="C1", stream_key="c1", channel=3), make_playback())
    assert "operator:a%40b%3Ac@nvr.internal:551" in source
    assert "channel=3" in source
    assert "starttime=2026_07_19_10_04_05" in source


def test_hikvision_playback_uses_utc_track_url() -> None:
    source = nvr_playback_source(make_nvr("hikvision"), Camera(name="C1", stream_key="c1", channel=3), make_playback())
    assert "/Streaming/tracks/301" in source
    assert "starttime=20260719T030405Z" in source


def test_live_substream_url_is_vendor_specific() -> None:
    dahua = nvr_live_source(make_nvr("dahua"), 2)
    hikvision = nvr_live_source(make_nvr("hikvision"), 2)
    assert dahua.endswith("/cam/realmonitor?channel=2&subtype=1")
    assert hikvision.endswith("/Streaming/channels/202")
