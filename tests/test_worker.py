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


class RecognitionWorkerTest(TestCase):
    def _build_worker(
        self,
        data_dir: Path,
        *,
        queue_max_items: int = 2,
    ) -> RecognitionWorker:
        settings = SimpleNamespace(
            data_dir=data_dir,
            ai_enabled=False,
            ai_queue_max_items=queue_max_items,
            ai_resume_queue=True,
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

    @staticmethod
    def _write_queue_item(queue_dir: Path, item_id: str, queued_at: str) -> None:
        item = {
            "id": item_id,
            "queued_at": queued_at,
            "full_frame_path": str(queue_dir / f"{item_id}_full.jpg"),
            "roi_frame_path": str(queue_dir / f"{item_id}_roi.jpg"),
            "json_path": str(queue_dir / f"{item_id}.json"),
            "thumbnail": "",
        }
        (queue_dir / f"{item_id}.json").write_text(
            json.dumps(item),
            encoding="utf-8",
        )

    def test_resume_queue_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            queue_dir = Path(directory) / "queue" / "cam_test"
            queue_dir.mkdir(parents=True)
            for index in range(5):
                self._write_queue_item(
                    queue_dir,
                    f"item{index}",
                    f"2026-07-28T00:00:0{index}+00:00",
                )

            worker = self._build_worker(Path(directory), queue_max_items=2)

            self.assertEqual(worker.status()["queue_size"], 2)

    def test_start_preserves_resumed_queue(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            queue_dir = Path(directory) / "queue" / "cam_test"
            queue_dir.mkdir(parents=True)
            self._write_queue_item(
                queue_dir,
                "pending",
                "2026-07-28T00:00:00+00:00",
            )
            worker = self._build_worker(Path(directory))

            worker.start()
            try:
                self.assertEqual(worker.status()["queue_size"], 1)
            finally:
                worker.stop()

    def test_status_includes_fps_counters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            worker = self._build_worker(Path(directory))

            fps = worker.status()["fps"]

            # vehicle_skips: số khung bỏ qua vì hàng đợi nhận diện xe quá tải.
            self.assertEqual(
                fps,
                {"ai": 0.0, "cam": 0.0, "drops": 0.0, "vehicle_skips": 0.0},
            )
