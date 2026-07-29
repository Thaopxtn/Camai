import tempfile
from pathlib import Path
from unittest import TestCase

import numpy as np

from app.vehicle import VehicleDetection, VehicleDetector, VehicleTracker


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


class VehicleTrackerTest(TestCase):
    def test_track_id_stays_stable_for_moving_vehicle(self) -> None:
        tracker = VehicleTracker(max_missed_frames=2)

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
        tracker = VehicleTracker(max_missed_frames=2)
        tracker.update([_detection((10, 10, 50, 70))], 320, 180)

        first_miss = tracker.update([], 320, 180)
        second_miss = tracker.update([], 320, 180)
        expired = tracker.update([], 320, 180)

        self.assertTrue(first_miss[0]["predicted"])
        self.assertEqual(first_miss[0]["missed"], 1)
        self.assertEqual(second_miss[0]["missed"], 2)
        self.assertEqual(second_miss[0]["track_id"], "V0001")
        self.assertEqual(expired, [])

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

