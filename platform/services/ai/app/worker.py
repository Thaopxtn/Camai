from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import httpx
import numpy as np

from .config import settings
from .engines import VEHICLE_CLASSES, OcrEngine, UltralyticsDetector, optional_detector
from .geometry import enhance_plate
from .plates import classify_plate
from .stream import LatestFrameReader


LOGGER = logging.getLogger("camai.ai.worker")


def clip_box(box: tuple[int, int, int, int], frame: np.ndarray) -> tuple[int, int, int, int]:
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = box
    return max(0, x1), max(0, y1), min(width, x2), min(height, y2)


class CameraWorker:
    def __init__(self, camera: dict, ai_config: dict) -> None:
        self.camera = camera
        self.ai_config = ai_config
        detector_args = dict(
            device=ai_config.get("device", settings.ai_device),
            confidence=ai_config.get("confidence", settings.ai_confidence),
            iou=ai_config.get("iou", settings.ai_iou),
            tracker=ai_config.get("tracker", settings.ai_tracker),
        )
        self.vehicle_detector = UltralyticsDetector(ai_config.get("model", settings.ai_model), **detector_args)
        self.plate_detector = optional_detector(ai_config.get("plate_model", settings.ai_plate_model), **detector_args)
        self.ocr = OcrEngine(ai_config.get("ocr_engine", settings.ai_ocr_engine), ai_config.get("ocr_threshold", settings.ai_ocr_threshold))
        self.last_seen: dict[str, float] = {}

    def _save_snapshots(self, frame: np.ndarray, plate_crop: np.ndarray, occurred: datetime) -> tuple[str, str]:
        folder = Path(occurred.strftime("%Y/%m/%d"))
        event_id = uuid.uuid4().hex
        scene_key = (folder / f"{event_id}_scene.jpg").as_posix()
        plate_key = (folder / f"{event_id}_plate.jpg").as_posix()
        destination = Path(settings.event_data_dir) / folder
        destination.mkdir(parents=True, exist_ok=True)
        scene_ok = cv2.imwrite(str(Path(settings.event_data_dir) / scene_key), frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
        plate_ok = cv2.imwrite(str(Path(settings.event_data_dir) / plate_key), plate_crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not scene_ok or not plate_ok:
            raise OSError("Unable to persist event snapshots")
        return scene_key, plate_key

    def _plate_candidates(self, frame: np.ndarray, vehicle_box: tuple[int, int, int, int]) -> list[np.ndarray]:
        x1, y1, x2, y2 = clip_box(vehicle_box, frame)
        vehicle = frame[y1:y2, x1:x2]
        if vehicle.size == 0:
            return []
        if self.plate_detector:
            candidates = []
            for plate in self.plate_detector.detect(vehicle):
                px1, py1, px2, py2 = clip_box(plate.box, vehicle)
                crop = vehicle[py1:py2, px1:px2]
                if crop.size:
                    candidates.append(crop)
            return candidates
        height = vehicle.shape[0]
        return [vehicle[int(height * 0.52):, :]]

    def analyze(self, frame: np.ndarray) -> list[dict]:
        events = []
        for detection in self.vehicle_detector.detect(frame, tracked=True):
            if detection.label not in VEHICLE_CLASSES or detection.label == "person":
                continue
            for plate_crop in self._plate_candidates(frame, detection.box):
                raw_text, ocr_score = self.ocr.recognize(enhance_plate(plate_crop))
                plate = classify_plate(raw_text)
                if not plate.valid or ocr_score < self.ai_config.get("ocr_threshold", settings.ai_ocr_threshold):
                    continue
                dedupe_key = f"{self.camera['id']}:{plate.text}"
                now = time.monotonic()
                if now - self.last_seen.get(dedupe_key, 0) < settings.event_cooldown_seconds:
                    continue
                self.last_seen[dedupe_key] = now
                occurred = datetime.now(timezone.utc)
                try:
                    scene_key, plate_key = self._save_snapshots(frame, plate_crop, occurred)
                except OSError:
                    LOGGER.exception("Snapshot persistence failed", extra={"camera_id": self.camera["id"]})
                    scene_key, plate_key = "", ""
                events.append({
                    "camera_id": self.camera["id"],
                    "event_type": "license_plate",
                    "occurred_at": occurred.isoformat(),
                    "track_id": detection.track_id,
                    "vehicle_type": "motorbike" if detection.label == "motorcycle" else detection.label,
                    "vehicle_color": "unknown",
                    "plate_text": plate.text,
                    "raw_plate_text": raw_text,
                    "plate_type": plate.plate_type,
                    "province_name": plate.province_name,
                    "plate_color": "unknown",
                    "detection_confidence": detection.confidence,
                    "ocr_score": ocr_score,
                    "bbox": list(detection.box),
                    "snapshot_storage_key": scene_key,
                    "plate_snapshot_storage_key": plate_key,
                    "playback_start_at": (occurred - timedelta(seconds=5)).isoformat(),
                    "playback_end_at": (occurred + timedelta(seconds=15)).isoformat(),
                })
        return events

    def run(self) -> None:
        stream_url = f"{settings.go2rtc_rtsp_base}/{self.camera['stream_key']}"
        reader = LatestFrameReader(stream_url).start()
        interval = 1.0 / settings.ai_fps
        client = httpx.Client(
            base_url=settings.camai_api_url,
            headers={"X-CamAI-Token": settings.internal_ai_token},
            timeout=10,
        )
        try:
            while True:
                started = time.monotonic()
                frame = reader.read(timeout=5)
                if frame is None:
                    continue
                try:
                    for event in self.analyze(frame):
                        response = client.post("/ingest/events", json=event)
                        response.raise_for_status()
                except Exception:
                    LOGGER.exception("Camera inference failed", extra={"camera_id": self.camera["id"]})
                remaining = interval - (time.monotonic() - started)
                if remaining > 0:
                    time.sleep(remaining)
        finally:
            client.close()
            reader.close()
