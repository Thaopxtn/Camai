import io
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from app.database import CameraRecord
from app.vehicle import VehicleDetection
from app.worker import FFmpegMjpegCapture, LATEST_TRACKING_DATA, RecognitionWorker


class _FakeEngine:
    ready = False
    last_error = None

class _FakeVehicleDetector:
    ready = True
    last_error = None
    provider = "CUDAExecutionProvider"

    def __init__(self) -> None:
        self.offset = 0

    def predict(self, _frame):
        self.offset += 5
        return [
            VehicleDetection(
                box=(20 + self.offset, 20, 80 + self.offset, 60),
                class_id=3,
                category="Xe máy",
                score=0.88,
            )
        ]

    @staticmethod
    def last_call_stats():
        return {"wait_ms": 1.0, "inference_ms": 12.0}



class _FakeCapture:
    is_rate_limited = True
    def __init__(self, worker: RecognitionWorker) -> None:
        self.worker = worker
        self.read_count = 0
        self.grab_count = 0
        self.released = False

    def isOpened(self) -> bool:
        return True

    def set(self, prop: int, value: float) -> bool:
        return True

    def read(self):
        self.read_count += 1
        if self.read_count >= 3:
            self.worker._stop_event.set()
        return True, np.zeros((64, 64, 3), dtype=np.uint8)

    def grab(self) -> bool:
        self.grab_count += 1
        self.worker._stop_event.set()
        return True

    def release(self) -> None:
        self.released = True


class _FakeProcess:
    def __init__(self, payload: bytes) -> None:
        self.stdout = io.BytesIO(payload)
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None) -> int:
        self.returncode = 0 if self.returncode is None else self.returncode
        return self.returncode


class RecognitionWorkerCaptureTest(TestCase):
    def test_ffmpeg_pipe_decodes_jpeg_as_bgr_and_releases_process(self) -> None:
        source = np.zeros((16, 24, 3), dtype=np.uint8)
        source[:, :, 0] = 255
        ok, encoded = cv2.imencode(".jpg", source)
        self.assertTrue(ok)
        process = _FakeProcess(b"ignored-prefix" + encoded.tobytes())

        with patch("app.worker.subprocess.Popen", return_value=process) as popen:
            capture = FFmpegMjpegCapture("rtsp://go2rtc:8554/cam_test", 2.5)
            opened, frame = capture.read()
            capture.release()
            capture.release()

        self.assertTrue(opened)
        self.assertIsNotNone(frame)
        self.assertEqual(frame.shape, (16, 24, 3))
        self.assertGreater(int(frame[0, 0, 0]), int(frame[0, 0, 2]))
        command = popen.call_args.args[0]
        self.assertIn("rtsp://go2rtc:8554/cam_test", command)
        # "-stimeout" là tên tuỳ chọn ffmpeg đang dùng cho hết giờ đọc RTSP.
        self.assertIn("-stimeout", command)
        self.assertNotIn("-rw_timeout", command)
        self.assertEqual(command[command.index("-vf") + 1], "fps=2.5")
        self.assertNotIn("shell", popen.call_args.kwargs)
        self.assertTrue(process.terminated)
        self.assertFalse(process.killed)

    def test_live_capture_uses_ffmpeg_pipe_and_releases_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = SimpleNamespace(
                data_dir=Path(directory),
                ai_enabled=True,
                ai_queue_max_items=2,
                ai_resume_queue=False,
                ai_reconnect_seconds=1,
                ai_fps=2.0,
                ai_max_frame_width=1280,
                ai_roi_y_min_ratio=0.3,
                ai_full_scan_interval_seconds=2.0,
                ai_motion_min_area_ratio=0.001,
                ai_file_loop=False,
                go2rtc_rtsp_base="rtsp://go2rtc:8554",
            )
            processor = SimpleNamespace(engine=_FakeEngine())
            camera = CameraRecord(
                id="cam_test",
                name="Test camera",
                location="Test",
                rtsp_url="rtsp://nvr.example.invalid/private",
            )
            worker = RecognitionWorker(settings, processor, camera)
            capture = _FakeCapture(worker)

            with (
                patch("app.worker.FFmpegMjpegCapture", return_value=capture),
                patch.object(worker, "_detect_and_track_vehicles") as detect,
            ):
                worker._capture_session()

            self.assertEqual(capture.grab_count, 0)
            self.assertEqual(capture.read_count, 3)
            # Lượt read thứ 3 của _FakeCapture bật cờ dừng, và vòng lặp kiểm tra
            # cờ đó TRƯỚC khi xử lý khung, nên khung thứ 3 không được nhận diện.
            self.assertEqual(detect.call_count, 2)
            self.assertEqual(worker.drops_counter.get_fps(), 0)
            self.assertTrue(capture.released)

    def test_vehicle_tracking_publishes_stable_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = SimpleNamespace(
                data_dir=Path(directory),
                ai_enabled=False,
                ai_queue_max_items=2,
                ai_resume_queue=False,
                ai_reconnect_seconds=1,
                vehicle_track_max_missed_frames=3,
                # Mặc định là 2 (thấy hai lần mới công bố, chống hộp ảo). Kiểm
                # thử này đo mã bám có GIỮ NGUYÊN qua các khung hay không, nên
                # cho công bố ngay từ khung đầu.
                vehicle_track_min_hits=1,
            )
            processor = SimpleNamespace(engine=_FakeEngine())
            camera = CameraRecord(
                id="cam_vehicle",
                name="Vehicle camera",
                location="Test",
                rtsp_url="rtsp://nvr.example.invalid/private",
            )
            detector = _FakeVehicleDetector()
            worker = RecognitionWorker(
                settings,
                processor,
                camera,
                detector,
            )
            frame = np.zeros((180, 320, 3), dtype=np.uint8)

            worker._detect_and_track_vehicles(
                frame,
                frame_captured_at=1000.0,
            )
            first = LATEST_TRACKING_DATA[camera.id]
            first_track_id = first["objects"][0]["track_id"]
            worker._detect_and_track_vehicles(
                frame,
                frame_captured_at=1000.5,
            )
            second = LATEST_TRACKING_DATA[camera.id]

            self.assertEqual(first_track_id, "V0001")
            self.assertEqual(
                second["objects"][0]["track_id"],
                first_track_id,
            )
            self.assertEqual(second["objects"][0]["hits"], 2)
            self.assertEqual(first["captured_at"], 1000.0)
            self.assertEqual(second["captured_at"], 1000.5)
            self.assertEqual(second["video_lead_seconds"], 0.45)
            self.assertEqual(worker.status()["tracked_vehicles"], 1)
            self.assertEqual(
                worker.status()["vehicle_provider"],
                "CUDAExecutionProvider",
            )

    def test_vehicle_tracking_keeps_boxes_through_configured_misses(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = SimpleNamespace(
                data_dir=Path(directory),
                ai_enabled=False,
                ai_queue_max_items=2,
                ai_resume_queue=False,
                ai_reconnect_seconds=1,
                vehicle_track_max_missed_frames=3,
                vehicle_track_min_hits=1,
                # Kiểm thử này khẳng định hộp dự đoán còn được công bố qua CẢ BA
                # khung mất dấu; mặc định chỉ cho một khung nên phải nới ra đúng
                # bằng số khung đang kiểm.
                vehicle_track_max_display_missed=3,
            )
            processor = SimpleNamespace(engine=_FakeEngine())
            camera = CameraRecord(
                id="cam_vehicle_misses",
                name="Vehicle camera",
                location="Test",
                rtsp_url="rtsp://nvr.example.invalid/private",
            )
            detector = _FakeVehicleDetector()
            worker = RecognitionWorker(
                settings,
                processor,
                camera,
                detector,
            )
            frame = np.zeros((180, 320, 3), dtype=np.uint8)
            detection = VehicleDetection(
                box=(25, 20, 85, 60),
                class_id=3,
                category="Xe may",
                score=0.88,
            )

            with patch.object(
                detector,
                "predict",
                side_effect=[[detection], [], [], [], []],
            ):
                worker._detect_and_track_vehicles(frame)
                for missed in range(1, 4):
                    worker._detect_and_track_vehicles(frame)
                    objects = LATEST_TRACKING_DATA[camera.id]["objects"]
                    self.assertEqual(len(objects), 1)
                    self.assertEqual(objects[0]["missed"], missed)
                    self.assertTrue(objects[0]["predicted"])
                worker._detect_and_track_vehicles(frame)

            self.assertEqual(
                LATEST_TRACKING_DATA[camera.id]["objects"],
                [],
            )
