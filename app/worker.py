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
from .lpr import LprEngine, PlatePrediction, YoloTrackerEngine


LOGGER = logging.getLogger(__name__)

LATEST_TRACKING_DATA: dict[str, dict[str, Any]] = {}
_CAPTURE_LOCK = threading.Lock()

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

class EventProcessor:
    def __init__(self, settings: Settings, database: EventDatabase, engine: LprEngine) -> None:
        self.settings = settings
        self.database = database
        self.engine = engine
        self._recently_committed: dict[str, float] = {}
        self._lock = threading.Lock()
        self.events_dir = Path(settings.data_dir) / "events"
        self.events_dir.mkdir(parents=True, exist_ok=True)

    def process_best_crop(
        self,
        best_crop: np.ndarray,
        camera_name: str,
        camera_location: str,
        full_frame: np.ndarray,
        box: tuple[int, int, int, int]
    ) -> list[dict[str, Any]]:
        # Run OCR on the best crop
        predictions = self.engine.predict(best_crop)
        
        committed_events = []
        for p in predictions:
            if p.ocr_confidence < self.settings.ai_min_ocr_confidence:
                continue
                
            plate = p.plate
            key = f"{plate}_{camera_name}"
            
            with self._lock:
                now = time.monotonic()
                if key in self._recently_committed and now - self._recently_committed[key] < self.settings.ai_event_cooldown_seconds:
                    continue
                self._recently_committed[key] = now
                
            event_id_str = uuid.uuid4().hex[:12]
            full_path = self.events_dir / f"{event_id_str}_full.jpg"
            roi_path = self.events_dir / f"{event_id_str}_roi.jpg"
            
            self._write_jpeg(full_path, full_frame, quality=85)
            self._write_jpeg(roi_path, best_crop, quality=90)
                
            # Create event record
            record = EventRecord(
                plate=p.plate,
                display_plate=p.display_plate or p.plate,
                ocr_confidence=p.ocr_confidence,
                detection_confidence=1.0,
                captured_at=utc_now(),
                camera=camera_name,
                location=camera_location,
                vehicle_type="Unknown",
                image_path=str(full_path.relative_to(self.settings.data_dir)),
                plate_image_path=str(roi_path.relative_to(self.settings.data_dir))
            )
            event_id = self.database.insert(record)
            committed_events.append({"id": event_id, **asdict(record)})
            
        return committed_events

    @staticmethod
    def _write_jpeg(path: Path, image: np.ndarray, *, quality: int) -> None:
        if image.size == 0:
            return
        ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if ok:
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
    def __init__(self, settings: Settings, processor: EventProcessor, camera: CameraRecord) -> None:
        self.settings = settings
        self.processor = processor
        self.camera = camera
        self._stop_event = threading.Event()
        self._enabled = settings.ai_enabled
        self._producer_thread: threading.Thread | None = None
        self._consumer_thread: threading.Thread | None = None
        
        self._queue_dir = Path(settings.data_dir) / "queue" / self.camera.id
        self._queue_dir.mkdir(parents=True, exist_ok=True)
        self._queue = queue.Queue(maxsize=0)
        self._recent_items = collections.deque(maxlen=10)
        
        # Resume queue
        try:
            existing = []
            for file in os.listdir(self._queue_dir):
                if file.endswith(".json"):
                    try:
                        with open(self._queue_dir / file, "r", encoding="utf-8") as f:
                            existing.append(json.load(f))
                    except Exception: pass
            existing.sort(key=lambda x: x.get("queued_at", 0))
            for item in existing: self._queue.put_nowait(item)
        except Exception: pass
        
        self.ai_fps_counter = FPSCounter(2.0)
        self.stream_fps_counter = FPSCounter(2.0)
        self.drops_counter = FPSCounter(2.0)
        self._processing_item = None
        self._status_lock = threading.RLock()
        self._status: dict[str, Any] = {
            "running": False, "enabled": self._enabled, "stream_connected": False,
            "frames_processed": 0, "events_created": 0, "ai_latency_ms": 0.0,
            "last_frame_at": None, "last_event_at": None, "last_error": None, "queue_size": 0,
        }

    def start(self) -> None:
        if self._producer_thread and self._producer_thread.is_alive(): return
        self._stop_event.clear()
        
        # Flush queue
        while not self._queue.empty():
            try: self._queue.get_nowait()
            except queue.Empty: break
            
        self._update_status(running=True, enabled=True)
        self._consumer_thread = threading.Thread(target=self._run_consumer, name=f"consumer-{self.camera.id}", daemon=True)
        self._producer_thread = threading.Thread(target=self._run_producer, name=f"producer-{self.camera.id}", daemon=True)
        self._consumer_thread.start()
        self._producer_thread.start()

    def stop(self) -> None:
        self._enabled = False
        self._update_status(running=False, enabled=False)
        self._stop_event.set()
        if self._producer_thread: self._producer_thread.join(timeout=2.0)
        if self._consumer_thread: self._consumer_thread.join(timeout=2.0)

    def status(self) -> dict[str, Any]:
        with self._status_lock:
            st = self._status.copy()
            st["queue_size"] = self._queue.qsize()
            st["recent_items"] = list(self._recent_items)
            st["processing_item"] = self._processing_item
            return st

    def get_queue_snapshot(self) -> list[dict[str, Any]]:
        snapshot = []
        if self._processing_item:
            safe_item = self._processing_item.copy()
            safe_item.pop("best_crop", None)
            safe_item.pop("full_frame", None)
            snapshot.append(safe_item)
            
        for item in self._recent_items:
            safe_item = item.copy()
            safe_item.pop("best_crop", None)
            safe_item.pop("full_frame", None)
            snapshot.append(safe_item)
            
        return snapshot

    def _update_status(self, **values: Any) -> None:
        with self._status_lock:
            self._status.update(values)

    def _run_consumer(self) -> None:
        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue

            with self._status_lock:
                item["status"] = "Đang OCR..."
                self._processing_item = item
                
            try:
                # Generate thumbnail for UI before OCR
                crop = item["best_crop"]
                if crop is not None and crop.shape[0] > 0 and crop.shape[1] > 0:
                    crop_h, crop_w = crop.shape[:2]
                    thumb_h = 160
                    thumb_w = int(thumb_h * (crop_w / max(1, crop_h)))
                    thumb = cv2.resize(crop, (thumb_w, thumb_h))
                    ok, encoded = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 65])
                    item["thumbnail"] = base64.b64encode(encoded.tobytes()).decode("ascii") if ok else ""
                else:
                    item["thumbnail"] = ""

                t0 = time.perf_counter()
                events = self.processor.process_best_crop(
                    item["best_crop"], self.camera.name, self.camera.location, item["full_frame"], tuple(item.get("box", (0,0,0,0)))
                )
                t1 = time.perf_counter()
                
                # Cleanup heavy arrays so they don't consume memory in recent_items
                item.pop("best_crop", None)
                item.pop("full_frame", None)
                
                with self._status_lock:
                    item["status"] = f"Hoàn thành ({int((t1-t0)*1000)}ms)"
                    self._status["ai_latency_ms"] = (t1 - t0) * 1000
                    if events:
                        self._status["events_created"] += len(events)
                        self._status["last_event_at"] = utc_now()
                        
                if events:
                    item["events"] = events
                    self._recent_items.appendleft(item)
                    
            except Exception as e:
                with self._status_lock:
                    item["status"] = f"Lỗi: {e}"
                LOGGER.exception("Consumer OCR failed")
            finally:
                self._queue.task_done()
                with self._status_lock:
                    self._processing_item = None

    def _run_producer(self) -> None:
        while not self._stop_event.is_set() and self._enabled:
            try:
                self._capture_session()
            except Exception as exc:
                LOGGER.exception("Capture session failed")
                self._update_status(stream_connected=False, last_error=f"{type(exc).__name__}: {exc}")
            time.sleep(self.settings.ai_reconnect_seconds)

    def _capture_session(self) -> None:
        stream_url = self.camera.rtsp_url[7:] if self.camera.rtsp_url and self.camera.rtsp_url.startswith("file://") else f"{self.settings.go2rtc_url}/api/stream.mp4?src={self.camera.id}"
        
        with _CAPTURE_LOCK:
            capture = cv2.VideoCapture(stream_url) if stream_url.startswith("/") else cv2.VideoCapture(stream_url, cv2.CAP_FFMPEG)
            if not stream_url.startswith("/"):
                capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            
        if not capture.isOpened():
            self._update_status(stream_connected=False, last_error="Không mở được luồng")
            capture.release()
            return

        self._update_status(stream_connected=True, last_error=None)
        
        yolo_tracker = YoloTrackerEngine(self.settings.ai_yolo_model)
        track_history = {}  # tid -> dict
        
        interval = 1.0 / self.settings.ai_fps
        next_inference = time.monotonic()
        failed_reads = 0
        
        try:
            while not self._stop_event.is_set() and self._enabled:
                now = time.monotonic()
                is_file = self.camera.rtsp_url.startswith("file://")
                
                if now < next_inference:
                    if is_file:
                        time.sleep(next_inference - now)
                        now = time.monotonic()
                    else:
                        capture.grab()
                        self.drops_counter.tick()
                        time.sleep(0.01)
                        continue
                
                ok, frame = capture.read()
                if not ok or frame is None:
                    if is_file:
                        capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        continue
                    failed_reads += 1
                    if failed_reads >= 10: break
                    time.sleep(0.05)
                    continue
                    
                self.stream_fps_counter.tick()
                failed_reads = 0
                next_inference = now + interval
                
                # Resize to max width if needed
                h, w = frame.shape[:2]
                if w > self.settings.ai_max_frame_width:
                    scale = self.settings.ai_max_frame_width / w
                    frame = cv2.resize(frame, (self.settings.ai_max_frame_width, int(h * scale)))
                    h, w = frame.shape[:2]
                
                results = yolo_tracker.track(frame)
                
                current_track_ids = set()
                objects_for_ui = []
                
                if results and len(results) > 0 and results[0].boxes:
                    boxes = results[0].boxes.xyxy.cpu().numpy()
                    classes = results[0].boxes.cls.cpu().numpy() if results[0].boxes.cls is not None else []
                    track_ids = results[0].boxes.id.cpu().numpy() if results[0].boxes.id is not None else []
                    
                    for box_idx, (box, tid) in enumerate(zip(boxes, track_ids)):
                        tid = int(tid)
                        
                        # Filter classes if using COCO model
                        if len(results[0].names) > 20:
                            if int(classes[box_idx]) not in (2, 3, 5, 7):
                                continue
                                
                        current_track_ids.add(tid)
                        
                        x1, y1, x2, y2 = map(int, box)
                        
                        objects_for_ui.append({"box": (x1, y1, x2, y2), "label": f"ID: {tid}", "score": 1.0})
                        
                        crop = frame[y1:y2, x1:x2]
                        if crop.shape[0] < 20 or crop.shape[1] < 20: continue
                        
                        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                        sharpness = cv2.Laplacian(gray, cv2.CV_64F).var()
                        
                        if tid not in track_history:
                            track_history[tid] = {
                                "crop": crop.copy(), "sharpness": sharpness, 
                                "first_seen": now, "last_seen": now,
                                "box": (x1, y1, x2, y2), "full_frame": frame.copy(),
                                "ocr_done": False
                            }
                        elif sharpness > track_history[tid]["sharpness"]:
                            track_history[tid]["crop"] = crop.copy()
                            track_history[tid]["sharpness"] = sharpness
                            track_history[tid]["last_seen"] = now
                            track_history[tid]["box"] = (x1, y1, x2, y2)
                            track_history[tid]["full_frame"] = frame.copy()
                        else:
                            track_history[tid]["last_seen"] = now
                            track_history[tid]["box"] = (x1, y1, x2, y2)
                            
                # Push Tracks that are ready for OCR
                lost_tracks = []
                for tid, data in list(track_history.items()):
                    is_lost = now - data["last_seen"] > 0.5
                    is_mature = now - data["first_seen"] > 1.0
                    
                    if (is_mature or is_lost) and not data["ocr_done"]:
                        if data["sharpness"] > 0: # Ensure we have a valid crop
                            item = {
                                "id": str(uuid.uuid4()),
                                "camera": self.camera.id,
                                "camera_name": self.camera.name,
                                "queued_at": time.time(),
                                "status": "Chờ xử lý",
                                "best_crop": data["crop"],
                                "full_frame": data["full_frame"],
                                "box": data["box"],
                                "track_id": tid,
                            }
                            self._queue.put(item)
                            self._recent_items.appendleft(item)
                        data["ocr_done"] = True
                        
                    if is_lost:
                        lost_tracks.append(tid)
                        
                for tid in lost_tracks:
                    track_history.pop(tid, None)
                    
                self.ai_fps_counter.tick()
                
                # Update realtime tracking
                LATEST_TRACKING_DATA[self.camera.id] = {
                    "ts": time.time(), "width": w, "height": h,
                    "fps": { "ai": round(self.ai_fps_counter.get_fps(), 1), "cam": round(self.stream_fps_counter.get_fps(), 1), "drops": round(self.drops_counter.get_fps(), 1) },
                    "objects": objects_for_ui
                }
                
                status = self.status()
                self._update_status(frames_processed=status["frames_processed"] + 1, last_frame_at=utc_now(), last_error=None)
                
        finally:
            capture.release()
            self._update_status(stream_connected=False)
