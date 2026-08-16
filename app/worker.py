from __future__ import annotations

import base64
import json
import os
import logging
import queue
import subprocess
import threading
import time
import uuid
import collections
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .config import Settings
from .database import EventDatabase, EventRecord, CameraRecord
from .lpr import LprEngine, PlatePrediction
from .vehicle import VehicleDetector, VehicleTracker


LOGGER = logging.getLogger(__name__)

# Global tracking data for WebSocket
LATEST_TRACKING_DATA: dict[str, dict[str, Any]] = {}

# Loại phương tiện KHÔNG có biển số. Vẫn được nhận diện và hiện hộp trên tường
# video (có ích cho việc theo dõi giao thông), nhưng không đưa sang OCR.
# Giá trị phải khớp UltralyticsVehicleDetector.VEHICLE_CLASSES trong vehicle.py.
NO_PLATE_CATEGORIES = frozenset({"Xe đạp"})
UNKNOWN_VEHICLE_TYPE = "Không phân loại"

# Global lock to serialize cv2.VideoCapture calls and prevent FFmpeg/DNS segfaults
_CAPTURE_LOCK = threading.Lock()

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def epoch_to_utc(timestamp: float) -> str:
    if not timestamp:
        return utc_now()
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(
        timespec="milliseconds"
    )


class ActiveTrack:
    """Tracks a single vehicle as it moves through the camera frame.

    Collects all AI predictions for the same vehicle and retains
    only the best one (highest combined confidence score).
    """

    QUALITY_AREA_REFERENCE = 6_000.0
    QUALITY_SHARPNESS_REFERENCE = 500.0

    __slots__ = (
        "track_id", "plate", "best_prediction", "best_frame",
        "best_score", "last_center", "last_seen", "camera_name",
        "camera_location", "camera_id", "captured_at",
        "allow_duplicates", "hit_count", "first_seen",
        "first_captured_at", "last_captured_at", "best_plate_area",
        "best_sharpness", "best_thumbnail", "vehicle_type",
    )

    def __init__(
        self,
        prediction: PlatePrediction,
        frame_bgr: np.ndarray,
        camera_name: str,
        camera_location: str,
        camera_id: str,
        captured_at: str,
        allow_duplicates: bool,
        vehicle_type: str = UNKNOWN_VEHICLE_TYPE,
    ) -> None:
        quality, plate_area, sharpness = self._quality_metrics(
            prediction, frame_bgr
        )
        now = time.monotonic()
        self.track_id: str = uuid.uuid4().hex[:12]
        self.plate: str = prediction.plate
        self.best_prediction: PlatePrediction = prediction
        self.best_frame: np.ndarray = frame_bgr.copy()
        self.best_score: float = quality
        self.last_center: tuple[float, float] = self._center(prediction.box)
        self.first_seen: float = now
        self.last_seen: float = now
        self.camera_name: str = camera_name
        self.camera_location: str = camera_location
        self.camera_id: str = camera_id
        self.captured_at: str = captured_at
        self.first_captured_at: str = captured_at
        self.last_captured_at: str = captured_at
        self.allow_duplicates: bool = allow_duplicates
        self.vehicle_type: str = vehicle_type or UNKNOWN_VEHICLE_TYPE
        self.hit_count: int = 1
        self.best_plate_area: int = plate_area
        self.best_sharpness: float = sharpness
        self.best_thumbnail: str = self._build_thumbnail(
            prediction, frame_bgr
        )

    @classmethod
    def _quality_metrics(
        cls,
        prediction: PlatePrediction,
        frame_bgr: np.ndarray,
    ) -> tuple[float, int, float]:
        """Score readable observations, favouring a large, sharp plate."""
        frame_h, frame_w = frame_bgr.shape[:2]
        x1, y1, x2, y2 = prediction.box
        x1 = max(0, min(x1, frame_w))
        x2 = max(x1, min(x2, frame_w))
        y1 = max(0, min(y1, frame_h))
        y2 = max(y1, min(y2, frame_h))
        plate_area = max(0, (x2 - x1) * (y2 - y1))

        sharpness = 0.0
        exposure_score = 0.0
        plate_crop = frame_bgr[y1:y2, x1:x2]
        if plate_crop.size:
            gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            mean_luma = float(gray.mean())
            exposure_score = max(
                0.0, 1.0 - abs(mean_luma - 128.0) / 128.0
            )

        area_score = plate_area / (
            plate_area + cls.QUALITY_AREA_REFERENCE
        )
        sharpness_score = sharpness / (
            sharpness + cls.QUALITY_SHARPNESS_REFERENCE
        )
        quality = (
            prediction.ocr_confidence * 0.35
            + prediction.detection_confidence * 0.15
            + area_score * 0.35
            + sharpness_score * 0.10
            + exposure_score * 0.05
        )
        return quality, plate_area, sharpness

    @staticmethod
    def _center(box: tuple[int, int, int, int]) -> tuple[float, float]:
        x1, y1, x2, y2 = box
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

    def update(
        self,
        prediction: PlatePrediction,
        frame_bgr: np.ndarray,
        captured_at: str,
        vehicle_type: str = UNKNOWN_VEHICLE_TYPE,
    ) -> bool:
        """Update lifecycle state and retain only the best observation."""
        self.last_seen = time.monotonic()
        self.last_captured_at = captured_at
        self.last_center = self._center(prediction.box)
        self.hit_count += 1
        quality, plate_area, sharpness = self._quality_metrics(
            prediction, frame_bgr
        )
        if quality > self.best_score:
            self.best_score = quality
            self.best_prediction = prediction
            self.best_frame = frame_bgr.copy()
            self.plate = prediction.plate
            self.captured_at = captured_at
            self.best_plate_area = plate_area
            self.best_sharpness = sharpness
            self.best_thumbnail = self._build_thumbnail(
                prediction, frame_bgr
            )
            if vehicle_type and vehicle_type != UNKNOWN_VEHICLE_TYPE:
                self.vehicle_type = vehicle_type
            return True
        if (
            self.vehicle_type == UNKNOWN_VEHICLE_TYPE
            and vehicle_type
            and vehicle_type != UNKNOWN_VEHICLE_TYPE
        ):
            self.vehicle_type = vehicle_type
        return False

    @staticmethod
    def _build_thumbnail(
        prediction: PlatePrediction,
        frame_bgr: np.ndarray,
    ) -> str:
        """Build a wide vehicle-context preview around the detected plate."""
        frame_h, frame_w = frame_bgr.shape[:2]
        x1, y1, x2, y2 = prediction.box
        plate_w = max(1, x2 - x1)
        plate_h = max(1, y2 - y1)
        center_x = (x1 + x2) // 2
        center_y = (y1 + y2) // 2

        crop_w = min(frame_w, max(int(plate_w * 7.5), 720))
        crop_h = min(
            frame_h,
            max(int(crop_w * 9 / 16), int(plate_h * 7), 405),
        )
        crop_center_y = center_y - int(crop_h * 0.20)
        crop_x1 = max(0, min(center_x - crop_w // 2, frame_w - crop_w))
        crop_y1 = max(
            0, min(crop_center_y - crop_h // 2, frame_h - crop_h)
        )
        context = frame_bgr[
            crop_y1:crop_y1 + crop_h,
            crop_x1:crop_x1 + crop_w,
        ]
        if context.size == 0:
            return ""

        preview = context
        if context.shape[1] > 720:
            scale = 720 / context.shape[1]
            preview = cv2.resize(
                context,
                (720, max(1, int(context.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
        ok, encoded = cv2.imencode(
            ".jpg",
            preview,
            [int(cv2.IMWRITE_JPEG_QUALITY), 82],
        )
        if not ok:
            return ""
        return base64.b64encode(encoded.tobytes()).decode("ascii")

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": f"track-{self.track_id}",
            "queued_at": self.last_captured_at,
            "thumbnail": self.best_thumbnail,
            "status": f"Đang theo dõi • {self.hit_count} khung",
            "events_count": 0,
            "plate": self.best_prediction.display_plate,
            "vehicle_type": self.vehicle_type,
            "quality_score": round(self.best_score * 100.0, 1),
            "plate_area_px": self.best_plate_area,
            "sharpness": round(self.best_sharpness, 1),
            "track_hits": self.hit_count,
            "track_started_at": self.first_captured_at,
            "track_ended_at": self.last_captured_at,
            "kind": "active_track",
        }

    def age(self) -> float:
        """Seconds since last detection update."""
        return time.monotonic() - self.last_seen


class EventProcessor:
    # Max spatial distance (fraction of frame diagonal) to match a detection
    MATCH_MAX_DISTANCE_RATIO = 0.25
    # Min text similarity ratio to match plates
    MATCH_MIN_TEXT_SIMILARITY = 0.55

    def __init__(
        self,
        settings: Settings,
        database: EventDatabase,
        engine: LprEngine,
    ) -> None:
        self.settings = settings
        self.database = database
        self.engine = engine
        self.settings.event_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # Active tracks per camera_name
        self._active_tracks: dict[str, list[ActiveTrack]] = {}
        # Recently committed plates to prevent re-tracking immediately
        self._recently_committed: dict[str, float] = {}

    def analyze_and_store(
        self,
        frame_bgr: np.ndarray,
        camera_id: str,
        camera_name: str,
        camera_location: str,
        *,
        captured_at: str | None = None,
        allow_duplicates: bool = False,
        full_frame_bgr: np.ndarray | None = None,
        roi_x_offset: int = 0,
        roi_y_offset: int = 0,
        # (x, y, rộng, cao) -> True nếu điểm nằm trong vùng người dùng đã
        # khoanh để BỎ QUA. Truyền vào thay vì tự đọc, để EventProcessor khỏi
        # phải biết gì về camera.
        ignore_test: Any = None,
        vehicle_type: str = UNKNOWN_VEHICLE_TYPE,
    ) -> tuple[list[dict[str, Any]], list[PlatePrediction]]:
        captured_at = captured_at or utc_now()
        raw_predictions = self.engine.predict(frame_bgr)
        target_frame = full_frame_bgr if full_frame_bgr is not None else frame_bgr
        
        # Offset prediction boxes if ROI was used
        predictions: list[PlatePrediction] = []
        if roi_x_offset > 0 or roi_y_offset > 0:
            for p in raw_predictions:
                x1, y1, x2, y2 = p.box
                mapped_box = (x1 + roi_x_offset, y1 + roi_y_offset, x2 + roi_x_offset, y2 + roi_y_offset)
                predictions.append(
                    PlatePrediction(
                        plate=p.plate,
                        display_plate=p.display_plate,
                        ocr_confidence=p.ocr_confidence,
                        detection_confidence=p.detection_confidence,
                        box=mapped_box,
                        region=p.region,
                    )
                )
        else:
            predictions = raw_predictions

        frame_h, frame_w = target_frame.shape[:2]

        # Vứt biển đọc được từ VÙNG BỎ QUA. Bộ dò biển bắt cả chữ in chìm trên
        # video (tên camera, đồng hồ ngày giờ); chúng đứng yên nên khung nào
        # cũng đọc ra và sinh ra sự kiện rác lặp đi lặp lại ở đúng một chỗ.
        # Lọc ở ĐÂY vì hộp vừa được quy về toạ độ khung đầy đủ ngay phía trên,
        # tức cùng hệ toạ độ với vùng bỏ qua người dùng vẽ.
        if ignore_test is not None and predictions:
            predictions = [
                p
                for p in predictions
                if not ignore_test(
                    (p.box[0] + p.box[2]) / 2.0,
                    (p.box[1] + p.box[3]) / 2.0,
                    frame_w,
                    frame_h,
                )
            ]

        frame_diagonal = (frame_w ** 2 + frame_h ** 2) ** 0.5

        with self._lock:
            if camera_id not in self._active_tracks:
                self._active_tracks[camera_id] = []
            tracks = self._active_tracks[camera_id]

            # --- Phase 1: Match incoming predictions to existing tracks ---
            matched_track_ids: set[str] = set()
            for prediction in predictions:
                # Basic quality filter
                if prediction.ocr_confidence < self.settings.ai_min_ocr_confidence:
                    continue
                if (
                    prediction.detection_confidence
                    and prediction.detection_confidence < self.settings.ai_min_detection_confidence
                ):
                    continue

                # Skip if recently committed (cooldown)
                if not allow_duplicates and self._is_recently_committed(
                    prediction.plate, camera_id
                ):
                    continue

                best_match = self._find_best_match(
                    prediction,
                    tracks,
                    frame_diagonal,
                    excluded_track_ids=matched_track_ids,
                )
                if best_match is not None:
                    best_match.update(
                        prediction,
                        target_frame,
                        captured_at,
                        vehicle_type,
                    )
                    matched_track_ids.add(best_match.track_id)
                else:
                    # New vehicle entering the frame
                    new_track = ActiveTrack(
                        prediction,
                        target_frame,
                        camera_name,
                        camera_location,
                        camera_id,
                        captured_at,
                        allow_duplicates,
                        vehicle_type,
                    )
                    tracks.append(new_track)
                    matched_track_ids.add(new_track.track_id)

            # --- Phase 2: Commit old tracks that have timed out ---
            committed_events: list[dict[str, Any]] = []
            remaining_tracks: list[ActiveTrack] = []
            for track in tracks:
                if track.age() > self.settings.ai_track_timeout_seconds:
                    # Commit only if the track has enough quality (at least 1 hit)
                    event = self._commit_track(track)
                    if event is not None:
                        committed_events.append(event)
                else:
                    remaining_tracks.append(track)
            self._active_tracks[camera_id] = remaining_tracks

            # Purge old committed entries
            now = time.monotonic()
            cooldown = self.settings.ai_event_cooldown_seconds
            self._recently_committed = {
                k: v for k, v in self._recently_committed.items()
                if now - v < cooldown
            }

        return committed_events, predictions

    def analyze_image_and_store(
        self,
        frame_bgr: np.ndarray,
        camera_name: str = "Upload",
        camera_location: str = "Manual",
    ) -> tuple[list[dict[str, Any]], list[PlatePrediction]]:
        """Analyze one image and commit accepted predictions immediately."""
        request_camera_id = f"manual:{uuid.uuid4()}"
        _, predictions = self.analyze_and_store(
            frame_bgr,
            request_camera_id,
            camera_name,
            camera_location,
            allow_duplicates=False,
        )
        events = self.flush_expired(request_camera_id, force=True)
        with self._lock:
            self._active_tracks.pop(request_camera_id, None)
            prefix = f"{request_camera_id}:"
            self._recently_committed = {
                key: committed_at
                for key, committed_at in self._recently_committed.items()
                if not key.startswith(prefix)
            }
        return events, predictions

    def _find_best_match(
        self,
        prediction: PlatePrediction,
        tracks: list[ActiveTrack],
        frame_diagonal: float,
        *,
        excluded_track_ids: set[str],
    ) -> ActiveTrack | None:
        """Find the existing track that best matches a new detection.

        Uses a combination of spatial distance and text similarity.
        """
        import difflib

        pred_center = ActiveTrack._center(prediction.box)
        best_track: ActiveTrack | None = None
        best_combined_score = 0.0

        for track in tracks:
            if track.track_id in excluded_track_ids:
                continue
            # Spatial distance (normalized by frame diagonal)
            dx = pred_center[0] - track.last_center[0]
            dy = pred_center[1] - track.last_center[1]
            distance = (dx ** 2 + dy ** 2) ** 0.5
            normalized_dist = distance / max(frame_diagonal, 1)
            if normalized_dist > self.MATCH_MAX_DISTANCE_RATIO:
                continue

            # Text similarity
            text_sim = difflib.SequenceMatcher(
                None, prediction.plate, track.plate
            ).ratio()
            if text_sim < self.MATCH_MIN_TEXT_SIMILARITY:
                continue

            # Combined matching score (higher is better)
            spatial_score = 1.0 - normalized_dist
            combined = spatial_score * 0.4 + text_sim * 0.6
            if combined > best_combined_score:
                best_combined_score = combined
                best_track = track

        return best_track

    def _is_recently_committed(self, plate: str, camera_id: str) -> bool:
        """Check if a plate was recently committed (cooldown still active)."""
        key = f"{camera_id}:{plate}"
        last_committed = self._recently_committed.get(key)
        if last_committed is None:
            return False
        return (time.monotonic() - last_committed) < self.settings.ai_event_cooldown_seconds

    def _commit_track(self, track: ActiveTrack) -> dict[str, Any] | None:
        """Save the best prediction from a completed track as an event."""
        prediction = track.best_prediction
        if (
            not track.allow_duplicates
            and self._is_recently_committed(
                prediction.plate, track.camera_id
            )
        ):
            LOGGER.info(
                "Suppressing duplicate completed track %s", track.track_id
            )
            return None

        frame_bgr = track.best_frame
        camera_name = track.camera_name
        camera_location = track.camera_location

        LOGGER.info(
            f"Committing track {track.track_id}: plate={prediction.display_plate} "
            f"ocr={prediction.ocr_confidence:.2f} det={prediction.detection_confidence:.2f} "
            f"hits={track.hit_count}"
        )

        # Mark as recently committed
        key = f"{track.camera_id}:{prediction.plate}"
        self._recently_committed[key] = time.monotonic()

        event = self._store(
            frame_bgr,
            prediction,
            camera_name,
            camera_location,
            captured_at=track.captured_at,
            vehicle_type=track.vehicle_type,
        )
        event.update(
            quality_score=round(track.best_score * 100.0, 1),
            plate_area_px=track.best_plate_area,
            sharpness=round(track.best_sharpness, 1),
            track_hits=track.hit_count,
            track_started_at=track.first_captured_at,
            track_ended_at=track.last_captured_at,
            track_duration_ms=max(
                0, round((track.last_seen - track.first_seen) * 1000)
            ),
            thumbnail=track.best_thumbnail,
            kind="completed_track",
        )
        return event

    def flush_expired(
        self, camera_id: str, *, force: bool = False
    ) -> list[dict[str, Any]]:
        """Commit completed tracks even when no new inference item arrives."""
        with self._lock:
            tracks = self._active_tracks.get(camera_id, [])
            completed = [
                track for track in tracks
                if force or track.age() > self.settings.ai_track_timeout_seconds
            ]
            self._active_tracks[camera_id] = [
                track for track in tracks if track not in completed
            ]
            return [
                event for track in completed
                if (event := self._commit_track(track)) is not None
            ]

    def active_track_snapshots(
        self, camera_id: str
    ) -> list[dict[str, Any]]:
        """Return the best observation currently retained for each track."""
        with self._lock:
            return [
                track.snapshot()
                for track in self._active_tracks.get(camera_id, [])
            ]

    def _store(
        self,
        frame_bgr: np.ndarray,
        prediction: PlatePrediction,
        camera_name: str,
        camera_location: str,
        *,
        captured_at: str,
        vehicle_type: str = UNKNOWN_VEHICLE_TYPE,
    ) -> dict[str, Any]:
        height, width = frame_bgr.shape[:2]
        x1, y1, x2, y2 = prediction.box
        x1 = max(0, min(x1, width - 1))
        y1 = max(0, min(y1, height - 1))
        x2 = max(x1 + 1, min(x2, width))
        y2 = max(y1 + 1, min(y2, height))

        plate_ratio = (x2 - x1) / max(1, y2 - y1)
        is_tall_plate = plate_ratio < 1.65
        # Plate crop (tight)
        padding_x = max(8, int((x2 - x1) * 0.12))
        padding_y = max(8, int((y2 - y1) * 0.18))
        crop_x1 = max(0, x1 - padding_x)
        crop_y1 = max(0, y1 - padding_y)
        crop_x2 = min(width, x2 + padding_x)
        crop_y2 = min(height, y2 + padding_y)
        plate_crop = frame_bgr[crop_y1:crop_y2, crop_x1:crop_x2]

        # Smart vehicle crop (16:9 aspect ratio centered around plate and vehicle body)
        pw = x2 - x1
        ph = y2 - y1
        cx = (x1 + x2) // 2
        cy = (y1 + y2) // 2

        crop_w = max(int(pw * 7.5), 720)
        crop_h = int(crop_w * 9 / 16)

        if is_tall_plate:
            cy_offset = int(crop_h * 0.35)
        else:
            cy_offset = int(crop_h * 0.22)

        crop_cy = cy - cy_offset

        veh_x1 = max(0, cx - crop_w // 2)
        veh_x2 = min(width, veh_x1 + crop_w)
        if veh_x2 - veh_x1 < crop_w and veh_x1 == 0:
            veh_x2 = min(width, crop_w)
        elif veh_x2 - veh_x1 < crop_w and veh_x2 == width:
            veh_x1 = max(0, width - crop_w)

        veh_y1 = max(0, crop_cy - crop_h // 2)
        veh_y2 = min(height, veh_y1 + crop_h)
        if veh_y2 - veh_y1 < crop_h and veh_y1 == 0:
            veh_y2 = min(height, crop_h)
        elif veh_y2 - veh_y1 < crop_h and veh_y2 == height:
            veh_y1 = max(0, height - crop_h)

        vehicle_crop = frame_bgr[veh_y1:veh_y2, veh_x1:veh_x2]

        annotated = vehicle_crop.copy()
        # Draw bounding box around the plate in the vehicle crop
        box_x1 = x1 - veh_x1
        box_y1 = y1 - veh_y1
        box_x2 = x2 - veh_x1
        box_y2 = y2 - veh_y1
        
        cv2.rectangle(annotated, (box_x1, box_y1), (box_x2, box_y2), (37, 211, 102), 4)
        label = f"{prediction.display_plate}  {prediction.ocr_confidence:.0%}"
        font_scale = max(0.6, min(1.2, (veh_x2 - veh_x1) / 600))
        cv2.putText(
            annotated,
            label,
            (box_x1, max(30, box_y1 - 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (255, 255, 255),
            5,
            cv2.LINE_AA,
        )
        cv2.putText(
            annotated,
            label,
            (box_x1, max(30, box_y1 - 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (18, 100, 55),
            2,
            cv2.LINE_AA,
        )

        event_key = uuid.uuid4().hex
        scene_name = f"{event_key}_scene.jpg"
        plate_name = f"{event_key}_plate.jpg"
        scene_path = self.settings.event_dir / scene_name
        plate_path = self.settings.event_dir / plate_name
        self._write_jpeg(scene_path, annotated, quality=88)
        self._write_jpeg(plate_path, plate_crop, quality=94)

        record = EventRecord(
            plate=prediction.plate,
            display_plate=prediction.display_plate,
            ocr_confidence=prediction.ocr_confidence,
            detection_confidence=prediction.detection_confidence,
            captured_at=captured_at,
            camera=camera_name,
            location=camera_location,
            vehicle_type=vehicle_type,
            image_path=f"/media/{scene_name}",
            plate_image_path=f"/media/{plate_name}",
        )
        event_id = self.database.insert(record)
        return {"id": event_id, **asdict(record)}

    @staticmethod
    def _write_jpeg(path: Path, image: np.ndarray, *, quality: int) -> None:
        if image.size == 0:
            raise ValueError("Cannot save an empty image crop")
        ok, encoded = cv2.imencode(
            ".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality]
        )
        if not ok:
            raise OSError(f"Failed to encode image: {path.name}")
        path.write_bytes(encoded.tobytes())


class FPSCounter:
    def __init__(self, window_size=1.0):
        self.window_size = window_size
        self.timestamps = collections.deque()
        
    def tick(self):
        now = time.monotonic()
        self.timestamps.append(now)
        while self.timestamps and self.timestamps[0] < now - self.window_size:
            self.timestamps.popleft()
            
    def get_fps(self):
        now = time.monotonic()
        while self.timestamps and self.timestamps[0] < now - self.window_size:
            self.timestamps.popleft()
        return len(self.timestamps) / self.window_size


class FFmpegMjpegCapture:
    """Bounded FFmpeg MJPEG pipe that returns OpenCV BGR frames."""

    _JPEG_START = b"\xff\xd8"
    _JPEG_END = b"\xff\xd9"
    _READ_SIZE = 64 * 1024
    _MAX_BUFFER_BYTES = 16 * 1024 * 1024
    is_rate_limited = True

    def __init__(
        self,
        stream_url: str,
        fps: float,
        *,
        hwaccel: bool = False,
        codec: str | None = None,
        target_width: int = 0,
    ) -> None:
        if fps <= 0:
            raise ValueError("fps must be positive")

        # NVDEC: giải mã trên GPU. Đo được ~35% một lõi CPU (giải mã bằng CPU)
        # xuống còn ~11% mỗi camera -> đủ chỗ cho vài chục camera trên 8 lõi.
        accel: list[str] = []
        video_filters = [f"fps={fps:g}"]
        if hwaccel:
            accel = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
            if codec:
                accel += ["-c:v", codec]
            scale = (
                f"scale_cuda={target_width}:-2" if target_width > 0 else None
            )
            # Lọc và co giãn ngay trên GPU rồi mới tải về, tránh chuyển cả
            # 25 khung/giây qua bộ nhớ hệ thống khi chỉ cần vài khung.
            video_filters = [f"fps={fps:g}"]
            if scale:
                video_filters.append(scale)
            video_filters += ["hwdownload", "format=nv12"]
        elif target_width > 0:
            video_filters.append(f"scale={target_width}:-2")

        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            *accel,
            "-rtsp_transport",
            "tcp",
            # PHẢI là -stimeout (socket timeout, micro giây) cho RTSP CLIENT.
            # ffmpeg mới diễn giải -timeout ở demuxer RTSP thành "listen_timeout"
            # => bật chế độ SERVER/lắng nghe => "Unable to open RTSP for listening"
            # => không đọc được luồng, worker lặp reconnect và AI không chạy.
            "-stimeout",
            "5000000",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-analyzeduration",
            "1000000",
            "-probesize",
            "1000000",
            "-threads",
            "1",
            "-i",
            stream_url,
            "-an",
            "-vf",
            ",".join(video_filters),
            "-q:v",
            "5",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ]
        self._process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self._buffer = bytearray()
        self._release_lock = threading.Lock()
        self._released = False
        # Khung đã đọc để kiểm tra NVDEC, trả lại cho lần read() kế tiếp.
        self._pushed_back: np.ndarray | None = None

    def push_back(self, frame: np.ndarray) -> None:
        self._pushed_back = frame

    @staticmethod
    def probe_size(stream_url: str) -> tuple[int, int] | None:
        """Lấy kích thước khung để đọc được luồng ảnh thô."""
        try:
            result = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-rtsp_transport", "tcp",
                    "-select_streams", "v:0",
                    "-show_entries", "stream=width,height",
                    "-of", "csv=p=0:s=x",
                    stream_url,
                ],
                capture_output=True,
                text=True,
                timeout=12,
            )
            width, height = (result.stdout or "").strip().split("x")[:2]
            return int(width), int(height)
        except Exception:
            return None

    def isOpened(self) -> bool:
        return (
            not self._released
            and self._process.poll() is None
            and self._process.stdout is not None
        )

    def read(self) -> tuple[bool, np.ndarray | None]:
        if self._pushed_back is not None:
            frame = self._pushed_back
            self._pushed_back = None
            return True, frame
        stdout = self._process.stdout
        if self._released or stdout is None:
            return False, None

        while not self._released:
            start = self._buffer.find(self._JPEG_START)
            if start >= 0:
                end = self._buffer.find(self._JPEG_END, start + 2)
                if end >= 0:
                    jpeg = bytes(self._buffer[start : end + 2])
                    del self._buffer[: end + 2]
                    frame = cv2.imdecode(
                        np.frombuffer(jpeg, dtype=np.uint8),
                        cv2.IMREAD_COLOR,
                    )
                    if frame is not None:
                        return True, frame
                    continue

            try:
                chunk = stdout.read(self._READ_SIZE)
            except (OSError, ValueError):
                return False, None
            if not chunk:
                return False, None
            self._buffer.extend(chunk)
            if len(self._buffer) > self._MAX_BUFFER_BYTES:
                latest_start = self._buffer.rfind(self._JPEG_START)
                if latest_start > 0:
                    del self._buffer[:latest_start]
                else:
                    self._buffer.clear()

        return False, None

    def set(self, _prop: int, _value: float) -> bool:
        return False

    def release(self) -> None:
        with self._release_lock:
            if self._released:
                return
            self._released = True
            process = self._process

        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
        finally:
            if process.stdout is not None:
                process.stdout.close()
            self._buffer.clear()


class FFmpegRawCapture:
    """Đọc khung BGR thô thẳng từ ffmpeg, không qua JPEG.

    Đường cũ mã hoá MJPEG trong ffmpeg rồi `cv2.imdecode` lại trong Python —
    vòng thừa tốn CPU ở CẢ hai đầu, mà đầu Python thì bị GIL bó. Đọc thẳng
    khung thô bỏ được cả hai.
    """

    is_rate_limited = True

    def __init__(
        self,
        stream_url: str,
        fps: float,
        width: int,
        height: int,
        *,
        hwaccel: bool = False,
        codec: str | None = None,
    ) -> None:
        if fps <= 0:
            raise ValueError("fps must be positive")
        if width <= 0 or height <= 0:
            raise ValueError("width and height must be positive")

        self.width = int(width)
        self.height = int(height)
        self._frame_bytes = self.width * self.height * 3

        accel: list[str] = []
        filters = [f"fps={fps:g}"]
        if hwaccel:
            accel = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
            if codec:
                accel += ["-c:v", codec]
            filters.append(f"scale_cuda={self.width}:{self.height}")
            filters += ["hwdownload", "format=nv12"]
        else:
            filters.append(f"scale={self.width}:{self.height}")

        command = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            *accel,
            "-rtsp_transport", "tcp",
            "-stimeout", "5000000",
            "-fflags", "nobuffer",
            "-flags", "low_delay",
            "-analyzeduration", "1000000",
            "-probesize", "1000000",
            "-threads", "1",
            "-i", stream_url,
            "-an",
            "-vf", ",".join(filters),
            "-f", "rawvideo",
            "-pix_fmt", "bgr24",
            "pipe:1",
        ]
        self._process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self._release_lock = threading.Lock()
        self._released = False
        self._pushed_back: np.ndarray | None = None

    def push_back(self, frame: np.ndarray) -> None:
        self._pushed_back = frame

    def isOpened(self) -> bool:
        return (
            not self._released
            and self._process.poll() is None
            and self._process.stdout is not None
        )

    def read(self) -> tuple[bool, np.ndarray | None]:
        if self._pushed_back is not None:
            frame = self._pushed_back
            self._pushed_back = None
            return True, frame
        stdout = self._process.stdout
        if self._released or stdout is None:
            return False, None

        # Đọc THẲNG vào mảng numpy. Cách cũ (read -> gom mảnh -> join ->
        # copy) tốn 32% CPU của cả tiến trình vì mỗi khung 2.7MB phải chép
        # thêm hai lần. np.empty không xoá nền, readinto ghi đè toàn bộ, nên
        # không còn lần chép thừa nào; mảng cũng tự sở hữu bộ nhớ và ghi được.
        frame = np.empty((self.height, self.width, 3), dtype=np.uint8)
        view = memoryview(frame.reshape(-1).data)
        filled = 0
        while filled < self._frame_bytes and not self._released:
            try:
                read = stdout.readinto(view[filled:])
            except (OSError, ValueError):
                return False, None
            if not read:
                return False, None
            filled += read
        if filled < self._frame_bytes:
            return False, None
        return True, frame

    def set(self, _prop: int, _value: float) -> bool:
        return False

    def release(self) -> None:
        with self._release_lock:
            if self._released:
                return
            self._released = True
            process = self._process
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
        finally:
            if process.stdout is not None:
                process.stdout.close()


class RecognitionWorker:
    def __init__(
        self,
        settings: Settings,
        processor: EventProcessor,
        camera: CameraRecord,
        vehicle_detector: VehicleDetector | None = None,
    ) -> None:
        self.settings = settings
        self.processor = processor
        self.camera = camera
        self.vehicle_detector = vehicle_detector
        self._vehicle_tracker = VehicleTracker(
            max_missed_frames=getattr(
                settings,
                "vehicle_track_max_missed_frames",
                3,
            ),
            init_confidence=getattr(
                settings, "vehicle_track_init_confidence", 0.35
            ),
            min_hits=getattr(settings, "vehicle_track_min_hits", 2),
            max_display_missed=getattr(
                settings, "vehicle_track_max_display_missed", 1
            ),
            duplicate_iou=getattr(
                settings, "vehicle_track_duplicate_iou", 0.65
            ),
            min_display_score=getattr(
                settings, "vehicle_track_min_display_score", 0.30
            ),
            immediate_display_confidence=getattr(
                settings, "vehicle_track_immediate_confidence", 0.65
            ),
        )
        self._last_vehicle_error: str | None = None
        self._hwaccel_logged = False
        # Nhớ kết quả dò codec/kích thước để lần kết nối lại không dò lại.
        self._stream_probe: tuple[str | None, tuple[int, int] | None] | None = None
        # Xe đã rời khung hình mà không đọc được biển số.
        self._vehicle_lock = threading.RLock()
        self._vehicle_previews: dict[int, dict[str, Any]] = {}
        # track_id -> (số lần đã đọc biển, diện tích hộp xe lần đọc gần nhất)
        self._ocr_attempts: dict[int, tuple[int, float]] = {}
        # Vùng nhận diện theo tỉ lệ 0-1. None = dùng mặc định nửa dưới khung.
        self._roi_points = self._parse_roi_points(
            getattr(camera, "roi_polygon", None)
        )
        # Vùng BỎ QUA: chữ in chìm trên video (tên camera, đồng hồ ngày giờ).
        # Bộ dò biển bắt cả những dòng đó và sinh biển rác — đo được nó đọc ra
        # "TIUYCIIG02" (THUY CHIEN 02) và "20802170" (dấu vết ngày giờ).
        self._ignore_polygons = self._parse_ignore_polygons(
            getattr(camera, "ignore_polygons", None)
        )
        self._pending_unrecognized: list[dict[str, Any]] = []
        self._unrecognized = collections.deque(maxlen=24)
        self._stop_event = threading.Event()
        # AI tắt toàn cục thì tắt hết; ngược lại theo cờ riêng của camera.
        self._enabled = settings.ai_enabled and bool(
            getattr(camera, "enabled", 1)
        )
        self._producer_thread: threading.Thread | None = None
        self._consumer_thread: threading.Thread | None = None
        self._capture_lock = threading.Lock()
        self._active_capture: Any | None = None
        self._file_completed = False
        
        # Disk-backed queue setup
        self._queue_dir = Path(settings.data_dir) / "queue" / self.camera.id
        self._queue_dir.mkdir(parents=True, exist_ok=True)
        self._completion_marker = self._queue_dir / ".file-completed"
        if (
            self.camera.rtsp_url.startswith("file://")
            and not getattr(settings, "ai_file_loop", False)
        ):
            self._file_completed = self._completion_marker.exists()
        self._queue = queue.Queue(maxsize=settings.ai_queue_max_items)
        self._recent_items = collections.deque(maxlen=10)
        if settings.ai_resume_queue:
            self._resume_persisted_queue()
        
        # Cửa sổ 30 giây, KHÔNG phải 2 giây như nhịp khung hình. Bộ đếm chỉ
        # phân giải được tới 1/cửa_sổ, mà khâu đọc biển chạy rất thưa: với cửa
        # sổ 2 giây thì giá trị nhỏ nhất khác 0 đã là 0,5 và mọi thứ dưới mức
        # đó hiện thành 0,0. Camera vắng xe trông y hệt camera hỏng.
        # 30 giây cho phân giải 2 xe/phút, đủ mịn để đọc thành "xe/phút".
        self.ai_fps_counter = FPSCounter(30.0)
        self.stream_fps_counter = FPSCounter(2.0)
        self.drops_counter = FPSCounter(2.0)
        # Khung bị bỏ vì hàng đợi GPU quá dài (chỉ báo quá tải).
        self.vehicle_skips_counter = FPSCounter(5.0)
        self._processing_item = None
        self._status_lock = threading.RLock()
        self._status: dict[str, Any] = {
            "running": False,
            "enabled": self._enabled,
            "stream_connected": False,
            "frames_processed": 0,
            "events_created": 0,
            "ai_latency_ms": 0.0,
            "last_frame_at": None,
            "last_event_at": None,
            "last_error": None,
            "queue_size": 0,
            "file_completed": self._file_completed,
            "full_scans": 0,
            "motion_scans": 0,
            "tracked_vehicles": 0,
            "vehicle_inference_ms": 0.0,
            "vehicle_inference_wait_ms": 0.0,
            "vehicle_last_error": None,
        }

    def start(self) -> None:
        if self._producer_thread and self._producer_thread.is_alive():
            return
        self._stop_event.clear()
        self._producer_thread = threading.Thread(
            target=self._run_producer, name="camai-producer", daemon=True
        )
        self._consumer_thread = threading.Thread(
            target=self._run_consumer, name="camai-consumer", daemon=True
        )
        self._producer_thread.start()
        self._consumer_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._capture_lock:
            capture = self._active_capture
        if capture is not None:
            capture.release()
        if self._producer_thread:
            self._producer_thread.join(timeout=8)
        if self._consumer_thread:
            self._consumer_thread.join(timeout=8)

        self._vehicle_tracker.reset()
        with self._vehicle_lock:
            self._vehicle_previews.clear()
            self._pending_unrecognized.clear()
        LATEST_TRACKING_DATA.pop(self.camera.id, None)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._update_status(enabled=enabled)

    def status(self) -> dict[str, Any]:
        with self._status_lock:
            status = dict(self._status)
            status["queue_size"] = self._queue.qsize()
        status["fps"] = {
            "ai": round(self.ai_fps_counter.get_fps(), 3),
            "cam": round(self.stream_fps_counter.get_fps(), 1),
            "drops": round(self.drops_counter.get_fps(), 1),
            "vehicle_skips": round(self.vehicle_skips_counter.get_fps(), 1),
        }
        status["vehicle_queue_depth"] = (
            self.vehicle_detector.pending_requests()
            if self.vehicle_detector
            and hasattr(self.vehicle_detector, "pending_requests")
            else 0
        )
        status["vehicle_batch_size"] = getattr(
            self.vehicle_detector, "_last_batch_size", 0
        )
        status["model_ready"] = self.processor.engine.ready
        status["model_error"] = self.processor.engine.last_error
        status["vehicle_detection_enabled"] = self.vehicle_detector is not None
        status["vehicle_model_ready"] = bool(
            self.vehicle_detector and self.vehicle_detector.ready
        )
        status["vehicle_model_error"] = (
            self.vehicle_detector.last_error if self.vehicle_detector else None
        )
        status["vehicle_provider"] = (
            self.vehicle_detector.provider if self.vehicle_detector else "disabled"
        )
        return status

    def _detect_and_track_vehicles(
        self,
        frame_bgr: np.ndarray,
        *,
        frame_captured_at: float | None = None,
    ) -> list[dict[str, Any]]:
        """Nhận diện + bám xe, TRẢ VỀ danh sách xe để cắt ảnh cho khâu đọc biển."""
        if self.vehicle_detector is None:
            return []

        captured_at = frame_captured_at or time.time()
        frame_height, frame_width = frame_bgr.shape[:2]

        # GPU đang quá tải thì bỏ khung này luôn. Nếu vẫn xếp hàng, khi tới
        # lượt thì khung đã cũ vài giây -> hộp vẽ ra không khớp video.
        budget = getattr(self.settings, "vehicle_max_queue_wait_ms", 900.0)
        estimator = getattr(self.vehicle_detector, "estimated_wait_ms", None)
        if budget > 0 and callable(estimator) and estimator() > budget:
            self.vehicle_skips_counter.tick()
            return []

        try:
            detections = self.vehicle_detector.predict(frame_bgr)
            objects = self._vehicle_tracker.update(
                detections,
                frame_width,
                frame_height,
                captured_at=captured_at,
            )
            detector_stats = self.vehicle_detector.last_call_stats()
            self._last_vehicle_error = None
            self._update_status(
                tracked_vehicles=len(objects),
                vehicle_inference_ms=detector_stats["inference_ms"],
                vehicle_inference_wait_ms=detector_stats["wait_ms"],
                vehicle_last_error=None,
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if error != self._last_vehicle_error:
                LOGGER.exception(
                    "Vehicle detection failed for camera %s",
                    self.camera.id,
                )
                self._last_vehicle_error = error
            objects = self._vehicle_tracker.update(
                [],
                frame_width,
                frame_height,
                captured_at=captured_at,
            )
            self._update_status(
                tracked_vehicles=len(objects),
                vehicle_last_error=error,
            )
        self._collect_unrecognized_vehicles(frame_bgr, objects, captured_at)
        processed_at = time.time()
        LATEST_TRACKING_DATA[self.camera.id] = {
            "ts": processed_at,
            "captured_at": captured_at,
            "processed_at": processed_at,
            "width": frame_width,
            "height": frame_height,
            "fps": {
                "ai": round(self.ai_fps_counter.get_fps(), 3),
                "cam": round(self.stream_fps_counter.get_fps(), 1),
                "drops": round(self.drops_counter.get_fps(), 1),
            },
            "video_lead_seconds": float(
                getattr(
                    self.settings, "vehicle_tracking_video_lead_seconds", 0.45
                )
            ),
            # Chỉ giao diện mới lọc theo cờ hiển thị. Giá trị TRẢ VỀ giữ
            # nguyên mọi track, vì nó là đầu vào của _vehicle_crop_boxes.
            "objects": [o for o in objects if o.get("hien_thi", True)],
        }
        return objects

    # 60% DƯỚI khung hình. Phối cảnh làm đường xa thu nhỏ, nên mỗi khung có một
    # đường ranh giới nằm ngang: dưới nó biển đủ to để đọc, trên nó thì vĩnh
    # viễn không. Đo 3.100 lượt bám xe trên dàn camera thật, gom theo dải dọc
    # (bề ngang xe -> biển ước tính khoảng 1/4):
    #   0-40% từ trên: xe 37-132px  -> biển  9-33px  (dưới ngưỡng đọc ~37px)
    #   40-50%       : xe 199px     -> biển ~50px    (ĐỌC ĐƯỢC, 1.065 lượt bám)
    #   50-90%       : xe 191-320px -> biển 48-80px  (chỉ 11 lượt — xe hiếm khi
    #                                                 xuống tới đây)
    # Từng cắt ở 0,5 nhưng như thế là hơi cao tay: dải 40-50% chứa PHẦN LỚN xe
    # đọc được, cắt ngay giữa nó thì mất một phần. Hạ xuống 0,4 ôm trọn dải đó
    # mà vẫn loại hết phần trên vô dụng.
    #
    # Đây chỉ là mức an toàn cho camera chưa ai khảo sát. Vẽ vùng riêng cho
    # từng camera vẫn tốt hơn hẳn vì mỗi góc đặt cho một đường ranh giới khác.
    DEFAULT_ROI_POINTS = ((0.0, 0.4), (1.0, 0.4), (1.0, 1.0), (0.0, 1.0))

    @staticmethod
    def _parse_roi_points(raw: Any) -> tuple[tuple[float, float], ...] | None:
        if not raw:
            return None
        try:
            points = json.loads(raw) if isinstance(raw, str) else raw
            parsed = tuple(
                (float(p[0]), float(p[1])) for p in points if len(p) == 2
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            LOGGER.warning("Vùng nhận diện của camera không đọc được; dùng mặc định")
            return None
        return parsed if len(parsed) >= 3 else None

    @staticmethod
    def _parse_ignore_polygons(raw: Any) -> tuple[tuple[tuple[float, float], ...], ...]:
        """Danh sách vùng bỏ qua. Hỏng thì coi như KHÔNG có vùng nào.

        Cố ý ngả về "không bỏ qua gì" chứ không phải "bỏ qua tất cả": dữ liệu
        hỏng mà lại chặn nhận diện toàn khung thì camera im lặng trong khi mọi
        chỉ số vẫn xanh, đúng kiểu lỗi khó tìm nhất.
        """
        if not raw:
            return ()
        try:
            groups = json.loads(raw) if isinstance(raw, str) else raw
            parsed = tuple(
                tuple((float(p[0]), float(p[1])) for p in polygon if len(p) == 2)
                for polygon in groups
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            LOGGER.warning("Vùng bỏ qua của camera không đọc được; coi như trống")
            return ()
        return tuple(polygon for polygon in parsed if len(polygon) >= 3)

    def ignore_polygons(self) -> tuple[tuple[tuple[float, float], ...], ...]:
        return self._ignore_polygons

    def _in_ignore_zone(self, x: float, y: float, width: int, height: int) -> bool:
        """Điểm có nằm trong vùng bỏ qua nào không (ray casting như _point_in_roi)."""
        if not self._ignore_polygons:
            return False
        nx = x / max(1, width)
        ny = y / max(1, height)
        for polygon in self._ignore_polygons:
            trong = False
            n = len(polygon)
            for i in range(n):
                x1, y1 = polygon[i]
                x2, y2 = polygon[(i + 1) % n]
                if (y1 > ny) != (y2 > ny) and nx < (x2 - x1) * (ny - y1) / (
                    y2 - y1 + 1e-12
                ) + x1:
                    trong = not trong
            if trong:
                return True
        return False

    def roi_points(self) -> tuple[tuple[float, float], ...]:
        return self._roi_points or self.DEFAULT_ROI_POINTS

    def _roi_bbox(self, width: int, height: int) -> tuple[int, int, int, int]:
        """Hộp bao của vùng nhận diện, theo pixel của khung hình đầy đủ."""
        points = self.roi_points()
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        x1 = max(0, min(width - 1, int(min(xs) * width)))
        y1 = max(0, min(height - 1, int(min(ys) * height)))
        x2 = max(x1 + 1, min(width, int(round(max(xs) * width))))
        y2 = max(y1 + 1, min(height, int(round(max(ys) * height))))
        return x1, y1, x2, y2

    def _point_in_roi(self, x: float, y: float, width: int, height: int) -> bool:
        """Kiểm tra một điểm có nằm trong vùng không (thuật toán ray casting).

        Dùng hộp bao là chưa đủ khi vùng vẽ theo hình thang ôm lấy làn đường:
        hộp bao của nó vẫn trùm cả vỉa hè hai bên.
        """
        points = self.roi_points()
        nx = x / max(1, width)
        ny = y / max(1, height)
        inside = False
        count = len(points)
        for i in range(count):
            x1, y1 = points[i]
            x2, y2 = points[(i + 1) % count]
            if (y1 > ny) != (y2 > ny):
                cross = x1 + (ny - y1) / (y2 - y1) * (x2 - x1)
                if nx < cross:
                    inside = not inside
        return inside

    def _vehicle_crop_candidates(
        self,
        objects: list[dict[str, Any]],
        frame_width: int,
        frame_height: int,
    ) -> list[tuple[tuple[int, int, int, int], str]]:
        """Khung cắt quanh từng xe, toạ độ theo khung hình đầy đủ.

        Vì sao cắt theo xe thay vì đưa cả khung vào: bộ dò biển là mô hình
        384x384, mọi ảnh đưa vào đều bị ép về cỡ đó, nên thứ quyết định là TỈ LỆ
        biển so với ảnh đưa vào chứ không phải biển to bao nhiêu pixel. Đưa
        nguyên khung 1920x756 thì biển 170px co còn 34px — chính là ném đi phần
        độ phân giải vừa nâng lên. Cắt quanh xe (~250px) thì biển giữ nguyên cỡ,
        thậm chí được phóng to.

        Bỏ qua xe đã đọc được biển: đọc lại mỗi khung chỉ tốn GPU vô ích.

        Và HẠN CHẾ SỐ LẦN ĐỌC MỖI XE. Nếu cứ thấy xe là đọc, một chiếc nằm trong
        khung 5 giây sinh 10-20 lượt OCR. Đo được 19 xe tạo ~38 lượt/giây trong
        khi 2 tiến trình OCR chỉ kham ~11 lượt/giây: hàng đợi chạm trần 128 và
        bắt đầu rơi 8,5 khung/giây. Sau vài lần đầu, chỉ đọc lại khi xe TO THÊM
        rõ rệt — tức đang tiến lại gần và ảnh biển sẽ nét hơn hẳn.
        """
        if not objects:
            return []

        with self._vehicle_lock:
            live_ids = {track.track_id for track in self._vehicle_tracker.live_tracks()}
            da_doc = {
                track.track_id
                for track in self._vehicle_tracker.live_tracks()
                if track.plate_seen
            }
            # Xe đã rời khung thì bỏ luôn bộ đếm, tránh phình theo thời gian.
            for stale in [key for key in self._ocr_attempts if key not in live_ids]:
                del self._ocr_attempts[stale]

        max_attempts = getattr(self.settings, "ocr_max_attempts_per_track", 8)
        min_attempts = getattr(self.settings, "ocr_min_attempts_per_track", 3)
        growth = getattr(self.settings, "ocr_retry_area_growth", 1.2)
        min_width = getattr(self.settings, "ocr_min_vehicle_width_px", 0)

        candidates: list[tuple[tuple[int, int, int, int], str]] = []
        for obj in objects:
            # Khung dự đoán là vị trí NỘI SUY lúc mất dấu, ảnh ở đó không đáng tin.
            if obj.get("predicted"):
                continue
            try:
                track_key = int(str(obj["track_id"])[1:])
            except (ValueError, KeyError, IndexError):
                track_key = None
            if track_key in da_doc:
                continue

            # Xe đạp KHÔNG có biển số. Bộ dò xe vẫn nhận diện chúng (hữu ích
            # cho việc theo dõi giao thông trên tường video) nhưng đưa sang OCR
            # là ném GPU đi cho một thứ không tồn tại, VÀ làm bẩn danh sách "xe
            # không đọc được biển" khiến người dùng tưởng AI đang bỏ sót.
            # Đo 2026-08-09: 11/192 xe trong danh sách trượt là xe đạp (6%).
            if obj.get("category") in NO_PLATE_CATEGORIES:
                continue

            x1, y1, x2, y2 = (int(v) for v in obj["box"])
            # Chỉ đọc biển xe NẰM TRONG vùng nhận diện. Đây là chỗ giảm tải
            # thật: OCR là nút thắt, mỗi xe bị loại là một loạt lượt OCR bỏ đi.
            # Lấy điểm ĐÁY hộp xe (nơi bánh chạm đường) làm mốc, không lấy tâm:
            # xe tải cao có tâm nằm trên vạch vùng trong khi nó vẫn ở trong làn.
            if not self._point_in_roi((x1 + x2) / 2.0, y2, frame_width, frame_height):
                continue

            width = max(1, x2 - x1)
            height = max(1, y2 - y1)

            # Xe quá nhỏ thì biển không thể đọc nổi — đọc chỉ tốn GPU. Xem
            # ocr_min_vehicle_width_px trong config.py để biết ngưỡng lấy từ đâu.
            if width < min_width:
                continue

            if track_key is not None:
                attempts, last_area = self._ocr_attempts.get(track_key, (0, 0.0))
                area = float(width * height)
                if attempts >= max_attempts:
                    continue
                if attempts >= min_attempts and area < last_area * growth:
                    continue
                self._ocr_attempts[track_key] = (attempts + 1, area)
            # Nới vừa phải: biển có thể nhô ra ngoài khung xe, và bộ dò cần
            # chút bối cảnh. Nới nhiều quá là quay lại đúng bệnh cũ.
            pad_x = max(16, round(width * 0.15))
            pad_y = max(16, round(height * 0.15))
            candidates.append(
                ((
                    max(0, x1 - pad_x),
                    max(0, y1 - pad_y),
                    min(frame_width, x2 + pad_x),
                    min(frame_height, y2 + pad_y),
                ), str(obj.get("category") or UNKNOWN_VEHICLE_TYPE))
            )
        return candidates

    def _vehicle_crop_boxes(
        self,
        objects: list[dict[str, Any]],
        frame_width: int,
        frame_height: int,
    ) -> list[tuple[int, int, int, int]]:
        """Compatibility view of vehicle crops without classification."""
        return [
            box
            for box, _vehicle_type in self._vehicle_crop_candidates(
                objects, frame_width, frame_height
            )
        ]

    @staticmethod
    def _encode_vehicle_preview(
        frame_bgr: np.ndarray,
        box: list[int],
    ) -> tuple[str, float]:
        """Cắt ảnh xe theo khung 16:9 quanh xe, trả về (base64, độ nét)."""
        frame_h, frame_w = frame_bgr.shape[:2]
        x1, y1, x2, y2 = box
        box_w = max(1, x2 - x1)
        box_h = max(1, y2 - y1)
        center_x = (x1 + x2) // 2
        center_y = (y1 + y2) // 2

        crop_w = min(frame_w, max(int(box_w * 1.6), 320))
        crop_h = min(frame_h, max(int(crop_w * 9 / 16), int(box_h * 1.4)))
        crop_x1 = max(0, min(center_x - crop_w // 2, frame_w - crop_w))
        crop_y1 = max(0, min(center_y - crop_h // 2, frame_h - crop_h))
        crop = frame_bgr[crop_y1:crop_y1 + crop_h, crop_x1:crop_x1 + crop_w]
        if crop.size == 0:
            return "", 0.0

        vehicle = frame_bgr[max(0, y1):max(y1 + 1, y2), max(0, x1):max(x1 + 1, x2)]
        sharpness = 0.0
        if vehicle.size > 0:
            gray = cv2.cvtColor(vehicle, cv2.COLOR_BGR2GRAY)
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())

        preview = crop
        if crop.shape[1] > 480:
            scale = 480 / crop.shape[1]
            preview = cv2.resize(
                crop,
                (480, max(1, int(crop.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
        ok, encoded = cv2.imencode(
            ".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 78]
        )
        if not ok:
            return "", sharpness
        return base64.b64encode(encoded.tobytes()).decode("ascii"), sharpness

    @staticmethod
    def _encode_preview_image(crop_bgr: np.ndarray) -> tuple[str, float]:
        """Mã hoá một ảnh ĐÃ CẮT SẴN (không tự cắt lại) -> (base64, độ nét).

        Dùng cho ảnh cắt đi qua OCR: nó vốn đã là hộp xe kèm 15% lề, cắt thêm
        lần nữa có thể xén mất chính cái biển vừa nhìn thấy.
        """
        if crop_bgr is None or crop_bgr.size == 0:
            return "", 0.0
        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        preview = crop_bgr
        if crop_bgr.shape[1] > 480:
            scale = 480 / crop_bgr.shape[1]
            preview = cv2.resize(
                crop_bgr,
                (480, max(1, int(crop_bgr.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
        ok, encoded = cv2.imencode(
            ".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 78]
        )
        if not ok:
            return "", sharpness
        return base64.b64encode(encoded.tobytes()).decode("ascii"), sharpness

    def _collect_unrecognized_vehicles(
        self,
        frame_bgr: np.ndarray,
        objects: list[dict[str, Any]],
        captured_at: float,
    ) -> None:
        """Giữ ảnh đẹp nhất của mỗi xe và chốt những xe rời khung không có biển."""
        min_hits = getattr(self.settings, "unrecognized_min_track_hits", 4)
        grace = getattr(self.settings, "unrecognized_grace_seconds", 6.0)
        min_score = getattr(self.settings, "unrecognized_min_score", 0.35)

        with self._vehicle_lock:
            # 1. Cập nhật ảnh xem trước: ưu tiên xe to (gần camera) và nét.
            for obj in objects:
                if obj.get("predicted"):
                    continue
                box = obj["box"]
                area = max(0, box[2] - box[0]) * max(0, box[3] - box[1])
                if area <= 0:
                    continue
                track_key = int(obj["track_id"][1:])
                score = float(obj.get("score", 0.0))
                previous = self._vehicle_previews.get(track_key)
                # Điểm tin cậy cao nhất cả đời track: cập nhật mỗi khung (rẻ),
                # độc lập với việc mã hóa lại ảnh.
                if previous is not None:
                    previous["best_score"] = max(previous["best_score"], score)
                    # Chỉ mã hóa lại khi xe to lên rõ rệt, tránh encode mỗi khung.
                    if area < previous["area"] * 1.15:
                        continue
                thumbnail, sharpness = self._encode_vehicle_preview(
                    frame_bgr, box
                )
                if not thumbnail:
                    continue
                # Giữ lại LỊCH SỬ ảnh chứ không chỉ ảnh to nhất. Không tốn
                # thêm CPU: các ảnh này vốn đã được mã hoá ở những khung trước
                # rồi bị vứt đi. Chỉ tốn bộ nhớ (~45KB mỗi ảnh sau base64),
                # nên chặn ở 5 khung — đủ để thấy xe tiến lại gần dần mà không
                # phình theo số xe đang bám.
                frames = (
                    previous["frames"]
                    if previous is not None and "frames" in previous
                    else collections.deque(maxlen=5)
                )
                frames.append(
                    {
                        "thumbnail": thumbnail,
                        "sharpness": round(sharpness, 1),
                        "width": int(max(0, box[2] - box[0])),
                        "captured_at": epoch_to_utc(captured_at),
                    }
                )
                self._vehicle_previews[track_key] = {
                    "area": area,
                    "sharpness": sharpness,
                    "thumbnail": thumbnail,
                    "frames": frames,
                    "category": obj.get("category", "Xe"),
                    "score": score,
                    "best_score": max(
                        score,
                        previous["best_score"] if previous else 0.0,
                    ),
                    "hits": obj.get("hits", 0),
                    "captured_at": captured_at,
                }

            # 2. Xe vừa rời khung: chờ hết grace rồi mới chốt (biển có thể đến trễ).
            for track in self._vehicle_tracker.take_expired():
                preview = self._vehicle_previews.pop(track.track_id, None)
                if track.plate_seen or preview is None:
                    continue
                if track.hits < min_hits:
                    continue
                # Xe đạp không có biển nên không bao giờ "đọc được"; để chúng
                # vào danh sách này chỉ khiến người dùng tưởng AI đang bỏ sót.
                if preview.get("category") in NO_PLATE_CATEGORIES:
                    continue
                # Dùng điểm lúc xe ở gần nhất (ảnh đẹp nhất), không dùng
                # điểm lúc hết hạn vì nó đã bị chiết khấu qua các khung mất dấu.
                if float(preview.get("best_score", 0.0)) < min_score:
                    continue
                self._pending_unrecognized.append(
                    {
                        "track": track,
                        "deadline": captured_at + grace,
                        "preview": preview,
                    }
                )

            # 3. Chốt các mục đã qua thời gian chờ.
            still_pending = []
            for entry in self._pending_unrecognized:
                if entry["track"].plate_seen:
                    continue
                if captured_at < entry["deadline"]:
                    still_pending.append(entry)
                    continue
                track = entry["track"]
                preview = entry["preview"]
                self._unrecognized.appendleft(
                    {
                        "id": f"veh-{self.camera.id[:8]}-{track.track_id}",
                        "track_code": f"V{track.track_id:04d}",
                        # Ưu tiên khung CÓ BIỂN. Khung xe to nhất thường là lúc
                        # xe đã đi ngang qua và biển quay đi mất, nên nó là ảnh
                        # đẹp mà vô dụng cho người cần đọc biển bằng mắt.
                        "thumbnail": preview.get("plate_thumbnail")
                        or preview["thumbnail"],
                        "has_plate_view": bool(preview.get("plate_thumbnail")),
                        "category": preview["category"],
                        "score": round(
                            float(preview.get("best_score", 0.0)) * 100.0, 1
                        ),
                        "track_hits": track.hits,
                        "sharpness": round(
                            preview.get("plate_sharpness", preview["sharpness"]),
                            1,
                        ),
                        "first_seen_at": epoch_to_utc(track.first_seen_at),
                        "last_seen_at": epoch_to_utc(track.last_seen_at),
                        "queued_at": epoch_to_utc(track.last_seen_at),
                    }
                )
            self._pending_unrecognized = still_pending

            # 4. Dọn ảnh xem trước của track không còn tồn tại (track trùng bị
            # loại thẳng nên không đi qua nhánh hết hạn ở bước 2).
            if len(self._vehicle_previews) > 64:
                live = {
                    track.track_id
                    for track in self._vehicle_tracker.live_tracks()
                }
                self._vehicle_previews = {
                    key: value
                    for key, value in self._vehicle_previews.items()
                    if key in live
                }

    def note_plate_positions(
        self,
        predictions: list[PlatePrediction],
        captured_at: float,
    ) -> None:
        """Đánh dấu xe đã đọc được biển số (gọi từ luồng tiêu thụ AI).

        Biển số được nhận diện trễ hơn lúc chụp khung hình, nên phải so khớp
        với vị trí xe TẠI THỜI ĐIỂM chụp thay vì vị trí hiện tại.
        """
        if not predictions:
            return
        centers = [
            (
                (prediction.box[0] + prediction.box[2]) / 2.0,
                (prediction.box[1] + prediction.box[3]) / 2.0,
            )
            for prediction in predictions
        ]
        tolerance = max(
            1.0, getattr(self.settings, "ai_full_scan_interval_seconds", 2.0)
        )
        with self._vehicle_lock:
            candidates = list(self._vehicle_tracker.live_tracks())
            candidates.extend(
                entry["track"] for entry in self._pending_unrecognized
            )
            for track in candidates:
                if track.plate_seen:
                    continue
                for center in centers:
                    if track.contains_point_at(
                        center, captured_at, time_tolerance=tolerance
                    ):
                        track.plate_seen = True
                        break

    def note_plate_sightings(
        self,
        seen_boxes: list[tuple[int, int, int, int]],
        crop_bgr: np.ndarray,
        crop_origin: tuple[int, int],
        captured_at: float,
    ) -> None:
        """Giữ ảnh cắt NÀO CÓ BIỂN làm ảnh xem trước, thay vì ảnh xe to nhất.

        Camera đặt chéo nên khung xe to nhất thường là lúc xe đã đi ngang qua
        và biển quay đi mất; ảnh có biển lại là một khung trước đó, xe nhỏ hơn.
        Chọn theo diện tích xe vì thế hay ra đúng cái ảnh vô dụng.

        `seen_boxes` là hộp biển bộ dò NHÌN THẤY nhưng OCR không ra chuỗi hợp
        lệ — chính là những xe rơi vào danh sách "không đọc được biển". Trong
        số các khung có biển, giữ khung có BIỂN to nhất (không phải xe to nhất).
        """
        if not seen_boxes or crop_bgr is None or crop_bgr.size == 0:
            return
        # Bộ dò biển bắt cả CHỮ IN CHÌM trên video: tên camera và đồng hồ ngày
        # giờ. Đo được trong 6 phút: "TIUYCIIG02" (THUY CHIEN 02), "MEED1MMT"
        # (MEDIAMART), "20802170" (dấu vết ngày giờ). Nhận nhầm mấy dòng đó làm
        # biển sẽ chọn ra đúng cái ảnh vô dụng — thứ mà hàm này sinh ra để tránh.
        # Lọc theo TỈ LỆ CẠNH: biển VN nằm khoảng 1,3 (xe máy 2 hàng) đến 5,5
        # (ô tô 1 hàng), còn dòng chữ in chìm dài và mỏng hơn hẳn.
        ox, oy = crop_origin
        ch, cw = crop_bgr.shape[:2]
        # Khung đầy đủ, để đối chiếu với vùng bỏ qua (vốn theo tỉ lệ 0-1 của
        # cả khung, không phải của ảnh cắt).
        full_w = max(1, ox + cw)
        full_h = max(1, oy + ch)
        hop_hop_le = []
        for b in seen_boxes:
            w = max(0, b[2] - b[0])
            h = max(0, b[3] - b[1])
            if w <= 0 or h <= 0:
                continue
            if not 1.3 <= w / h <= 5.5:
                continue
            # Tỉ lệ cạnh chưa đủ: chữ in chìm cũng lọt qua nếu nó ngắn. Vùng
            # người dùng khoanh mới là thứ chắc chắn.
            if self._in_ignore_zone(
                ox + (b[0] + b[2]) / 2.0,
                oy + (b[1] + b[3]) / 2.0,
                full_w,
                full_h,
            ):
                continue
            hop_hop_le.append(w * h)
        if not hop_hop_le:
            return
        dien_tich = max(hop_hop_le)
        if dien_tich <= 0:
            return
        tam = (ox + cw / 2.0, oy + ch / 2.0)
        tolerance = max(
            1.0, getattr(self.settings, "ai_full_scan_interval_seconds", 2.0)
        )
        with self._vehicle_lock:
            candidates = list(self._vehicle_tracker.live_tracks())
            candidates.extend(
                entry["track"] for entry in self._pending_unrecognized
            )
            for track in candidates:
                if track.plate_seen:
                    continue
                if not track.contains_point_at(
                    tam, captured_at, time_tolerance=tolerance
                ):
                    continue
                preview = self._vehicle_previews.get(track.track_id)
                if preview is None:
                    return
                if dien_tich <= float(preview.get("plate_area", 0.0)):
                    return
                thumbnail, sharpness = self._encode_preview_image(crop_bgr)
                if not thumbnail:
                    return
                preview["plate_area"] = float(dien_tich)
                preview["plate_thumbnail"] = thumbnail
                preview["plate_sharpness"] = sharpness
                return

    def get_unrecognized_snapshot(self) -> list[dict[str, Any]]:
        with self._vehicle_lock:
            return list(self._unrecognized)

    def _resume_persisted_queue(self) -> None:
        persisted_paths: list[Path] = []
        with os.scandir(self._queue_dir) as entries:
            for entry in entries:
                if not entry.is_file() or not entry.name.endswith(".json"):
                    continue
                persisted_paths.append(Path(entry.path))

        persisted_paths.sort(key=lambda path: path.stat().st_mtime_ns)
        has_more = len(persisted_paths) > self.settings.ai_queue_max_items
        selected = persisted_paths[: self.settings.ai_queue_max_items]

        existing = []
        invalid_count = 0
        for path in selected:
            try:
                with path.open("r", encoding="utf-8") as queue_file:
                    existing.append(json.load(queue_file))
            except (OSError, ValueError, TypeError):
                invalid_count += 1

        existing.sort(key=lambda item: item.get("queued_at", ""))
        for item in existing:
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                break

        if has_more:
            LOGGER.warning(
                "Camera %s has more than %d persisted queue items; resuming %d",
                self.camera.id,
                self.settings.ai_queue_max_items,
                len(existing),
            )
        if invalid_count:
            LOGGER.warning(
                "Camera %s skipped %d invalid persisted queue items",
                self.camera.id,
                invalid_count,
            )

    @staticmethod
    def _remove_queue_files(*paths: Path) -> None:
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                LOGGER.warning("Failed to remove queue file %s", path.name)

    @staticmethod
    def _expand_motion_box(
        box: tuple[int, int, int, int],
        frame_width: int,
        frame_height: int,
    ) -> tuple[int, int, int, int]:
        """Expand a motion region so inference sees the whole object."""
        x1, y1, x2, y2 = box
        box_width = max(1, x2 - x1)
        box_height = max(1, y2 - y1)
        padding_x = max(64, round(box_width * 0.75))
        padding_y = max(64, round(box_height * 0.75))
        return (
            max(0, x1 - padding_x),
            max(0, y1 - padding_y),
            min(frame_width, x2 + padding_x),
            min(frame_height, y2 + padding_y),
        )

    def get_queue_snapshot(self) -> list[dict[str, Any]]:
        snapshot_getter = getattr(
            self.processor, "active_track_snapshots", None
        )
        active_tracks = (
            snapshot_getter(self.camera.id)
            if callable(snapshot_getter)
            else []
        )
        with self._status_lock:
            recent_items = list(self._recent_items)

        snapshot = active_tracks + recent_items
        return [
            {
                "id": item["id"],
                "queued_at": item["queued_at"],
                "thumbnail": item.get("thumbnail", ""),
                "image_url": item.get("image_url", ""),
                "status": item.get("status", ""),
                "events_count": item.get("events_count", 0),
                "plate": item.get("plate", ""),
                "quality_score": item.get("quality_score"),
                "plate_area_px": item.get("plate_area_px"),
                "sharpness": item.get("sharpness"),
                "track_hits": item.get("track_hits"),
                "track_started_at": item.get("track_started_at"),
                "track_ended_at": item.get("track_ended_at"),
                "kind": item.get("kind", ""),
            }
            for item in snapshot
        ][:12]

    def _update_status(self, **values: Any) -> None:
        with self._status_lock:
            self._status.update(values)

    def _record_committed_events(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        with self._status_lock:
            self._status["events_created"] += len(events)
            self._status["last_event_at"] = events[-1]["captured_at"]
            for event in events:
                track_hits = int(event.get("track_hits", 1))
                self._recent_items.appendleft(
                    {
                        "id": f"event-{event['id']}",
                        "queued_at": event["captured_at"],
                        "thumbnail": event.get("thumbnail", ""),
                        "image_url": event.get("image_path", ""),
                        "status": (
                            f"Ảnh tốt nhất • {track_hits} khung"
                        ),
                        "events_count": 1,
                        "plate": event.get("display_plate", ""),
                        "quality_score": event.get("quality_score"),
                        "plate_area_px": event.get("plate_area_px"),
                        "sharpness": event.get("sharpness"),
                        "track_hits": track_hits,
                        "track_started_at": event.get("track_started_at"),
                        "track_ended_at": event.get("track_ended_at"),
                        "kind": "completed_track",
                    }
                )

    _FRAME_KEYS = ("full_frame", "roi_frame")

    @classmethod
    def _without_frames(cls, item: dict[str, Any]) -> dict[str, Any]:
        """Bỏ khung numpy: không đưa được vào JSON và giữ lại thì tốn RAM."""
        return {k: v for k, v in item.items() if k not in cls._FRAME_KEYS}

    def _persist_queue_item(self, item: dict[str, Any]) -> None:
        json_path = Path(item["json_path"])
        temporary_path = json_path.with_suffix(".json.tmp")
        try:
            temporary_path.write_text(
                json.dumps(self._without_frames(item), ensure_ascii=False),
                encoding="utf-8",
            )
            temporary_path.replace(json_path)
        finally:
            temporary_path.unlink(missing_ok=True)

    def _retry_or_quarantine(
        self, item: dict[str, Any], error: Exception
    ) -> None:
        attempts = int(item.get("attempts", 0)) + 1
        item["attempts"] = attempts
        item["last_error"] = f"{type(error).__name__}: {error}"

        if self._stop_event.is_set():
            item["status"] = "Chờ khởi động lại"
            return

        if attempts <= self.settings.ai_queue_max_retries:
            item["status"] = (
                f"Thử lại {attempts}/{self.settings.ai_queue_max_retries}"
            )
            try:
                self._persist_queue_item(item)
                self._stop_event.wait(min(5.0, 0.5 * (2 ** (attempts - 1))))
                self._queue.put_nowait(item)
                return
            except (OSError, queue.Full) as persist_error:
                error = persist_error
                item["last_error"] = (
                    f"{type(persist_error).__name__}: {persist_error}"
                )

        quarantine_dir = (
            Path(self.settings.data_dir) / "queue_quarantine" / self.camera.id
        )
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        for key in ("full_frame_path", "roi_frame_path", "json_path"):
            source = Path(item[key])
            if not source.exists():
                continue
            destination = quarantine_dir / source.name
            try:
                source.replace(destination)
            except OSError:
                LOGGER.warning(
                    "Failed to quarantine queue file %s", source.name
                )

        item["status"] = "Cách ly sau lỗi"
        with self._status_lock:
            # Không giữ khung numpy trong danh sách hiển thị: vừa tốn RAM vừa
            # không đưa được vào JSON của API.
            self._recent_items.appendleft(self._without_frames(item))
        self._update_status(
            last_error=f"Queue item {item['id']} quarantined: {error}"
        )

    def _flush_expired_tracks(self) -> None:
        try:
            events = self.processor.flush_expired(self.camera.id)
            self._record_committed_events(events)
        except Exception as exc:
            LOGGER.exception(
                "Failed to flush expired tracks for camera %s",
                self.camera.id,
            )
            self._update_status(
                last_error=f"Track flush error: {type(exc).__name__}: {exc}"
            )

    def _mark_file_completed(self) -> None:
        self._file_completed = True
        self._completion_marker.write_text(utc_now(), encoding="utf-8")
        self._update_status(file_completed=True)

    def _queue_item_too_old(self, item: dict[str, Any]) -> bool:
        """Mục chờ quá lâu thì đọc xong cũng không gắn được vào xe nào.

        Không áp cho nguồn là tệp video: ở đó mốc thời gian khung không phản ánh
        thời gian thật, bỏ theo tuổi sẽ vứt sạch nội dung.
        """
        max_age = getattr(self.settings, "ai_queue_max_item_age_seconds", 3.0)
        if max_age <= 0:
            return False
        if str(self.camera.rtsp_url or "").startswith("file://"):
            return False
        captured = item.get("frame_captured_at")
        if not isinstance(captured, (int, float)):
            return False
        return (time.time() - float(captured)) > max_age

    def _run_consumer(self) -> None:
        while not self._stop_event.is_set():
            if not self._enabled:
                self._stop_event.wait(0.5)
                continue
            
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                self._flush_expired_tracks()
                continue

            if self._queue_item_too_old(item):
                self.drops_counter.tick()
                self._remove_queue_files(
                    Path(item["full_frame_path"]),
                    Path(item["roi_frame_path"]),
                    Path(item["json_path"]),
                )
                self._queue.task_done()
                continue

            full_frame = None
            roi_frame = None
            try:
                # Mục chuyền trong bộ nhớ (đường nhanh) đã có sẵn khung.
                full_frame = item.get("full_frame")
                roi_frame = item.get("roi_frame")
                if full_frame is None or roi_frame is None:
                    full_frame = cv2.imread(item["full_frame_path"])
                    roi_frame = cv2.imread(item["roi_frame_path"])
                if full_frame is None or roi_frame is None:
                    raise ValueError("Persisted queue frame is unreadable")
            except Exception as exc:
                self._retry_or_quarantine(item, exc)
                self._queue.task_done()
                continue

            with self._status_lock:
                item["status"] = "Đang phân tích AI..."
                self._processing_item = item

            try:
                t0 = time.perf_counter()
                events, predictions = self.processor.analyze_and_store(
                    roi_frame,
                    self.camera.id,
                    self.camera.name,
                    self.camera.location,
                    captured_at=item.get("queued_at"),
                    full_frame_bgr=full_frame,
                    roi_x_offset=item.get("roi_x_offset", 0),
                    roi_y_offset=item.get("roi_y_offset", 0),
                    ignore_test=self._in_ignore_zone,
                    vehicle_type=item.get(
                        "vehicle_type", UNKNOWN_VEHICLE_TYPE
                    ),
                )
                t1 = time.perf_counter()

                # Xe nào có biển trong khung thì không tính là "không đọc được".
                frame_epoch = item.get("frame_captured_at")
                if not frame_epoch:
                    # Mục hàng đợi cũ (khôi phục từ đĩa) chưa có epoch: suy từ ISO.
                    try:
                        frame_epoch = datetime.fromisoformat(
                            item["queued_at"]
                        ).timestamp()
                    except (KeyError, TypeError, ValueError):
                        frame_epoch = 0.0
                self.note_plate_positions(predictions, frame_epoch)
                # Hộp biển NHÌN THẤY mà không đọc ra chuỗi hợp lệ: đúng những
                # xe sắp vào danh sách "không đọc được biển". Phải đọc ngay ở
                # đây vì giá trị này cục bộ theo luồng của lần predict vừa rồi.
                try:
                    seen_boxes = self.processor.engine.last_seen_plate_boxes()
                except AttributeError:
                    seen_boxes = []
                if seen_boxes:
                    self.note_plate_sightings(
                        seen_boxes,
                        roi_frame,
                        (
                            int(item.get("roi_x_offset", 0)),
                            int(item.get("roi_y_offset", 0)),
                        ),
                        frame_epoch,
                    )
                
                with self._status_lock:
                    item["status"] = f"Hoàn thành ({int((t1-t0)*1000)}ms)"
                    item["events_count"] = len(events) if events else 0
                    self._processing_item = None

                # Mục đi đường bộ nhớ không tạo file, khỏi gọi unlink vô ích.
                if "full_frame" not in item:
                    self._remove_queue_files(
                        Path(item["full_frame_path"]),
                        Path(item["roi_frame_path"]),
                        Path(item["json_path"]),
                    )
                self.ai_fps_counter.tick()

                latency_ms = (t1 - t0) * 1000.0
                status = self.status()
                engine_stats = self.processor.engine.last_call_stats()
                
                current_latency = status.get("ai_latency_ms", 0.0)
                new_latency = latency_ms if current_latency == 0.0 else (current_latency * 0.9 + latency_ms * 0.1)
                
                updates: dict[str, Any] = {
                    "ai_latency_ms": new_latency,
                    "inference_wait_ms": engine_stats["wait_ms"],
                    "inference_ms": engine_stats["inference_ms"],
                    "inference_provider": self.processor.engine.provider,
                    "model_version": self.processor.engine.model_version,
                    "last_error": None,
                }
                self._update_status(**updates)
                self._record_committed_events(events)
            except Exception as exc:
                LOGGER.exception("LPR Consumer processing failed")
                self._retry_or_quarantine(item, exc)
                self._update_status(last_error=f"LPR Error: {type(exc).__name__}: {exc}")
            finally:
                with self._status_lock:
                    if self._processing_item is item:
                        self._processing_item = None
                self._queue.task_done()

    def _run_producer(self) -> None:
        self._update_status(running=True)
        try:
            while not self._stop_event.is_set():
                if not self._enabled:
                    self._update_status(stream_connected=False)
                    self._stop_event.wait(0.5)
                    continue
                if self._file_completed:
                    break
                self._capture_session()
                if self._file_completed:
                    break
                if not self._stop_event.is_set():
                    self._stop_event.wait(self.settings.ai_reconnect_seconds)
        finally:
            self._update_status(running=False, stream_connected=False)

    def _capture_url(self) -> str:
        if self.camera.rtsp_url and self.camera.rtsp_url.startswith("file://"):
            return self.camera.rtsp_url[7:]
        base_url = self.settings.go2rtc_rtsp_base.rstrip("/")
        return f"{base_url}/{self.camera.id}"

    _CUVID_BY_CODEC = {
        "hevc": "hevc_cuvid",
        "h265": "hevc_cuvid",
        "h264": "h264_cuvid",
        "avc": "h264_cuvid",
        "av1": "av1_cuvid",
    }

    def _probe_stream(self, stream_url: str) -> tuple[str | None, tuple[int, int] | None]:
        """Dò codec + kích thước, có nhớ lại.

        PHẢI gọi NGOÀI _CAPTURE_LOCK: mỗi ffprobe mất vài giây, nếu nằm trong
        khoá thì 21 camera phải xếp hàng nhau, mất hàng phút mới lên hết.
        """
        if self._stream_probe is not None:
            return self._stream_probe
        codec = self._probe_codec(stream_url)
        size = FFmpegMjpegCapture.probe_size(stream_url)
        # Dò lúc NVR chưa thông thì cả hai đều rỗng. Nhớ kết quả rỗng đó sẽ
        # ghim camera vào đường JPEG chậm MÃI MÃI (thiếu size nên bỏ qua khung
        # thô, thiếu codec nên không chọn được cuvid) dù luồng đã lên lại —
        # chỉ nhớ khi dò được thật, lần kết nối sau sẽ dò lại.
        if codec is None and size is None:
            return (None, None)
        self._stream_probe = (codec, size)
        return self._stream_probe

    def _open_ffmpeg_capture(self, stream_url: str) -> Any:
        """Mở luồng theo thứ tự ưu tiên, mỗi bước hỏng thì lùi một nấc:
        NVDEC + khung thô  ->  NVDEC + JPEG  ->  CPU + JPEG.
        """
        want_hw = getattr(self.settings, "ai_hwaccel", True)
        want_raw = getattr(self.settings, "ai_raw_frames", True)
        target_width = int(getattr(self.settings, "ai_capture_width", 0) or 0)
        raw_codec, probed_size = self._probe_stream(stream_url)
        codec = (
            self._CUVID_BY_CODEC.get((raw_codec or "").lower())
            if want_hw
            else None
        )

        def verified(capture: Any, label: str) -> Any | None:
            """ffmpeg khởi động được cả khi NVDEC hỏng — chỉ chết lúc đọc
            khung đầu. Phải đọc thật một khung mới biết dùng được hay không.

            Gắn capture vào worker NGAY TRƯỚC lần read đầu: đây chính là chỗ
            decoder có thể treo khi khởi động. Nếu chỉ gắn sau khi read thành
            công thì watchdog/stop không có tay cầm để terminate ffmpeg đang
            kẹt, và luồng producer cũ sẽ rò rỉ sau lần tự khởi động lại.
            """
            with self._capture_lock:
                self._active_capture = capture
            try:
                ok, frame = capture.read()
            except Exception:
                ok, frame = False, None
            finally:
                with self._capture_lock:
                    if self._active_capture is capture:
                        self._active_capture = None
            if ok and frame is not None:
                capture.push_back(frame)
                if not self._hwaccel_logged:
                    LOGGER.info("Camera %s: %s", self.camera.id, label)
                    self._hwaccel_logged = True
                return capture
            capture.release()
            return None

        if want_hw and want_raw and target_width > 0:
            if probed_size:
                source_w, source_h = probed_size
                width = min(target_width, source_w)
                # Giữ tỉ lệ khung hình, làm tròn về số chẵn cho bộ mã hoá.
                height = max(2, int(round(width * source_h / source_w / 2)) * 2)
                try:
                    capture = verified(
                        FFmpegRawCapture(
                            stream_url,
                            self.settings.ai_fps,
                            width,
                            height,
                            hwaccel=True,
                            codec=codec,
                        ),
                        f"giải mã GPU + khung thô {width}x{height}",
                    )
                    if capture is not None:
                        return capture
                except Exception:
                    LOGGER.warning(
                        "Khung thô không dùng được cho camera %s",
                        self.camera.id,
                        exc_info=True,
                    )

        if want_hw:
            try:
                capture = verified(
                    FFmpegMjpegCapture(
                        stream_url,
                        self.settings.ai_fps,
                        hwaccel=True,
                        codec=codec,
                        target_width=target_width,
                    ),
                    f"giải mã GPU ({codec or 'cuda'})",
                )
                if capture is not None:
                    return capture
                LOGGER.warning(
                    "NVDEC không đọc được khung cho camera %s; dùng CPU",
                    self.camera.id,
                )
            except Exception:
                LOGGER.warning(
                    "Không bật được NVDEC cho camera %s; dùng CPU",
                    self.camera.id,
                    exc_info=True,
                )

        return FFmpegMjpegCapture(
            stream_url, self.settings.ai_fps, target_width=target_width
        )

    def _probe_codec(self, stream_url: str) -> str | None:
        """Lấy tên codec để chọn đúng bộ giải mã cuvid."""
        try:
            result = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-rtsp_transport", "tcp",
                    "-select_streams", "v:0",
                    "-show_entries", "stream=codec_name",
                    "-of", "default=nw=1:nk=1",
                    stream_url,
                ],
                capture_output=True,
                text=True,
                timeout=12,
            )
            return (result.stdout or "").strip() or None
        except Exception:
            return None

    def _capture_session(self) -> None:
        # Browser clients never receive this internal go2rtc RTSP URL.
        stream_url = self._capture_url()
        
        LOGGER.info("Opening AI video capture for camera %s", self.camera.id)

        try:
            is_file_source = bool(
                self.camera.rtsp_url
                and self.camera.rtsp_url.startswith("file://")
            )
            if is_file_source:
                # Khoá chỉ để bảo vệ cv2.VideoCapture (FFmpeg/DNS hay segfault
                # khi khởi tạo song song). ffmpeg chạy tiến trình riêng nên
                # KHÔNG cần khoá — giữ khoá ở đây sẽ bắt các camera xếp hàng
                # nhau, mỗi cái vài giây, làm cả hệ thống lên rất chậm.
                with _CAPTURE_LOCK:
                    capture = cv2.VideoCapture(stream_url)
            else:
                capture = self._open_ffmpeg_capture(stream_url)
        except (OSError, ValueError) as exc:
            LOGGER.error(
                "Failed to start decoder for camera %s: %s",
                self.camera.id,
                type(exc).__name__,
            )
            self._update_status(
                stream_connected=False,
                last_error="RTSP decoder could not start; retrying.",
            )
            return
            
        if not capture.isOpened():
            LOGGER.error(f"Failed to open capture for {self.camera.id} from {stream_url}")
            self._update_status(
                stream_connected=False,
                last_error="Không mở được luồng RTSP AI; sẽ tự kết nối lại.",
            )
            capture.release()
            return

        with self._capture_lock:
            self._active_capture = capture

        self._update_status(stream_connected=True, last_error=None)
        interval = 1.0 / self.settings.ai_fps
        next_inference = time.monotonic()
        failed_reads = 0
        video_start_time = time.monotonic()
        is_file = self.camera.rtsp_url.startswith("file://")
        
        # Motion detection initialization
        last_full_scan = float("-inf")
        motion_detector = cv2.createBackgroundSubtractorMOG2(history=50, varThreshold=30, detectShadows=False)
        
        try:
            while not self._stop_event.is_set() and self._enabled:
                now = time.monotonic()
                
                if is_file and now < next_inference:
                    self._stop_event.wait(next_inference - now)
                    now = time.monotonic()
                
                if is_file:
                    elapsed = now - video_start_time
                    target_msec = elapsed * 1000.0
                    total_frames = capture.get(cv2.CAP_PROP_FRAME_COUNT)
                    fps = capture.get(cv2.CAP_PROP_FPS)
                    if fps > 0 and total_frames > 0:
                        duration_msec = (total_frames / fps) * 1000.0
                        if target_msec >= duration_msec:
                            if not self.settings.ai_file_loop:
                                self._mark_file_completed()
                                break
                            video_start_time = now
                            target_msec = 0.0
                        capture.set(cv2.CAP_PROP_POS_MSEC, target_msec)
                
                ok, frame = capture.read()
                if not ok or frame is None:
                    if is_file:
                        if not self.settings.ai_file_loop:
                            self._mark_file_completed()
                            break
                        capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        video_start_time = time.monotonic()
                        continue
                        
                    failed_reads += 1
                    if failed_reads >= 10:
                        self._update_status(
                            stream_connected=False,
                            last_error="Luồng RTSP bị gián đoạn; đang kết nối lại.",
                        )
                        break
                    time.sleep(0.05)
                    continue
                frame_captured_at = time.time()
                now = time.monotonic()
                self.stream_fps_counter.tick()
                failed_reads = 0

                if (
                    not is_file
                    and not getattr(capture, "is_rate_limited", False)
                    and now < next_inference
                ):
                    self.drops_counter.tick()
                    continue

                now = time.monotonic()
                next_inference = now + interval
                try:
                    # 1. Downscale
                    height, width = frame.shape[:2]
                    if width > self.settings.ai_max_frame_width:
                        scale = self.settings.ai_max_frame_width / width
                        frame = cv2.resize(
                            frame,
                            (
                                self.settings.ai_max_frame_width,
                                int(height * scale),
                            ),
                        )
                        height, width = frame.shape[:2]

                    tracked_objects = self._detect_and_track_vehicles(
                        frame,
                        frame_captured_at=frame_captured_at,
                    )
                    vehicle_candidates = self._vehicle_crop_candidates(
                        tracked_objects, width, height
                    )

                    # 2. Cắt theo VÙNG NHẬN DIỆN của camera (mặc định nửa dưới
                    # khung hình). Dò chuyển động chỉ chạy trong vùng này nên
                    # bớt được phần lớn pixel của mỗi khung.
                    roi_x, roi_y, roi_x2, roi_y2 = self._roi_bbox(width, height)
                    roi_frame = frame[roi_y:roi_y2, roi_x:roi_x2]
                    if roi_frame.size == 0:
                        roi_x, roi_y = 0, 0
                        roi_frame = frame
                        
                    # 3. Motion Detection & Cropping
                    # Dò chuyển động ở ảnh THU NHỎ: đo bằng py-spy, MOG2 +
                    # morphology + findContours ở độ phân giải đầy đủ chiếm
                    # 38% CPU của cả tiến trình. Chỉ cần biết VÙNG có chuyển
                    # động nên ảnh nhỏ là đủ; khung tìm được nhân ngược lại
                    # (và vẫn được _expand_motion_box nới thêm).
                    motion_scale = 1.0
                    motion_input = roi_frame
                    motion_width = int(
                        getattr(self.settings, "ai_motion_width", 0) or 0
                    )
                    if 0 < motion_width < roi_frame.shape[1]:
                        motion_scale = motion_width / roi_frame.shape[1]
                        motion_input = cv2.resize(
                            roi_frame,
                            (
                                motion_width,
                                max(1, int(roi_frame.shape[0] * motion_scale)),
                            ),
                            interpolation=cv2.INTER_AREA,
                        )

                    fg_mask = motion_detector.apply(motion_input)

                    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
                    fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel)
                    fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, kernel)

                    contours, _ = cv2.findContours(fg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

                    bboxes = []
                    minimum_motion_area = max(
                        64.0,
                        motion_input.shape[0]
                        * motion_input.shape[1]
                        * self.settings.ai_motion_min_area_ratio,
                    )
                    inverse_scale = 1.0 / motion_scale
                    for c in contours:
                        if cv2.contourArea(c) >= minimum_motion_area:
                            x, y, w, h = cv2.boundingRect(c)
                            if motion_scale != 1.0:
                                x = int(x * inverse_scale)
                                y = int(y * inverse_scale)
                                w = int(w * inverse_scale)
                                h = int(h * inverse_scale)
                            bboxes.append((x, y, w, h))

                    force_full_scan = (
                        now - last_full_scan
                        >= self.settings.ai_full_scan_interval_seconds
                    )

                    # Có hộp xe thì cắt theo xe và BỎ HẲN quét toàn khung: bộ dò
                    # xe đã nhìn cả khung ở mỗi lượt rồi, còn đưa nguyên khung
                    # vào bộ dò biển 384x384 chỉ làm biển co lại (xem
                    # _vehicle_crop_boxes). Dò chuyển động vẫn chạy để giữ mô
                    # hình nền MOG2 đúng nhịp cho lúc phải lùi về đường cũ.
                    if vehicle_candidates:
                        crop_candidates = vehicle_candidates
                        force_full_scan = False
                    else:
                        if force_full_scan:
                            bboxes = [(0, 0, roi_frame.shape[1], roi_frame.shape[0])]
                        elif not bboxes:
                            status = self.status()
                            self._update_status(
                                frames_processed=status["frames_processed"] + 1,
                                last_frame_at=utc_now()
                            )
                            next_inference = now + interval
                            continue

                        merged_bboxes = []
                        margin = 20
                        for box in sorted(bboxes, key=lambda b: b[0]):
                            x, y, w, h = box
                            x1, y1, x2, y2 = x, y, x + w, y + h
                            matched = False
                            for i, mbox in enumerate(merged_bboxes):
                                mx1, my1, mx2, my2 = mbox
                                if not (x2 < mx1 - margin or x1 > mx2 + margin or y2 < my1 - margin or y1 > my2 + margin):
                                    merged_bboxes[i] = (min(x1, mx1), min(y1, my1), max(x2, mx2), max(y2, my2))
                                    matched = True
                                    break
                            if not matched:
                                merged_bboxes.append((x1, y1, x2, y2))

                        roi_h, roi_w = roi_frame.shape[:2]
                        # Đưa về toạ độ khung ĐẦY ĐỦ để hai đường đi dùng chung
                        # một chỗ cắt và một cách tính offset.
                        crop_candidates = []
                        for mb in merged_bboxes:
                            ex1, ey1, ex2, ey2 = self._expand_motion_box(
                                mb, roi_w, roi_h
                            )
                            crop_candidates.append(
                                ((
                                    roi_x + ex1,
                                    roi_y + ey1,
                                    roi_x + ex2,
                                    roi_y + ey2,
                                ), UNKNOWN_VEHICLE_TYPE)
                            )

                    for (
                        cx1, cy1, cx2, cy2
                    ), vehicle_type in crop_candidates:
                        if self._queue.full():
                            self.drops_counter.tick()
                            break

                        crop = np.ascontiguousarray(frame[cy1:cy2, cx1:cx2])
                        
                        if crop.shape[0] < 40 or crop.shape[1] < 40:
                            continue

                        thumb_h = 160
                        thumb_w = int(thumb_h * (crop.shape[1] / max(1, crop.shape[0])))
                        thumb = cv2.resize(crop, (thumb_w, thumb_h))
                        ok, encoded = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 65])
                        thumb_b64 = base64.b64encode(encoded.tobytes()).decode("ascii") if ok else ""
                        
                        item_id = uuid.uuid4().hex[:8]
                        full_path = self._queue_dir / f"{item_id}_full.jpg"
                        roi_path = self._queue_dir / f"{item_id}_roi.jpg"
                        json_path = self._queue_dir / f"{item_id}.json"
                        
                        item = {
                            "id": item_id,
                            "queued_at": utc_now(),
                            # Epoch của khung hình gốc: dùng để ghép biển số với
                            # vị trí xe TẠI LÚC chụp (AI xử lý trễ hơn).
                            "frame_captured_at": frame_captured_at,
                            "full_frame_path": str(full_path),
                            "roi_frame_path": str(roi_path),
                            "json_path": str(json_path),
                            # crop_boxes đã ở toạ độ khung đầy đủ nên offset lấy
                            # thẳng, KHÔNG cộng roi_y thêm lần nữa.
                            "roi_x_offset": int(cx1),
                            "roi_y_offset": int(cy1),
                            "thumbnail": thumb_b64,
                            "vehicle_type": vehicle_type,
                        }
                        # Hàng đợi còn ngắn thì chuyền thẳng khung trong bộ nhớ.
                        # Ghi JPEG ra đĩa rồi đọc lại chiếm 26% CPU (py-spy),
                        # chỉ đáng làm khi tồn đọng nhiều và cần chịu được
                        # khởi động lại.
                        # Ngưỡng nhỏ và TUYỆT ĐỐI: mỗi mục giữ nguyên khung
                        # đầy (1280x720x3 ~ 2.7MB) nên giữ nhiều sẽ ngốn hàng
                        # GB. Bình thường hàng đợi gần như rỗng nên vẫn đi
                        # đường nhanh; tồn đọng mới rơi xuống ghi đĩa.
                        spill_at = max(
                            1, getattr(self.settings, "ai_queue_memory_items", 4)
                        )
                        try:
                            if self._queue.qsize() < spill_at:
                                item["full_frame"] = frame
                                item["roi_frame"] = crop
                                self._queue.put_nowait(item)
                            else:
                                EventProcessor._write_jpeg(
                                    full_path, frame, quality=85
                                )
                                EventProcessor._write_jpeg(
                                    roi_path, crop, quality=90
                                )
                                self._persist_queue_item(item)
                                self._queue.put_nowait(item)
                            if force_full_scan:
                                last_full_scan = now
                        except queue.Full:
                            self._remove_queue_files(full_path, roi_path, json_path)
                            self.drops_counter.tick()
                        except Exception:
                            self._remove_queue_files(full_path, roi_path, json_path)
                            raise
                    
                    status = self.status()
                    scan_updates = {
                        "full_scans": status.get("full_scans", 0)
                        + (1 if force_full_scan else 0),
                        "motion_scans": status.get("motion_scans", 0)
                        + (0 if force_full_scan else 1),
                    }
                    self._update_status(
                        frames_processed=status["frames_processed"] + 1,
                        last_frame_at=utc_now(),
                        last_error=None,
                        **scan_updates,
                    )
                except Exception as exc:  # keep the stream worker self-healing
                    LOGGER.exception("Recognition failed")
                    self._update_status(last_error=f"{type(exc).__name__}: {exc}")
                    next_inference = time.monotonic() + 15
        finally:
            self._vehicle_tracker.reset()
            stopped_at = time.time()
            LATEST_TRACKING_DATA[self.camera.id] = {
                "ts": stopped_at,
                "captured_at": stopped_at,
                "processed_at": stopped_at,
                "width": 0,
                "height": 0,
                "fps": {"ai": 0.0, "cam": 0.0, "drops": 0.0},
                "video_lead_seconds": float(
                    getattr(
                        self.settings, "vehicle_tracking_video_lead_seconds", 0.45
                    )
                ),
                "objects": [],
            }
            self._update_status(tracked_vehicles=0)
            capture.release()
            with self._capture_lock:
                if self._active_capture is capture:
                    self._active_capture = None
            self._update_status(
                stream_connected=False,
                file_completed=self._file_completed,
            )
