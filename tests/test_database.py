import tempfile
from pathlib import Path
from unittest import TestCase

from app.database import EventDatabase, EventRecord


class EventDatabaseTest(TestCase):
    def test_insert_search_and_stats(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = EventDatabase(Path(directory) / "test.sqlite3")
            event_id = database.insert(
                EventRecord(
                    plate="38A35210",
                    display_plate="38A-352.10",
                    ocr_confidence=0.91,
                    detection_confidence=0.88,
                    captured_at="2026-07-19T09:30:00+00:00",
                    camera="Camera 1",
                    location="Cổng chính",
                    vehicle_type="Xe ô tô",
                    image_path="/media/scene.jpg",
                    plate_image_path="/media/plate.jpg",
                )
            )

            self.assertGreater(event_id, 0)
            result = database.list_events(search="38A")
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["plate"], "38A35210")
            self.assertEqual(database.stats()["unique_plates"], 1)

