import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from app.database import CameraRecord
from app.worker import RecognitionWorker


class _FakeEngine:
    ready = False
    last_error = None


class RecognitionWorkerStreamTest(TestCase):
    def _worker(self, data_dir: Path, rtsp_url: str) -> RecognitionWorker:
        settings = SimpleNamespace(
            data_dir=data_dir,
            ai_enabled=False,
            ai_queue_max_items=2,
            ai_resume_queue=False,
            ai_reconnect_seconds=1,
            go2rtc_rtsp_base="rtsp://go2rtc:8554",
        )
        processor = SimpleNamespace(engine=_FakeEngine())
        camera = CameraRecord(
            id="cam_test",
            name="Test camera",
            location="Test",
            rtsp_url=rtsp_url,
        )
        return RecognitionWorker(settings, processor, camera)

    def test_network_camera_uses_go2rtc_rtsp(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            worker = self._worker(
                Path(directory),
                "rtsp://nvr.example.invalid/private",
            )

            self.assertEqual(
                worker._capture_url(),
                "rtsp://go2rtc:8554/cam_test",
            )

    def test_file_camera_uses_local_file_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            worker = self._worker(
                Path(directory),
                "file:///data/videos/test.mp4",
            )

            self.assertEqual(
                worker._capture_url(),
                "/data/videos/test.mp4",
            )
