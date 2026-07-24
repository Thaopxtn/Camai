from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


VEHICLE_CLASSES = {"person", "bicycle", "car", "motorcycle", "bus", "truck"}


@dataclass(slots=True)
class Detection:
    box: tuple[int, int, int, int]
    confidence: float
    label: str
    track_id: str = ""


class UltralyticsDetector:
    def __init__(self, model_path: str, device: str, confidence: float, iou: float, tracker: str = "botsort") -> None:
        from ultralytics import YOLO

        self.model = YOLO(model_path)
        self.device = device
        self.confidence = confidence
        self.iou = iou
        self.tracker = tracker
        self._deep_sort = None

    def detect(self, frame_bgr: np.ndarray, tracked: bool = False) -> list[Detection]:
        kwargs = dict(source=frame_bgr, conf=self.confidence, iou=self.iou, device=self.device, verbose=False)
        if tracked and self.tracker in {"botsort", "bytetrack"}:
            results = self.model.track(persist=True, tracker=f"{self.tracker}.yaml", **kwargs)
        else:
            results = self.model.predict(**kwargs)
        detections: list[Detection] = []
        for result in results:
            if result.boxes is None:
                continue
            names = result.names
            boxes = result.boxes.xyxy.cpu().numpy()
            scores = result.boxes.conf.cpu().numpy()
            classes = result.boxes.cls.cpu().numpy().astype(int)
            ids = result.boxes.id.cpu().numpy().astype(int) if result.boxes.id is not None else [None] * len(boxes)
            for box, score, class_id, track_id in zip(boxes, scores, classes, ids, strict=False):
                x1, y1, x2, y2 = (int(v) for v in box)
                detections.append(Detection((x1, y1, x2, y2), float(score), str(names[class_id]), str(track_id or "")))
        if tracked and self.tracker == "deepsort":
            if self._deep_sort is None:
                from deep_sort_realtime.deepsort_tracker import DeepSort
                use_half = self.device.lower() not in {"cpu", "intel:cpu"}
                self._deep_sort = DeepSort(max_age=30, n_init=2, embedder="mobilenet", half=use_half, bgr=True)
            raw = [
                ([item.box[0], item.box[1], item.box[2] - item.box[0], item.box[3] - item.box[1]], item.confidence, item.label)
                for item in detections
            ]
            tracks = self._deep_sort.update_tracks(raw, frame=frame_bgr)
            tracked_items: list[Detection] = []
            for track in tracks:
                if not track.is_confirmed():
                    continue
                left, top, right, bottom = (int(value) for value in track.to_ltrb())
                tracked_items.append(Detection(
                    box=(left, top, right, bottom),
                    confidence=float(track.det_conf or 0),
                    label=str(track.det_class or "unknown"),
                    track_id=str(track.track_id),
                ))
            return tracked_items
        return detections


class OcrEngine:
    def __init__(self, provider: str, threshold: float) -> None:
        self.provider = provider
        self.threshold = threshold
        self._engine = None

    def _load(self):
        if self._engine is not None:
            return
        if self.provider == "paddle":
            from paddleocr import PaddleOCR
            self._engine = PaddleOCR(
                ocr_version="PP-OCRv5",
                lang="en",
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )
        else:
            import easyocr
            self._engine = easyocr.Reader(["en"], gpu=False, verbose=False)

    def recognize(self, crop_bgr: np.ndarray) -> tuple[str, float]:
        self._load()
        if self.provider == "easyocr":
            values = self._engine.readtext(crop_bgr, detail=1, paragraph=False)
            texts = [(str(item[1]), float(item[2])) for item in values if len(item) >= 3]
        else:
            values = self._engine.predict(crop_bgr)
            texts: list[tuple[str, float]] = []
            for item in values:
                payload = getattr(item, "json", None)
                payload = payload if isinstance(payload, dict) else getattr(item, "res", {})
                payload = payload.get("res", payload) if isinstance(payload, dict) else {}
                rec_texts = payload.get("rec_texts", [])
                rec_scores = payload.get("rec_scores", [])
                texts.extend((str(text), float(score)) for text, score in zip(rec_texts, rec_scores, strict=False))
        accepted = [(text, score) for text, score in texts if score >= self.threshold]
        if not accepted:
            return "", 0.0
        return "".join(text for text, _ in accepted), sum(score for _, score in accepted) / len(accepted)


def optional_detector(path: str, **kwargs) -> UltralyticsDetector | None:
    if not path:
        return None
    local_formats = {".onnx", ".engine", ".xml", ".pt", ".torchscript"}
    if Path(path).suffix.lower() in local_formats and not Path(path).exists():
        return None
    return UltralyticsDetector(path, **kwargs)
