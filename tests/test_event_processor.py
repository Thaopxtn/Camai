import base64
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

import cv2
import numpy as np

from app.lpr import PlatePrediction
from app.worker import ActiveTrack, EventProcessor


class _FakeDatabase:
    def __init__(self) -> None:
        self.records = []

    def insert(self, record) -> int:
        self.records.append(record)
        return len(self.records)


class _FakeEngine:
    def __init__(self, predictions) -> None:
        self.predictions = predictions

    def predict(self, _frame):
        return list(self.predictions)


def _prediction(
    plate: str,
    box: tuple[int, int, int, int],
    ocr_confidence: float = 0.9,
    detection_confidence: float = 0.9,
) -> PlatePrediction:
    return PlatePrediction(
        plate=plate,
        display_plate=plate,
        ocr_confidence=ocr_confidence,
        detection_confidence=detection_confidence,
        box=box,
        region="vn",
    )


class EventProcessorTest(TestCase):
    def _settings(self, event_dir: Path):
        return SimpleNamespace(
            event_dir=event_dir,
            ai_min_ocr_confidence=0.5,
            ai_min_detection_confidence=0.3,
            ai_event_cooldown_seconds=12,
            ai_track_timeout_seconds=1.5,
        )

    def test_track_retains_larger_sharper_observation(self) -> None:
        first_prediction = _prediction(
            "30A12345",
            (20, 30, 60, 50),
            ocr_confidence=0.98,
            detection_confidence=0.98,
        )
        better_prediction = _prediction(
            "30A12345",
            (100, 80, 220, 130),
            ocr_confidence=0.90,
            detection_confidence=0.90,
        )
        first_frame = np.full((240, 400, 3), 100, dtype=np.uint8)
        better_frame = np.full((240, 400, 3), 128, dtype=np.uint8)
        checkerboard = (
            np.indices((50, 120)).sum(axis=0) % 2 * 255
        ).astype(np.uint8)
        better_frame[80:130, 100:220] = np.repeat(
            checkerboard[:, :, None], 3, axis=2
        )

        track = ActiveTrack(
            first_prediction,
            first_frame,
            "Gate",
            "Entrance",
            "cam_1",
            "2026-07-29T10:00:00.000+00:00",
            False,
        )
        updated = track.update(
            better_prediction,
            better_frame,
            "2026-07-29T10:00:00.500+00:00",
        )
        snapshot = track.snapshot()

        self.assertTrue(updated)
        self.assertEqual(track.best_plate_area, 6_000)
        self.assertGreater(track.best_sharpness, 500.0)
        self.assertEqual(track.hit_count, 2)
        self.assertEqual(
            track.captured_at, "2026-07-29T10:00:00.500+00:00"
        )
        self.assertEqual(snapshot["kind"], "active_track")
        self.assertEqual(snapshot["plate_area_px"], 6_000)
        self.assertGreater(len(base64.b64decode(snapshot["thumbnail"])), 100)
        self.assertEqual(snapshot["track_hits"], 2)
        self.assertEqual(snapshot["track_ended_at"], track.last_captured_at)


    def test_one_track_cannot_match_two_detections_in_same_frame(self) -> None:
        predictions = [
            _prediction("30A12345", (20, 40, 100, 70)),
            _prediction("30A12345", (24, 42, 104, 72)),
        ]
        with tempfile.TemporaryDirectory() as directory:
            processor = EventProcessor(
                self._settings(Path(directory)),
                _FakeDatabase(),
                _FakeEngine(predictions),
            )
            frame = np.zeros((180, 320, 3), dtype=np.uint8)

            processor.analyze_and_store(
                frame,
                "cam_1",
                "Gate",
                "Entrance",
            )

            self.assertEqual(len(processor._active_tracks["cam_1"]), 2)
            events = processor.flush_expired("cam_1", force=True)

            self.assertEqual(len(events), 1)

    def test_tracks_are_isolated_by_camera_id_and_keep_capture_time(self) -> None:
        captured_at = "2026-07-29T10:11:12.123+00:00"
        prediction = _prediction("51A99999", (80, 70, 170, 105))
        with tempfile.TemporaryDirectory() as directory:
            database = _FakeDatabase()
            processor = EventProcessor(
                self._settings(Path(directory)),
                database,
                _FakeEngine([prediction]),
            )
            frame = np.zeros((240, 400, 3), dtype=np.uint8)

            processor.analyze_and_store(
                frame,
                "cam_1",
                "Shared name",
                "Entrance",
                captured_at=captured_at,
            )
            processor.analyze_and_store(
                frame,
                "cam_2",
                "Shared name",
                "Exit",
                captured_at=captured_at,
            )
            events = processor.flush_expired("cam_1", force=True)

            self.assertEqual(set(processor._active_tracks), {"cam_1", "cam_2"})
            self.assertEqual(len(processor._active_tracks["cam_2"]), 1)
            self.assertEqual(events[0]["captured_at"], captured_at)
            self.assertEqual(events[0]["vehicle_type"], "Không phân loại")
            self.assertEqual(events[0]["track_hits"], 1)
            self.assertGreater(events[0]["quality_score"], 0)
            self.assertGreater(events[0]["plate_area_px"], 0)
            self.assertEqual(events[0]["kind"], "completed_track")
            self.assertTrue(events[0]["thumbnail"])
            self.assertEqual(events[0]["track_started_at"], captured_at)
            self.assertEqual(events[0]["track_ended_at"], captured_at)

    def test_manual_image_commits_immediately(self) -> None:
        prediction = _prediction("30A12345", (20, 40, 100, 70))
        with tempfile.TemporaryDirectory() as directory:
            database = _FakeDatabase()
            processor = EventProcessor(
                self._settings(Path(directory)),
                database,
                _FakeEngine([prediction]),
            )
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)

            events, predictions = processor.analyze_image_and_store(frame)

            self.assertEqual(len(events), 1)
            self.assertEqual(len(predictions), 1)
            self.assertEqual(events[0]["plate"], "30A12345")
            scene_path = (
                Path(directory) / Path(events[0]["image_path"]).name
            )
            scene = cv2.imread(str(scene_path))
            self.assertEqual(scene.shape[:2], (405, 720))
            self.assertFalse(
                any(
                    camera_id.startswith("manual:")
                    for camera_id in processor._active_tracks
                )
            )

    def test_vehicle_type_is_kept_in_completed_event(self) -> None:
        prediction = _prediction("30A12345", (20, 40, 100, 70))
        with tempfile.TemporaryDirectory() as directory:
            database = _FakeDatabase()
            processor = EventProcessor(
                self._settings(Path(directory)),
                database,
                _FakeEngine([prediction]),
            )
            frame = np.zeros((180, 320, 3), dtype=np.uint8)

            processor.analyze_and_store(
                frame,
                "cam_1",
                "Gate",
                "Entrance",
                vehicle_type="Xe máy",
            )
            events = processor.flush_expired("cam_1", force=True)

            self.assertEqual(events[0]["vehicle_type"], "Xe máy")
            self.assertEqual(database.records[0].vehicle_type, "Xe máy")
