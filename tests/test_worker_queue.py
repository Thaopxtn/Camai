import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from app.database import CameraRecord
from app.worker import RecognitionWorker


class _FakeEngine:
    ready = False
    last_error = None


class RecognitionWorkerQueueTest(TestCase):
    def _worker(self, data_dir: Path) -> RecognitionWorker:
        settings = SimpleNamespace(
            data_dir=data_dir,
            ai_enabled=False,
            ai_queue_max_items=4,
            ai_queue_max_retries=1,
            ai_resume_queue=False,
            ai_reconnect_seconds=1,
        )
        processor = SimpleNamespace(engine=_FakeEngine())
        camera = CameraRecord(
            id="cam_test",
            name="Test camera",
            location="Test",
            rtsp_url="file:///data/videos/test.mp4",
        )
        return RecognitionWorker(settings, processor, camera)

    def test_failed_item_is_persisted_then_quarantined_after_retry_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            worker = self._worker(Path(directory))
            queue_dir = Path(directory) / "queue" / "cam_test"
            item_id = "retry_me"
            item = {
                "id": item_id,
                "queued_at": "2026-07-29T00:00:00+00:00",
                "full_frame_path": str(queue_dir / f"{item_id}_full.jpg"),
                "roi_frame_path": str(queue_dir / f"{item_id}_roi.jpg"),
                "json_path": str(queue_dir / f"{item_id}.json"),
                "thumbnail": "",
            }
            Path(item["full_frame_path"]).write_bytes(b"full")
            Path(item["roi_frame_path"]).write_bytes(b"roi")
            Path(item["json_path"]).write_text(
                json.dumps(item),
                encoding="utf-8",
            )

            worker._retry_or_quarantine(item, RuntimeError("temporary"))

            persisted = json.loads(Path(item["json_path"]).read_text("utf-8"))
            self.assertEqual(persisted["attempts"], 1)
            self.assertEqual(worker.status()["queue_size"], 1)

            retried = worker._queue.get_nowait()
            worker._queue.task_done()
            worker._retry_or_quarantine(retried, RuntimeError("permanent"))

            quarantine = (
                Path(directory) / "queue_quarantine" / "cam_test"
            )
            self.assertFalse(Path(item["json_path"]).exists())
            self.assertTrue((quarantine / f"{item_id}.json").exists())
            self.assertTrue((quarantine / f"{item_id}_full.jpg").exists())
            self.assertTrue((quarantine / f"{item_id}_roi.jpg").exists())

    def test_file_completion_marker_survives_worker_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            first_worker = self._worker(data_dir)

            first_worker._mark_file_completed()
            restarted_worker = self._worker(data_dir)

            self.assertTrue(restarted_worker.status()["file_completed"])


    def test_queue_exposes_only_active_or_best_completed_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            worker = self._worker(Path(directory))
            raw_item = {
                "id": "raw_motion",
                "queued_at": "2026-07-29T00:00:00+00:00",
                "thumbnail": "raw",
            }
            worker._queue.put_nowait(raw_item)

            self.assertEqual(worker.get_queue_snapshot(), [])

            worker._record_committed_events(
                [
                    {
                        "id": 42,
                        "captured_at": "2026-07-29T00:00:01+00:00",
                        "display_plate": "30A-123.45",
                        "image_path": "/media/best.jpg",
                        "thumbnail": "best",
                        "quality_score": 87.5,
                        "plate_area_px": 6400,
                        "sharpness": 720.0,
                        "track_hits": 6,
                    }
                ]
            )

            items = worker.get_queue_snapshot()
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["id"], "event-42")
            self.assertEqual(items[0]["kind"], "completed_track")
            self.assertEqual(items[0]["image_url"], "/media/best.jpg")
            self.assertEqual(items[0]["plate"], "30A-123.45")
            self.assertEqual(items[0]["quality_score"], 87.5)
            self.assertEqual(items[0]["track_hits"], 6)
            self.assertIn("6 khung", items[0]["status"])

    def test_motion_crop_expands_and_clamps_to_frame(self) -> None:
        expanded = RecognitionWorker._expand_motion_box(
            (100, 100, 200, 200), 400, 300
        )
        edge = RecognitionWorker._expand_motion_box(
            (5, 10, 45, 50), 400, 300
        )

        self.assertEqual(expanded, (25, 25, 275, 275))
        self.assertEqual(edge[:2], (0, 0))
