import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from app.vehicle import (
    UltralyticsVehicleDetector,
    VehicleDetection,
    VehicleDetector,
    VehicleTracker,
)


def _detection(
    box: tuple[int, int, int, int],
    *,
    category: str = "Xe máy",
    score: float = 0.8,
) -> VehicleDetection:
    return VehicleDetection(
        box=box,
        class_id=3,
        category=category,
        score=score,
    )


class VehicleDetectorTest(TestCase):
    def test_preprocess_keeps_bgr_and_letterboxes(self) -> None:
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        frame[:, :, 0] = 255

        tensor, ratio = VehicleDetector._preprocess(frame)

        self.assertEqual(tensor.shape, (3, 640, 640))
        self.assertAlmostEqual(ratio, 3.2)
        self.assertEqual(int(tensor[0, 20, 20]), 255)
        self.assertEqual(int(tensor[2, 20, 20]), 0)
        self.assertEqual(int(tensor[0, 500, 20]), 114)

    def test_nms_removes_overlapping_lower_score_box(self) -> None:
        boxes = np.array(
            [
                [10, 10, 110, 110],
                [15, 15, 105, 105],
                [200, 200, 260, 260],
            ],
            dtype=np.float32,
        )
        scores = np.array([0.9, 0.7, 0.8], dtype=np.float32)

        keep = VehicleDetector._nms(boxes, scores, 0.45)

        self.assertEqual(keep, [0, 2])

    def test_missing_model_is_reported_lazily(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            detector = VehicleDetector(Path(directory) / "missing.onnx")

            with self.assertRaises(FileNotFoundError):
                detector.predict(np.zeros((32, 32, 3), dtype=np.uint8))

            self.assertIn("Vehicle model not found", detector.last_error)


class _FakeBoxes:
    def __init__(self) -> None:
        self.xyxy = np.array(
            [[-5.0, 10.0, 210.0, 90.0], [20.0, 20.0, 50.0, 70.0]],
            dtype=np.float32,
        )
        self.conf = np.array([0.91, 0.95], dtype=np.float32)
        self.cls = np.array([2, 0], dtype=np.float32)

    def __len__(self) -> int:
        return len(self.conf)


class _FakeUltralyticsModel:
    def __init__(self) -> None:
        self.kwargs = None

    def predict(self, **kwargs):
        self.kwargs = kwargs
        return [SimpleNamespace(boxes=_FakeBoxes())]


class UltralyticsVehicleDetectorTest(TestCase):
    def test_auto_device_prefers_cuda(self) -> None:
        detector = UltralyticsVehicleDetector(Path("yolo26s.pt"))
        torch_module = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: True)
        )

        self.assertEqual(detector._select_device(torch_module), 0)

    def test_explicit_cuda_requires_available_gpu(self) -> None:
        detector = UltralyticsVehicleDetector(
            Path("yolo26s.pt"),
            device="cuda",
        )
        torch_module = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: False)
        )

        with self.assertRaisesRegex(RuntimeError, "CUDA"):
            detector._select_device(torch_module)

    def test_predict_filters_classes_clips_boxes_and_uses_fp16(self) -> None:
        detector = UltralyticsVehicleDetector(
            Path("yolo26s.pt"),
            confidence_threshold=0.12,
            image_size=960,
            max_detections=300,
        )
        model = _FakeUltralyticsModel()
        detector._model = model
        detector._resolved_device = 0
        detector.provider = "ultralytics:cuda:0"

        detections = detector.predict(
            np.zeros((100, 200, 3), dtype=np.uint8)
        )

        self.assertEqual(len(detections), 1)
        self.assertEqual(detections[0].box, (0, 10, 200, 90))
        self.assertEqual(detections[0].class_id, 2)
        self.assertEqual(detections[0].category, "\u00d4 t\u00f4")
        self.assertAlmostEqual(detections[0].score, 0.91, places=5)
        self.assertEqual(model.kwargs["device"], 0)
        self.assertEqual(model.kwargs["imgsz"], 960)
        self.assertEqual(model.kwargs["conf"], 0.12)
        self.assertEqual(model.kwargs["quantize"], 16)
        self.assertEqual(model.kwargs["classes"], [1, 2, 3, 5, 7])
        self.assertFalse(model.kwargs["agnostic_nms"])
        self.assertTrue(detector.ready)

    def test_model_load_error_is_reported_lazily(self) -> None:
        detector = UltralyticsVehicleDetector(Path("missing.pt"))
        with patch.object(
            detector,
            "_create_model",
            side_effect=FileNotFoundError("missing model"),
        ):
            # Nhận diện xe chạy ở tiến trình riêng nên lỗi phải đi qua ranh giới
            # tiến trình: nó bị chuyển thành chuỗi rồi ném lại thành RuntimeError,
            # KHÔNG còn giữ nguyên FileNotFoundError. Điều cần bảo đảm là lỗi
            # vẫn nổi lên ở lần predict đầu và không bị nuốt mất nội dung.
            with self.assertRaises(RuntimeError) as raised:
                detector.predict(np.zeros((32, 32, 3), dtype=np.uint8))

        self.assertIn("missing model", str(raised.exception))
        self.assertIn("missing model", detector.last_error)


class VehicleTrackerTest(TestCase):
    def test_strong_vehicle_is_published_on_first_frame(self) -> None:
        tracker = VehicleTracker(
            min_hits=2,
            immediate_display_confidence=0.65,
        )

        strong = tracker.update(
            [_detection((100, 100, 150, 180), score=0.76)],
            640,
            360,
        )

        self.assertEqual(len(strong), 1)
        self.assertEqual(strong[0]["category"], "Xe máy")
        self.assertEqual(strong[0]["hits"], 1)

    def test_weak_vehicle_still_waits_for_confirmation(self) -> None:
        tracker = VehicleTracker(
            min_hits=2,
            immediate_display_confidence=0.65,
        )

        first = tracker.update(
            [_detection((100, 100, 150, 180), score=0.50)],
            640,
            360,
        )
        second = tracker.update(
            [_detection((102, 100, 152, 180), score=0.50)],
            640,
            360,
        )

        self.assertEqual(first, [])
        self.assertEqual(len(second), 1)

    def test_track_id_stays_stable_for_moving_vehicle(self) -> None:
        # min_hits=1: mặc định là 2 (cần thấy hai lần mới công bố, để chống hộp
        # ảo). Kiểm thử này đo tính ỔN ĐỊNH của mã bám, nên cho công bố ngay từ
        # khung đầu để không phải nạp thêm khung mồi làm loãng ý định.
        tracker = VehicleTracker(max_missed_frames=2, min_hits=1)

        first = tracker.update(
            [_detection((100, 100, 200, 220))],
            640,
            360,
        )
        second = tracker.update(
            [_detection((125, 105, 225, 225))],
            640,
            360,
        )

        self.assertEqual(first[0]["track_id"], "V0001")
        self.assertEqual(second[0]["track_id"], "V0001")
        self.assertEqual(second[0]["hits"], 2)
        self.assertFalse(second[0]["predicted"])

    def test_track_survives_short_miss_then_expires(self) -> None:
        # max_display_missed=2: mặc định là 1, tức hộp dự đoán chỉ được công bố
        # qua ĐÚNG một khung mất dấu. Kiểm thử này đo việc track sống qua vài
        # khung mất dấu rồi mới hết hạn, nên phải cho công bố đủ hai khung mới
        # thấy được điều đó.
        tracker = VehicleTracker(
            max_missed_frames=2, min_hits=1, max_display_missed=2
        )
        tracker.update([_detection((10, 10, 50, 70))], 320, 180)

        first_miss = tracker.update([], 320, 180)
        second_miss = tracker.update([], 320, 180)
        expired = tracker.update([], 320, 180)

        self.assertTrue(first_miss[0]["predicted"])
        self.assertEqual(first_miss[0]["missed"], 1)
        self.assertEqual(second_miss[0]["missed"], 2)
        self.assertEqual(second_miss[0]["track_id"], "V0001")
        self.assertEqual(expired, [])

    def test_predicted_track_outside_frame_is_not_published(self) -> None:
        tracker = VehicleTracker(max_missed_frames=3)
        tracker.update([_detection((50, 20, 80, 60))], 100, 180)
        tracker.update([_detection((75, 20, 100, 60))], 100, 180)

        tracker.update([], 100, 180)
        tracker.update([], 100, 180)
        predicted = tracker.update([], 100, 180)

        self.assertEqual(predicted, [])

    def test_two_nearby_vehicles_keep_distinct_ids(self) -> None:
        tracker = VehicleTracker(max_missed_frames=1)
        tracker.update(
            [
                _detection((20, 50, 80, 120)),
                _detection((180, 50, 240, 120), category="Ô tô"),
            ],
            400,
            240,
        )

        tracked = tracker.update(
            [
                _detection((35, 50, 95, 120)),
                _detection((165, 50, 225, 120), category="Ô tô"),
            ],
            400,
            240,
        )

        self.assertEqual(
            [item["track_id"] for item in tracked],
            ["V0001", "V0002"],
        )

