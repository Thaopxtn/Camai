import tempfile
from pathlib import Path
from unittest import TestCase

from app.database import EventDatabase, EventRecord


class EventDatabaseHealthTest(TestCase):
    def test_add_and_list_health_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = EventDatabase(Path(directory) / "test.sqlite3")
            database.add_health_log(
                "cam_a",
                "offline",
                "2026-07-28T01:00:00+00:00",
            )
            database.add_health_log(
                "cam_b",
                "online",
                "2026-07-28T01:30:00+00:00",
            )
            database.add_health_log(
                "cam_a",
                "online",
                "2026-07-28T02:00:00+00:00",
            )

            timeline = database.get_health_timeline(
                "cam_a",
                "2026-07-28T00:00:00+00:00",
            )

            self.assertEqual(
                timeline,
                [
                    {
                        "timestamp": "2026-07-28T01:00:00+00:00",
                        "status": "offline",
                    },
                    {
                        "timestamp": "2026-07-28T02:00:00+00:00",
                        "status": "online",
                    },
                ],
            )

    def test_clear_events(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = EventDatabase(Path(directory) / "test.sqlite3")
            database.insert(
                EventRecord(
                    plate="38A35210",
                    display_plate="38A-352.10",
                    ocr_confidence=0.91,
                    detection_confidence=0.88,
                    captured_at="2026-07-28T01:00:00+00:00",
                    camera="Camera 1",
                    location="Test",
                    vehicle_type="Car",
                    image_path="/media/scene.jpg",
                    plate_image_path="/media/plate.jpg",
                )
            )

            database.clear_events()

            self.assertEqual(database.list_events()["total"], 0)
