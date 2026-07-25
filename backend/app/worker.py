from __future__ import annotations

import base64
import json
import os
import logging
import queue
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


LOGGER = logging.getLogger(__name__)

# Global tracking data for WebSocket
LATEST_TRACKING_DATA: dict[str, dict[str, Any]] = {}

# Global lock to serialize cv2.VideoCapture calls and prevent FFmpeg/DNS segfaults
_CAPTURE_LOCK = threading.Lock()

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ActiveTrack:
    """Tracks a single vehicle as it moves through the camera frame.

    Collects all AI predictions for the same vehicle and retains
    only the best one (highest combined confidence score).
    """

    __slots__ = (
        "track_id", "plate", "best_prediction", "best_frame",
        "best_score", "last_center", "last_seen", "camera_name",
        "camera_location", "hit_count",
    )

    def __init__(
        self,
        prediction: PlatePrediction,
        frame_bgr: np.ndarray,
        camera_name: str,
        camera_location: str,
    ) -> None:
        self.track_id: str = uuid.uuid4().hex[:12]
        self.plate: str = prediction.plate
        self.best_prediction: PlatePrediction = prediction
        self.best_frame: np.ndarray = frame_bgr
        self.best_score: float = self._score(prediction)
        self.last_center: tuple[float, float] = self._center(prediction.box)
        self.last_seen: float = time.monotonic()
        self.camera_name: str = camera_name
        self.camera_location: str = camera_location
        self.hit_count: int = 1

    @staticmethod
    def _score(pred: PlatePrediction) -> float:
        """Combined confidence: heavily weights OCR, adds detection bonus."""
        return pred.ocr_confidence * 0.7 + pred.detection_confidence * 0.3

    @staticmethod
    def _center(box: tuple[int, int, int, int]) -> tuple[float, float]:
        x1, y1, x2, y2 = box
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

    def update(self, prediction: PlatePrediction, frame_bgr: np.ndarray) -> None:
        """Update the track with a new detection if it scores higher."""
        self.last_seen = time.monotonic()
        self.last_center = self._center(prediction.box)
        self.hit_count += 1
        score = self._score(prediction)
        if score > self.best_score:
            self.best_score = score
            self.best_prediction = prediction
            self.best_frame = frame_bgr
            self.plate = prediction.plate

    def age(self) -> float:
        """Seconds since last detection update."""
        return time.monotonic() - self.last_seen


class EventProcessor:
    # How long (seconds) to wait after last detection before committing a track
    TRACK_COMMIT_TIMEOUT = 0.5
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
        camera_name: str,
        camera_location: str,
        *,
        allow_duplicates: bool = False,
        full_frame_bgr: np.ndarray | None = None,
        roi_x_offset: int = 0,
        roi_y_offset: int = 0,
    ) -> tuple[list[dict[str, Any]], list[PlatePrediction]]:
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
        frame_diagonal = (frame_w ** 2 + frame_h ** 2) ** 0.5

        with self._lock:
            if camera_name not in self._active_tracks:
                self._active_tracks[camera_name] = []
            tracks = self._active_tracks[camera_name]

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
                if not allow_duplicates and self._is_recently_committed(prediction.plate, camera_name):
                    continue

                best_match = self._find_best_match(prediction, tracks, frame_diagonal)
                if best_match is not None:
                    best_match.update(prediction, target_frame)
                    matched_track_ids.add(best_match.track_id)
                else:
                    # New vehicle entering the frame
                    new_track = ActiveTrack(prediction, target_frame, camera_name, camera_location)
                    tracks.append(new_track)
                    matched_track_ids.add(new_track.track_id)

            # --- Phase 2: Commit old tracks that have timed out ---
            committed_events: list[dict[str, Any]] = []
            remaining_tracks: list[ActiveTrack] = []
            for track in tracks:
                if track.age() > self.TRACK_COMMIT_TIMEOUT:
                    # Commit only if the track has enough quality (at least 1 hit)
                    event = self._commit_track(track)
                    if event is not None:
                        committed_events.append(event)
                else:
                    remaining_tracks.append(track)
            self._active_tracks[camera_name] = remaining_tracks

            # Purge old committed entries
            now = time.monotonic()
            cooldown = self.settings.ai_event_cooldown_seconds
            self._recently_committed = {
                k: v for k, v in self._recently_committed.items()
                if now - v < cooldown
            }

        return committed_events, predictions

    def _find_best_match(
        self, prediction: PlatePrediction, tracks: list[ActiveTrack], frame_diagonal: float
    ) -> ActiveTrack | None:
        """Find the existing track that best matches a new detection.

        Uses a combination of spatial distance and text similarity.
        """
        import difflib

        pred_center = ActiveTrack._center(prediction.box)
        best_track: ActiveTrack | None = None
        best_combined_score = 0.0

        for track in tracks:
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

    def _is_recently_committed(self, plate: str, camera_name: str) -> bool:
        """Check if a plate was recently committed (cooldown still active)."""
        key = f"{plate}_{camera_name}"
        last_committed = self._recently_committed.get(key)
        if last_committed is None:
            return False
        return (time.monotonic() - last_committed) < self.settings.ai_event_cooldown_seconds

    def _commit_track(self, track: ActiveTrack) -> dict[str, Any] | None:
        """Save the best prediction from a completed track as an event."""
        prediction = track.best_prediction
        frame_bgr = track.best_frame
        camera_name = track.camera_name
        camera_location = track.camera_location

        LOGGER.info(
            f"Committing track {track.track_id}: plate={prediction.display_plate} "
            f"ocr={prediction.ocr_confidence:.2f} det={prediction.detection_confidence:.2f} "
            f"hits={track.hit_count}"
        )

        # Mark as recently committed
        key = f"{prediction.plate}_{camera_name}"
        self._recently_committed[key] = time.monotonic()

        return self._store(frame_bgr, prediction, camera_name, camera_location)

    def _store(
        self, frame_bgr: np.ndarray, prediction: PlatePrediction, camera_name: str, camera_location: str
    ) -> dict[str, Any]:
        height, width = frame_bgr.shape[:2]
        x1, y1, x2, y2 = prediction.box
        x1 = max(0, min(x1, width - 1))
        y1 = max(0, min(y1, height - 1))
        x2 = max(x1 + 1, min(x2, width))
        y2 = max(y1 + 1, min(y2, height))

        plate_ratio = (x2 - x1) / max(1, y2 - y1)
        vehicle_type = "Xe máy" if plate_ratio < 1.65 else "Xe ô tô"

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

        crop_w = max(int(pw * 5.5), 440)
        crop_h = int(crop_w * 9 / 16)

        if vehicle_type == "Xe máy":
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

        plate_ratio = (x2 - x1) / max(1, y2 - y1)
        vehicle_type = "Xe máy" if plate_ratio < 1.65 else "Xe ô tô"
        record = EventRecord(
            plate=prediction.plate,
            display_plate=prediction.display_plate,
            ocr_confidence=prediction.ocr_confidence,
            detection_confidence=prediction.detection_confidence,
            captured_at=utc_now(),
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


class RecognitionWorker:
    def __init__(
        self,
        settings: Settings,
        processor: EventProcessor,
        camera: CameraRecord,
    ) -> None:
        self.settings = settings
        self.processor = processor
        self.camera = camera
        self._stop_event = threading.Event()
        self._enabled = settings.ai_enabled
        self._producer_thread: threading.Thread | None = None
        self._consumer_thread: threading.Thread | None = None
        
        # Disk-backed queue setup
        self._queue_dir = Path(settings.data_dir) / "queue" / self.camera.id
        self._queue_dir.mkdir(parents=True, exist_ok=True)
        self._queue = queue.Queue(maxsize=0)
        self._recent_items = collections.deque(maxlen=10)
        
        # Resume existing queue items
        try:
            existing = []
            for file in os.listdir(self._queue_dir):
                if file.endswith(".json"):
                    try:
                        with open(self._queue_dir / file, "r", encoding="utf-8") as f:
                            data = json.load(f)
                            existing.append(data)
                    except Exception:
                        pass
            existing.sort(key=lambda x: x.get("queued_at", 0))
            for item in existing:
                self._queue.put_nowait(item)
        except Exception:
            pass
        
        self.ai_fps_counter = FPSCounter(2.0)
        self.stream_fps_counter = FPSCounter(2.0)
        self.drops_counter = FPSCounter(2.0)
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
        }

    def start(self) -> None:
        if self._producer_thread and self._producer_thread.is_alive():
            return
        self._stop_event.clear()
        
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
                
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
        if self._producer_thread:
            self._producer_thread.join(timeout=8)
        if self._consumer_thread:
            self._consumer_thread.join(timeout=8)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._update_status(enabled=enabled)

    def status(self) -> dict[str, Any]:
        with self._status_lock:
            status = dict(self._status)
            status["queue_size"] = self._queue.qsize()
        status["model_ready"] = self.processor.engine.ready
        status["model_error"] = self.processor.engine.last_error
        return status

    def get_queue_snapshot(self) -> list[dict[str, Any]]:
        with self._status_lock:
            pending = list(self._queue.queue)
            pending.sort(key=lambda x: x["queued_at"], reverse=True)
            for p in pending:
                p["status"] = "Đang chờ"
                
            snapshot = []
            if self._processing_item:
                snapshot.append(self._processing_item)
            snapshot.extend(pending)
            snapshot.extend(list(self._recent_items))
            
            return [
                {
                    "id": it["id"],
                    "queued_at": it["queued_at"],
                    "thumbnail": it["thumbnail"],
                    "status": it.get("status", ""),
                    "events_count": it.get("events_count", 0),
                }
                for it in snapshot
            ][:12]

    def _update_status(self, **values: Any) -> None:
        with self._status_lock:
            self._status.update(values)

    def _run_consumer(self) -> None:
        while not self._stop_event.is_set():
            if not self._enabled:
                self._stop_event.wait(0.5)
                continue
            
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
                
            try:
                full_frame = cv2.imread(item["full_frame_path"])
                roi_frame = cv2.imread(item["roi_frame_path"])
                
                # Cleanup disk
                try:
                    os.remove(item["full_frame_path"])
                    os.remove(item["roi_frame_path"])
                    os.remove(item["json_path"])
                except Exception:
                    pass
                
                if full_frame is None or roi_frame is None:
                    continue
            except Exception:
                continue
                
            with self._status_lock:
                item["status"] = "Đang phân tích AI..."
                self._processing_item = item
                
            try:
                t0 = time.perf_counter()
                events, raw_preds = self.processor.analyze_and_store(
                    roi_frame, self.camera.name, self.camera.location, 
                    full_frame_bgr=full_frame, 
                    roi_x_offset=item.get("roi_x_offset", 0),
                    roi_y_offset=item.get("roi_y_offset", 0)
                )
                t1 = time.perf_counter()
                
                # Update realtime tracking
                LATEST_TRACKING_DATA[self.camera.id] = {
                    "ts": time.time(),
                    "width": full_frame.shape[1],
                    "height": full_frame.shape[0],
                    "fps": {
                        "ai": round(self.ai_fps_counter.get_fps(), 1),
                        "cam": round(self.stream_fps_counter.get_fps(), 1),
                        "drops": round(self.drops_counter.get_fps(), 1)
                    },
                    "objects": [
                        {
                            "box": p.box,
                            "label": p.display_plate or p.plate,
                            "score": p.detection_confidence
                        }
                        for p in raw_preds
                    ]
                }
                
                with self._status_lock:
                    item["status"] = f"Hoàn thành ({int((t1-t0)*1000)}ms)"
                    item["events_count"] = len(events) if events else 0
                    self._recent_items.appendleft(item)
                    self._processing_item = None
                
                self.ai_fps_counter.tick()
                
                latency_ms = (t1 - t0) * 1000.0
                status = self.status()
                
                current_latency = status.get("ai_latency_ms", 0.0)
                new_latency = latency_ms if current_latency == 0.0 else (current_latency * 0.9 + latency_ms * 0.1)
                
                updates: dict[str, Any] = {
                    "ai_latency_ms": new_latency,
                    "last_error": None,
                }
                if events:
                    updates["events_created"] = status["events_created"] + len(events)
                    updates["last_event_at"] = events[-1]["captured_at"]
                self._update_status(**updates)
            except Exception as exc:
                LOGGER.exception("LPR Consumer processing failed")
                self._update_status(last_error=f"LPR Error: {type(exc).__name__}: {exc}")

    def _run_producer(self) -> None:
        self._update_status(running=True)
        try:
            while not self._stop_event.is_set():
                if not self._enabled:
                    self._update_status(stream_connected=False)
                    self._stop_event.wait(0.5)
                    continue
                self._capture_session()
                if not self._stop_event.is_set():
                    self._stop_event.wait(self.settings.ai_reconnect_seconds)
        finally:
            self._update_status(running=False, stream_connected=False)

    def _capture_session(self) -> None:
        # Use go2rtc internal stream for OpenCV if it's not a file
        if self.camera.rtsp_url and self.camera.rtsp_url.startswith("file://"):
            stream_url = self.camera.rtsp_url[7:]
        else:
            stream_url = f"{self.settings.go2rtc_url}/api/stream.mp4?src={self.camera.id}"
        
        LOGGER.warning(f"Opening video capture for {self.camera.id} from {stream_url}")
        
        with _CAPTURE_LOCK:
            if self.camera.rtsp_url and self.camera.rtsp_url.startswith("file://"):
                capture = cv2.VideoCapture(stream_url)
            else:
                capture = cv2.VideoCapture(stream_url, cv2.CAP_FFMPEG)
                capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            
        if not capture.isOpened():
            LOGGER.error(f"Failed to open capture for {self.camera.id} from {stream_url}")
            self._update_status(
                stream_connected=False,
                last_error="Không mở được luồng RTSP AI; sẽ tự kết nối lại.",
            )
            capture.release()
            return

        self._update_status(stream_connected=True, last_error=None)
        interval = 1.0 / self.settings.ai_fps
        next_inference = time.monotonic()
        failed_reads = 0
        video_start_time = time.monotonic()
        
        # Motion detection initialization
        motion_detector = cv2.createBackgroundSubtractorMOG2(history=50, varThreshold=30, detectShadows=False)
        
        try:
            while not self._stop_event.is_set() and self._enabled:
                now = time.monotonic()
                is_file = self.camera.rtsp_url.startswith("file://")
                
                if now < next_inference:
                    if is_file:
                        time.sleep(next_inference - now)
                        now = time.monotonic()
                    else:
                        # Flush the buffer for live streams to prevent lag
                        capture.grab()
                        self.drops_counter.tick()
                        time.sleep(0.01)
                        continue
                
                if is_file:
                    elapsed = now - video_start_time
                    target_msec = elapsed * 1000.0
                    total_frames = capture.get(cv2.CAP_PROP_FRAME_COUNT)
                    fps = capture.get(cv2.CAP_PROP_FPS)
                    if fps > 0 and total_frames > 0:
                        duration_msec = (total_frames / fps) * 1000.0
                        if target_msec > duration_msec:
                            video_start_time = now
                            target_msec = 0.0
                        capture.set(cv2.CAP_PROP_POS_MSEC, target_msec)
                
                ok, frame = capture.read()
                if not ok or frame is None:
                    if is_file:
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
                self.stream_fps_counter.tick()
                failed_reads = 0

                next_inference = now + interval
                try:
                    # 1. Downscale
                    height, width = frame.shape[:2]
                    if width > self.settings.ai_max_frame_width:
                        scale = self.settings.ai_max_frame_width / width
                        frame = cv2.resize(frame, (self.settings.ai_max_frame_width, int(height * scale)))
                        height, width = frame.shape[:2]
                    
                    # 2. ROI Cropping (discard top portion)
                    roi_y = int(height * self.settings.ai_roi_y_min_ratio)
                    if roi_y > 0:
                        roi_frame = frame[roi_y:, :]
                    else:
                        roi_frame = frame
                        
                    # 3. Motion Detection & Cropping
                    fg_mask = motion_detector.apply(roi_frame)
                    
                    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
                    fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel)
                    fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, kernel)
                    
                    contours, _ = cv2.findContours(fg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    
                    bboxes = []
                    for c in contours:
                        if cv2.contourArea(c) > 2000:
                            bboxes.append(cv2.boundingRect(c))
                            
                    if not bboxes:
                        status = self.status()
                        self._update_status(
                            frames_processed=status["frames_processed"] + 1,
                            last_frame_at=utc_now()
                        )
                        self.ai_fps_counter.tick()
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
                            
                    frame_h, frame_w = roi_frame.shape[:2]
                    
                    padding = 5
                    for mb in merged_bboxes:
                        mx1, my1, mx2, my2 = mb
                        
                        cx1 = max(0, mx1 - padding)
                        cy1 = max(0, my1 - padding)
                        cx2 = min(frame_w, mx2 + padding)
                        cy2 = min(frame_h, my2 + padding)
                        
                        crop = np.ascontiguousarray(roi_frame[cy1:cy2, cx1:cx2])
                        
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
                        
                        EventProcessor._write_jpeg(full_path, frame, quality=85)
                        EventProcessor._write_jpeg(roi_path, crop, quality=90)
                        
                        item = {
                            "id": item_id,
                            "queued_at": utc_now(),
                            "full_frame_path": str(full_path),
                            "roi_frame_path": str(roi_path),
                            "json_path": str(json_path),
                            "roi_x_offset": int(cx1),
                            "roi_y_offset": int(roi_y + cy1),
                            "thumbnail": thumb_b64
                        }
                        try:
                            with open(json_path, "w", encoding="utf-8") as f:
                                json.dump(item, f)
                            self._queue.put_nowait(item)
                        except queue.Full:
                            self.drops_counter.tick()
                    
                    status = self.status()
                    self._update_status(
                        frames_processed=status["frames_processed"] + 1,
                        last_frame_at=utc_now(),
                        last_error=None,
                    )
                except Exception as exc:  # keep the stream worker self-healing
                    LOGGER.exception("Recognition failed")
                    self._update_status(last_error=f"{type(exc).__name__}: {exc}")
                    next_inference = time.monotonic() + 15
        finally:
            capture.release()
            self._update_status(stream_connected=False)
