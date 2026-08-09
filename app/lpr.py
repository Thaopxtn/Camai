from __future__ import annotations

import logging
import statistics
import threading
import time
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
    DETECTOR_MODEL = "yolo-v9-t-384-license-plate-end2end"
    OCR_MODEL = "cct-s-v2-global-model"
    LIBRARY_VERSION = "fast-alpr-0.4.0"

    """Lazy, thread-safe adapter around FastALPR."""

    def __init__(
        self,
        detector_threshold: float = 0.35,
        cpu_threads: int = 2,
        device: str = "auto",
        vietnam_only: bool = True,
    ) -> None:
        if device not in {"auto", "cpu", "cuda"}:
            raise ValueError("device must be auto, cpu, or cuda")
        self.detector_threshold = detector_threshold
        self.cpu_threads = cpu_threads
        self.device = device
        self.vietnam_only = vietnam_only
        self._model: Any | None = None
        self._lock = threading.Lock()
        self._predict_condition = threading.Condition()
        self._next_ticket = 0
        self._serving_ticket = 0
        self._thread_stats = threading.local()
        self._thread_seen = threading.local()
        self.provider = "uninitialized"
        self.last_error: str | None = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    def _create_session_options(self):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = self.cpu_threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        return options

    def _provider_config(self) -> tuple[list[str], str]:
        import onnxruntime as ort

        available = set(ort.get_available_providers())
        wants_cuda = self.device in {"auto", "cuda"}
        if wants_cuda and "CUDAExecutionProvider" in available:
            preload = getattr(ort, "preload_dlls", None)
            if preload is not None:
                try:
                    preload(directory="")
                except Exception:
                    LOGGER.warning(
                        "CUDA libraries could not be preloaded; session creation will verify them"
                    )
            return ["CUDAExecutionProvider", "CPUExecutionProvider"], "cuda"
        if self.device == "cuda":
            raise RuntimeError("CUDAExecutionProvider is not available")
        return ["CPUExecutionProvider"], "cpu"

    def _build_model(
        self,
        providers: list[str],
        ocr_device: str,
    ) -> Any:
        from fast_alpr import ALPR

        return ALPR(
            detector_model=self.DETECTOR_MODEL,
            detector_conf_thresh=self.detector_threshold,
            detector_providers=providers,
            detector_sess_options=self._create_session_options(),
            ocr_model=self.OCR_MODEL,
            ocr_device=ocr_device,
            ocr_providers=providers,
            ocr_sess_options=self._create_session_options(),
        )

    @property
    def model_version(self) -> str:
        return (
            f"{self.LIBRARY_VERSION}:{self.DETECTOR_MODEL}+{self.OCR_MODEL};"
            f"provider={self.provider}"
        )

    def last_call_stats(self) -> dict[str, float]:
        return dict(
            getattr(
                self._thread_stats,
                "value",
                {"wait_ms": 0.0, "inference_ms": 0.0},
            )
        )

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                try:
                    providers, ocr_device = self._provider_config()
                    try:
                        self._model = self._build_model(providers, ocr_device)
                    except Exception:
                        if self.device != "auto" or ocr_device != "cuda":
                            raise
                        LOGGER.warning(
                            "CUDA model initialization failed; falling back to CPU",
                            exc_info=True,
                        )
                        providers = ["CPUExecutionProvider"]
                        ocr_device = "cpu"
                        self._model = self._build_model(providers, ocr_device)

                    self.provider = providers[0]
                    self.last_error = None
                    LOGGER.info("FastALPR model loaded with %s", self.provider)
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
        request_started = time.perf_counter()
        with self._predict_condition:
            ticket = self._next_ticket
            self._next_ticket += 1
            self._predict_condition.wait_for(
                lambda: ticket == self._serving_ticket
            )
        inference_started = time.perf_counter()
        try:
            results = model.predict(frame_bgr)
        finally:
            inference_finished = time.perf_counter()
            self._thread_stats.value = {
                "wait_ms": (inference_started - request_started) * 1000.0,
                "inference_ms": (inference_finished - inference_started) * 1000.0,
            }
            with self._predict_condition:
                self._serving_ticket += 1
                self._predict_condition.notify_all()

        predictions: list[PlatePrediction] = []
        # Hộp biển ĐÃ NHÌN THẤY nhưng không ra được chuỗi hợp lệ. Trước đây bị
        # vứt hoàn toàn, nhưng nó trả lời được một câu quan trọng: ảnh cắt này
        # CÓ biển số hay không. Camera đặt chéo nên ảnh xe to nhất thường lại
        # là ảnh không nhìn thấy biển; muốn chọn ảnh xem trước tử tế thì phải
        # biết khung nào có biển, chứ không phải khung nào xe to.
        seen_boxes: list[tuple[int, int, int, int]] = []

        def _ghi_hop(detection: Any) -> None:
            if detection is None or detection.bounding_box is None:
                return
            b = detection.bounding_box
            seen_boxes.append((int(b.x1), int(b.y1), int(b.x2), int(b.y2)))

        for result in results:
            ocr = result.ocr
            if ocr is None or not ocr.text:
                _ghi_hop(result.detection)
                continue

            raw_confidence = ocr.confidence
            if isinstance(raw_confidence, list):
                ocr_confidence = (
                    float(statistics.mean(raw_confidence)) if raw_confidence else 0.0
                )
            else:
                ocr_confidence = float(raw_confidence or 0.0)

            plate = normalize_plate(ocr.text)
            if not is_plausible_plate(plate, vietnam_only=self.vietnam_only):
                # Trước đây loại bỏ HOÀN TOÀN im lặng, nên không có cách nào
                # biết bộ lọc đang ăn biển thật hay ăn rác. Ghi lại để còn đo
                # được; DEBUG nên bình thường không ra log.
                LOGGER.debug("LOAI_BO_DINH_DANG %s", plate or "<rong>")
                _ghi_hop(result.detection)
                continue

            detection = result.detection
            if detection is None or detection.bounding_box is None:
                continue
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
        self._thread_seen.value = seen_boxes
        return predictions

    def last_seen_plate_boxes(self) -> list[tuple[int, int, int, int]]:
        """Hộp biển nhìn thấy ở lần predict gần nhất TRÊN CHÍNH LUỒNG NÀY.

        Chỉ gồm những hộp KHÔNG ra được chuỗi hợp lệ — hộp đọc được đã nằm
        trong giá trị trả về của predict(). Cùng kiểu cục-bộ-theo-luồng như
        last_call_stats(), nên phải đọc ngay sau predict() trên cùng luồng.
        """
        return list(getattr(self._thread_seen, "value", []))

