from app.models import Base


def test_required_tables_are_registered() -> None:
    expected = {
        "camera", "nvr", "stream", "vehicle", "plate", "snapshot", "event",
        "playback", "user", "role", "permission", "audit_log", "settings", "ai_model",
    }
    assert expected.issubset(Base.metadata.tables)
