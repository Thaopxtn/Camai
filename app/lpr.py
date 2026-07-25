from __future__ import annotations

import logging
import statistics
import threading
from dataclasses import dataclass
from typing import Any

import numpy as np

from .plates import display_plate, is_plausible_plate, normalize_plate


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PlatePrediction:
    plate: str
    display_plate: str
    ocr_confidence: float
    detection_confidence: float
    box: tuple[int, int, int, int]
    region: str | None


class LprEngine:
    """Lazy, thread-safe adapter around FastALPR."""

    def __init__(self, detector_threshold: float) -> None:
        self.detector_threshold = detector_threshold
        self._model: Any | None = None
        self._lock = threading.Lock()
        self._predict_lock = threading.Lock()
        self.last_error: str | None = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                try:
                    import os
                    import ctypes
                    cudnn_dir = "/usr/local/lib/python3.12/dist-packages/nvidia/cudnn/lib"
                    cublas_dir = "/usr/local/lib/python3.12/dist-packages/nvidia/cublas/lib"
                    if os.path.exists(cudnn_dir):
                        os.environ["LD_LIBRARY_PATH"] = f"{cudnn_dir}:{cublas_dir}:" + os.environ.get("LD_LIBRARY_PATH", "")

                    for cudnn_path in [
                        f"{cudnn_dir}/libcudnn.so.9",
                        f"{cublas_dir}/libcublas.so.12",
                    ]:
                        try:
                            ctypes.cdll.LoadLibrary(cudnn_path)
                        except Exception:
                            pass

                    from fast_alpr import ALPR
                    import sys
                    
                    print("DEBUG: About to instantiate ALPR...", file=sys.stderr)
                    sys.stderr.flush()
                    
                    self._model = ALPR(
                        detector_model="yolo-v9-t-384-license-plate-end2end",
                        detector_conf_thresh=self.detector_threshold,
                        detector_providers=["CPUExecutionProvider"],
                        ocr_model="cct-s-v2-global-model",
                        ocr_device="cpu",
                        ocr_providers=["CPUExecutionProvider"],
                    )
                    
                    print("DEBUG: ALPR instantiated successfully!", file=sys.stderr)
                    sys.stderr.flush()
                    # Note: fast_alpr automatically uses the same device for detector if supported
                    self.last_error = None
                    LOGGER.info("FastALPR model loaded")
                except Exception as exc:  # model download/backend failures need status visibility
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    raise
        return self._model

    def predict(self, frame_bgr: np.ndarray) -> list[PlatePrediction]:
        if frame_bgr is None:
            return []
        if frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3:
            raise ValueError("Expected a BGR image with shape (height, width, 3)")
            
        frame_bgr = np.ascontiguousarray(frame_bgr)
        if frame_bgr.shape[0] == 0 or frame_bgr.shape[1] == 0:
            return []

        model = self._get_model()
        acquired = self._predict_lock.acquire(blocking=False)
        if not acquired:
            return []
        try:
            results = model.predict(frame_bgr)
        finally:
            self._predict_lock.release()
        predictions: list[PlatePrediction] = []
        for result in results:
            ocr = result.ocr
            if ocr is None or not ocr.text:
                continue

            raw_confidence = ocr.confidence
            if isinstance(raw_confidence, list):
                ocr_confidence = (
                    float(statistics.mean(raw_confidence)) if raw_confidence else 0.0
                )
            else:
                ocr_confidence = float(raw_confidence or 0.0)

            plate = normalize_plate(ocr.text)
            if not is_plausible_plate(plate):
                continue

            detection = result.detection
            bbox = detection.bounding_box
            detection_confidence = float(
                getattr(detection, "confidence", getattr(detection, "score", 0.0))
            )
            predictions.append(
                PlatePrediction(
                    plate=plate,
                    display_plate=display_plate(plate),
                    ocr_confidence=ocr_confidence,
                    detection_confidence=detection_confidence,
                    box=(int(bbox.x1), int(bbox.y1), int(bbox.x2), int(bbox.y2)),
                    region=getattr(ocr, "region", None),
                )
            )
        return predictions

class YoloTrackerEngine:
    def __init__(self, model_path: str):
        self.model_path = model_path
        self._model = None
        self._lock = threading.Lock()

    def track(self, frame: np.ndarray):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from ultralytics import YOLO
                    self._model = YOLO(self.model_path)
        results = self._model.track(frame, persist=True, tracker="bytetrack.yaml", verbose=False)
        return results

