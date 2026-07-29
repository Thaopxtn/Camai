from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VehicleDetection:
    box: tuple[int, int, int, int]
    class_id: int
    category: str
    score: float


class VehicleDetector:
    """YOLOX-S vehicle detector backed by ONNX Runtime."""

    INPUT_SIZE = (640, 640)
    MODEL_VERSION = "yolox-s-0.1.1rc0-coco"
    VEHICLE_CLASSES = {
        1: "Xe đạp",
        2: "Ô tô",
        3: "Xe máy",
        5: "Xe buýt",
        7: "Xe tải",
    }

    def __init__(
        self,
        model_path: Path,
        *,
        confidence_threshold: float = 0.25,
        nms_threshold: float = 0.45,
        cpu_threads: int = 2,
        device: str = "auto",
    ) -> None:
        if not 0.0 <= confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be between 0 and 1")
        if not 0.0 <= nms_threshold <= 1.0:
            raise ValueError("nms_threshold must be between 0 and 1")
        if device not in {"auto", "cpu", "cuda"}:
            raise ValueError("device must be auto, cpu, or cuda")

        self.model_path = Path(model_path)
        self.confidence_threshold = confidence_threshold
        self.nms_threshold = nms_threshold
        self.cpu_threads = cpu_threads
        self.device = device
        self.provider = "uninitialized"
        self.last_error: str | None = None
        self._session: Any | None = None
        self._session_lock = threading.Lock()
        self._predict_condition = threading.Condition()
        self._next_ticket = 0
        self._serving_ticket = 0
        self._thread_stats = threading.local()

    @property
    def ready(self) -> bool:
        return self._session is not None

    @property
    def model_version(self) -> str:
        return f"{self.MODEL_VERSION};provider={self.provider}"

    def last_call_stats(self) -> dict[str, float]:
        return dict(
            getattr(
                self._thread_stats,
                "value",
                {"wait_ms": 0.0, "inference_ms": 0.0},
            )
        )

    def _create_session_options(self, ort: Any) -> Any:
        options = ort.SessionOptions()
        options.intra_op_num_threads = self.cpu_threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        return options

    def _provider_config(self, ort: Any) -> list[str]:
        available = set(ort.get_available_providers())
        if self.device in {"auto", "cuda"} and "CUDAExecutionProvider" in available:
            preload = getattr(ort, "preload_dlls", None)
            if preload is not None:
                try:
                    preload(directory="")
                except Exception as exc:
                    LOGGER.warning(
                        "Could not preload ONNX Runtime CUDA DLLs; session fallback will decide provider: %s",
                        exc,
                    )
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        if self.device == "cuda":
            raise RuntimeError("CUDAExecutionProvider is not available")
        return ["CPUExecutionProvider"]

    def _build_session(self, providers: list[str], ort: Any) -> Any:
        return ort.InferenceSession(
            str(self.model_path),
            sess_options=self._create_session_options(ort),
            providers=providers,
        )

    def _get_session(self) -> Any:
        if self._session is not None:
            return self._session
        with self._session_lock:
            if self._session is not None:
                return self._session
            try:
                if not self.model_path.is_file():
                    raise FileNotFoundError(
                        f"Vehicle model not found: {self.model_path}"
                    )
                import onnxruntime as ort

                providers = self._provider_config(ort)
                try:
                    self._session = self._build_session(providers, ort)
                except Exception:
                    if self.device != "auto" or providers[0] != "CUDAExecutionProvider":
                        raise
                    LOGGER.warning(
                        "CUDA vehicle model initialization failed; falling back to CPU",
                        exc_info=True,
                    )
                    providers = ["CPUExecutionProvider"]
                    self._session = self._build_session(providers, ort)

                active_providers = self._session.get_providers()
                self.provider = active_providers[0]
                self.last_error = None
                LOGGER.info("Vehicle detector loaded with %s", self.provider)
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                raise
        return self._session

    @classmethod
    def _preprocess(
        cls, frame_bgr: np.ndarray
    ) -> tuple[np.ndarray, float]:
        input_height, input_width = cls.INPUT_SIZE
        frame_height, frame_width = frame_bgr.shape[:2]
        ratio = min(
            input_height / frame_height,
            input_width / frame_width,
        )
        resized_width = max(1, int(frame_width * ratio))
        resized_height = max(1, int(frame_height * ratio))
        resized = cv2.resize(
            frame_bgr,
            (resized_width, resized_height),
            interpolation=cv2.INTER_LINEAR,
        )
        padded = np.full(
            (input_height, input_width, 3),
            114,
            dtype=np.uint8,
        )
        padded[:resized_height, :resized_width] = resized
        tensor = np.ascontiguousarray(
            padded.transpose(2, 0, 1),
            dtype=np.float32,
        )
        return tensor, ratio

    @classmethod
    def _decode_outputs(cls, outputs: np.ndarray) -> np.ndarray:
        input_height, input_width = cls.INPUT_SIZE
        grids: list[np.ndarray] = []
        expanded_strides: list[np.ndarray] = []
        for stride in (8, 16, 32):
            grid_height = input_height // stride
            grid_width = input_width // stride
            grid_x, grid_y = np.meshgrid(
                np.arange(grid_width),
                np.arange(grid_height),
            )
            grid = np.stack((grid_x, grid_y), axis=2).reshape(1, -1, 2)
            grids.append(grid)
            expanded_strides.append(
                np.full((*grid.shape[:2], 1), stride)
            )

        decoded = outputs.copy()
        grid = np.concatenate(grids, axis=1)
        strides = np.concatenate(expanded_strides, axis=1)
        decoded[..., :2] = (decoded[..., :2] + grid) * strides
        decoded[..., 2:4] = (
            np.exp(np.clip(decoded[..., 2:4], -20.0, 20.0)) * strides
        )
        return decoded

    @staticmethod
    def _nms(
        boxes: np.ndarray,
        scores: np.ndarray,
        threshold: float,
    ) -> list[int]:
        if boxes.size == 0:
            return []
        x1, y1, x2, y2 = boxes.T
        areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
        order = scores.argsort()[::-1]
        keep: list[int] = []

        while order.size:
            current = int(order[0])
            keep.append(current)
            if order.size == 1:
                break
            remaining = order[1:]
            overlap_x1 = np.maximum(x1[current], x1[remaining])
            overlap_y1 = np.maximum(y1[current], y1[remaining])
            overlap_x2 = np.minimum(x2[current], x2[remaining])
            overlap_y2 = np.minimum(y2[current], y2[remaining])
            overlap = (
                np.maximum(0.0, overlap_x2 - overlap_x1)
                * np.maximum(0.0, overlap_y2 - overlap_y1)
            )
            union = areas[current] + areas[remaining] - overlap
            iou = overlap / np.maximum(union, 1e-6)
            order = remaining[iou <= threshold]
        return keep

    def _to_detections(
        self,
        raw_output: np.ndarray,
        ratio: float,
        frame_width: int,
        frame_height: int,
    ) -> list[VehicleDetection]:
        prediction = self._decode_outputs(raw_output)[0]
        boxes = prediction[:, :4]
        vehicle_class_ids = np.array(
            sorted(self.VEHICLE_CLASSES),
            dtype=np.int64,
        )
        scores_by_class = (
            prediction[:, 4:5]
            * prediction[:, 5 + vehicle_class_ids]
        )
        best_vehicle_index = scores_by_class.argmax(axis=1)
        scores = scores_by_class[
            np.arange(scores_by_class.shape[0]),
            best_vehicle_index,
        ]
        selected = scores >= self.confidence_threshold
        if not np.any(selected):
            return []

        selected_boxes = boxes[selected]
        selected_scores = scores[selected]
        selected_classes = vehicle_class_ids[best_vehicle_index[selected]]

        boxes_xyxy = np.empty_like(selected_boxes)
        boxes_xyxy[:, 0] = selected_boxes[:, 0] - selected_boxes[:, 2] / 2.0
        boxes_xyxy[:, 1] = selected_boxes[:, 1] - selected_boxes[:, 3] / 2.0
        boxes_xyxy[:, 2] = selected_boxes[:, 0] + selected_boxes[:, 2] / 2.0
        boxes_xyxy[:, 3] = selected_boxes[:, 1] + selected_boxes[:, 3] / 2.0
        boxes_xyxy /= max(ratio, 1e-6)
        boxes_xyxy[:, [0, 2]] = np.clip(
            boxes_xyxy[:, [0, 2]], 0, frame_width
        )
        boxes_xyxy[:, [1, 3]] = np.clip(
            boxes_xyxy[:, [1, 3]], 0, frame_height
        )

        valid = (
            (boxes_xyxy[:, 2] - boxes_xyxy[:, 0] >= 4)
            & (boxes_xyxy[:, 3] - boxes_xyxy[:, 1] >= 4)
        )
        boxes_xyxy = boxes_xyxy[valid]
        selected_scores = selected_scores[valid]
        selected_classes = selected_classes[valid]
        keep = self._nms(
            boxes_xyxy,
            selected_scores,
            self.nms_threshold,
        )

        detections = [
            VehicleDetection(
                box=tuple(int(round(value)) for value in boxes_xyxy[index]),
                class_id=int(selected_classes[index]),
                category=self.VEHICLE_CLASSES[int(selected_classes[index])],
                score=float(selected_scores[index]),
            )
            for index in keep[:100]
        ]
        return detections

    def predict(self, frame_bgr: np.ndarray) -> list[VehicleDetection]:
        if frame_bgr is None:
            return []
        if frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3:
            raise ValueError("Expected a BGR image with shape (height, width, 3)")
        if frame_bgr.shape[0] == 0 or frame_bgr.shape[1] == 0:
            return []

        tensor, ratio = self._preprocess(
            np.ascontiguousarray(frame_bgr)
        )
        session = self._get_session()
        request_started = time.perf_counter()
        with self._predict_condition:
            ticket = self._next_ticket
            self._next_ticket += 1
            self._predict_condition.wait_for(
                lambda: ticket == self._serving_ticket
            )
        inference_started = time.perf_counter()
        try:
            raw_output = session.run(
                None,
                {session.get_inputs()[0].name: tensor[None]},
            )[0]
        finally:
            inference_finished = time.perf_counter()
            self._thread_stats.value = {
                "wait_ms": (inference_started - request_started) * 1000.0,
                "inference_ms": (inference_finished - inference_started)
                * 1000.0,
            }
            with self._predict_condition:
                self._serving_ticket += 1
                self._predict_condition.notify_all()

        return self._to_detections(
            raw_output,
            ratio,
            frame_bgr.shape[1],
            frame_bgr.shape[0],
        )


class UltralyticsVehicleDetector(VehicleDetector):
    """Ultralytics YOLO detector with serialized multi-camera inference."""

    MODEL_VERSION = "ultralytics-yolo26"

    def __init__(
        self,
        model_path: Path,
        *,
        confidence_threshold: float = 0.25,
        nms_threshold: float = 0.45,
        cpu_threads: int = 2,
        device: str = "auto",
        image_size: int = 960,
        max_detections: int = 300,
        half_precision: bool = True,
    ) -> None:
        super().__init__(
            model_path,
            confidence_threshold=confidence_threshold,
            nms_threshold=nms_threshold,
            cpu_threads=cpu_threads,
            device=device,
        )
        if image_size < 320 or image_size > 2560:
            raise ValueError("image_size must be between 320 and 2560")
        if max_detections < 1 or max_detections > 3000:
            raise ValueError("max_detections must be between 1 and 3000")
        self.image_size = image_size
        self.max_detections = max_detections
        self.half_precision = half_precision
        self._model: Any | None = None
        self._model_lock = threading.Lock()
        self._resolved_device: int | str = "cpu"
        self._ultralytics_version = "not-loaded"

    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def model_version(self) -> str:
        return (
            f"{self.MODEL_VERSION};package={self._ultralytics_version};"
            f"weights={self.model_path.name};provider={self.provider}"
        )

    def _select_device(self, torch_module: Any) -> int | str:
        cuda_available = bool(torch_module.cuda.is_available())
        if self.device == "cuda" and not cuda_available:
            raise RuntimeError("CUDA was requested but is not available to PyTorch")
        if self.device in {"auto", "cuda"} and cuda_available:
            return 0
        return "cpu"

    def _create_model(self) -> Any:
        import torch
        import ultralytics
        from ultralytics import YOLO

        self._resolved_device = self._select_device(torch)
        if self._resolved_device == "cpu":
            torch.set_num_threads(self.cpu_threads)
        else:
            torch.backends.cudnn.benchmark = True
        self._ultralytics_version = ultralytics.__version__
        return YOLO(str(self.model_path), task="detect")

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            try:
                self._model = self._create_model()
                device_label = (
                    "cuda:0" if self._resolved_device == 0 else "cpu"
                )
                self.provider = f"ultralytics:{device_label}"
                self.last_error = None
                LOGGER.info(
                    "Ultralytics vehicle detector %s loaded on %s",
                    self.model_path.name,
                    device_label,
                )
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                raise
        return self._model

    @staticmethod
    def _as_numpy(value: Any) -> np.ndarray:
        if hasattr(value, "detach"):
            value = value.detach()
        if hasattr(value, "cpu"):
            value = value.cpu()
        if hasattr(value, "numpy"):
            value = value.numpy()
        return np.asarray(value)

    def _to_ultralytics_detections(
        self,
        result: Any,
        frame_width: int,
        frame_height: int,
    ) -> list[VehicleDetection]:
        boxes = getattr(result, "boxes", None)
        if boxes is None or len(boxes) == 0:
            return []

        coordinates = self._as_numpy(boxes.xyxy).reshape(-1, 4)
        scores = self._as_numpy(boxes.conf).reshape(-1)
        class_ids = self._as_numpy(boxes.cls).astype(np.int64).reshape(-1)
        detections: list[VehicleDetection] = []
        for coordinates_row, score, class_id in zip(
            coordinates,
            scores,
            class_ids,
            strict=True,
        ):
            class_id_value = int(class_id)
            if class_id_value not in self.VEHICLE_CLASSES:
                continue
            x1, y1, x2, y2 = coordinates_row
            clipped = (
                max(0, min(frame_width, int(round(float(x1))))),
                max(0, min(frame_height, int(round(float(y1))))),
                max(0, min(frame_width, int(round(float(x2))))),
                max(0, min(frame_height, int(round(float(y2))))),
            )
            if clipped[2] - clipped[0] < 4 or clipped[3] - clipped[1] < 4:
                continue
            detections.append(
                VehicleDetection(
                    box=clipped,
                    class_id=class_id_value,
                    category=self.VEHICLE_CLASSES[class_id_value],
                    score=float(score),
                )
            )
        return detections[: self.max_detections]

    def _predict_ultralytics(
        self,
        model: Any,
        frame_bgr: np.ndarray,
    ) -> list[Any]:
        return model.predict(
            source=frame_bgr,
            device=self._resolved_device,
            imgsz=self.image_size,
            conf=self.confidence_threshold,
            iou=self.nms_threshold,
            classes=list(self.VEHICLE_CLASSES),
            max_det=self.max_detections,
            quantize=(
                16
                if self.half_precision and self._resolved_device != "cpu"
                else 32
            ),
            agnostic_nms=False,
            verbose=False,
        )

    def predict(self, frame_bgr: np.ndarray) -> list[VehicleDetection]:
        if frame_bgr is None:
            return []
        if frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3:
            raise ValueError("Expected a BGR image with shape (height, width, 3)")
        if frame_bgr.shape[0] == 0 or frame_bgr.shape[1] == 0:
            return []

        contiguous_frame = np.ascontiguousarray(frame_bgr)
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
            try:
                results = self._predict_ultralytics(model, contiguous_frame)
            except Exception:
                if self.device != "auto" or self._resolved_device == "cpu":
                    raise
                LOGGER.warning(
                    "Ultralytics CUDA inference failed; falling back to CPU",
                    exc_info=True,
                )
                self._resolved_device = "cpu"
                self.provider = "ultralytics:cpu-fallback"
                results = self._predict_ultralytics(model, contiguous_frame)
            self.last_error = None
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            inference_finished = time.perf_counter()
            self._thread_stats.value = {
                "wait_ms": (inference_started - request_started) * 1000.0,
                "inference_ms": (inference_finished - inference_started)
                * 1000.0,
            }
            with self._predict_condition:
                self._serving_ticket += 1
                self._predict_condition.notify_all()

        if not results:
            return []
        return self._to_ultralytics_detections(
            results[0],
            frame_bgr.shape[1],
            frame_bgr.shape[0],
        )


@dataclass(slots=True)
class _VehicleTrack:
    track_id: int
    box: np.ndarray
    velocity: np.ndarray
    score: float
    hits: int = 1
    missed: int = 0
    category_scores: dict[str, float] = field(default_factory=dict)

    @property
    def category(self) -> str:
        return max(
            self.category_scores,
            key=self.category_scores.get,
            default="Xe",
        )


class VehicleTracker:
    """Small online tracker using IoU, center distance and velocity."""

    def __init__(
        self,
        *,
        max_missed_frames: int = 3,
        max_center_distance_ratio: float = 0.15,
    ) -> None:
        if max_missed_frames < 0:
            raise ValueError("max_missed_frames must be non-negative")
        self.max_missed_frames = max_missed_frames
        self.max_center_distance_ratio = max_center_distance_ratio
        self._tracks: list[_VehicleTrack] = []
        self._next_track_id = 1

    @staticmethod
    def _center(box: np.ndarray) -> np.ndarray:
        return np.array(
            ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0),
            dtype=np.float32,
        )

    @staticmethod
    def _iou(first: np.ndarray, second: np.ndarray) -> float:
        overlap_x1 = max(float(first[0]), float(second[0]))
        overlap_y1 = max(float(first[1]), float(second[1]))
        overlap_x2 = min(float(first[2]), float(second[2]))
        overlap_y2 = min(float(first[3]), float(second[3]))
        overlap = (
            max(0.0, overlap_x2 - overlap_x1)
            * max(0.0, overlap_y2 - overlap_y1)
        )
        first_area = max(0.0, float(first[2] - first[0])) * max(
            0.0, float(first[3] - first[1])
        )
        second_area = max(0.0, float(second[2] - second[0])) * max(
            0.0, float(second[3] - second[1])
        )
        return overlap / max(first_area + second_area - overlap, 1e-6)

    @staticmethod
    def _clip_box(
        box: np.ndarray,
        frame_width: int,
        frame_height: int,
    ) -> np.ndarray:
        clipped = box.copy()
        clipped[[0, 2]] = np.clip(clipped[[0, 2]], 0, frame_width)
        clipped[[1, 3]] = np.clip(clipped[[1, 3]], 0, frame_height)
        return clipped

    def _new_track(self, detection: VehicleDetection) -> _VehicleTrack:
        track = _VehicleTrack(
            track_id=self._next_track_id,
            box=np.array(detection.box, dtype=np.float32),
            velocity=np.zeros(2, dtype=np.float32),
            score=detection.score,
            category_scores={detection.category: detection.score},
        )
        self._next_track_id += 1
        return track

    def update(
        self,
        detections: list[VehicleDetection],
        frame_width: int,
        frame_height: int,
    ) -> list[dict[str, Any]]:
        detection_boxes = [
            np.array(detection.box, dtype=np.float32)
            for detection in detections
        ]
        predicted_boxes = []
        for track in self._tracks:
            shift = np.array(
                [
                    track.velocity[0],
                    track.velocity[1],
                    track.velocity[0],
                    track.velocity[1],
                ],
                dtype=np.float32,
            )
            predicted_boxes.append(
                self._clip_box(
                    track.box + shift,
                    frame_width,
                    frame_height,
                )
            )

        frame_diagonal = max(
            (frame_width**2 + frame_height**2) ** 0.5,
            1.0,
        )
        candidates: list[tuple[float, int, int]] = []
        for track_index, predicted_box in enumerate(predicted_boxes):
            predicted_center = self._center(predicted_box)
            for detection_index, detection_box in enumerate(detection_boxes):
                iou = self._iou(predicted_box, detection_box)
                distance_ratio = float(
                    np.linalg.norm(
                        predicted_center - self._center(detection_box)
                    )
                    / frame_diagonal
                )
                if (
                    iou < 0.02
                    and distance_ratio > self.max_center_distance_ratio
                ):
                    continue
                proximity = 1.0 - min(
                    1.0,
                    distance_ratio / self.max_center_distance_ratio,
                )
                association_score = iou * 0.7 + proximity * 0.3
                if (
                    self._tracks[track_index].category
                    == detections[detection_index].category
                ):
                    association_score += 0.05
                candidates.append(
                    (association_score, track_index, detection_index)
                )

        matched_tracks: set[int] = set()
        matched_detections: set[int] = set()
        for _, track_index, detection_index in sorted(
            candidates,
            reverse=True,
        ):
            if (
                track_index in matched_tracks
                or detection_index in matched_detections
            ):
                continue
            track = self._tracks[track_index]
            detection = detections[detection_index]
            detection_box = detection_boxes[detection_index]
            movement = (
                self._center(detection_box) - self._center(track.box)
            )
            track.velocity = track.velocity * 0.55 + movement * 0.45
            track.box = detection_box
            track.score = detection.score
            track.hits += 1
            track.missed = 0
            track.category_scores[detection.category] = (
                track.category_scores.get(detection.category, 0.0)
                + detection.score
            )
            matched_tracks.add(track_index)
            matched_detections.add(detection_index)

        for track_index, track in enumerate(self._tracks):
            if track_index in matched_tracks:
                continue
            if track_index < len(predicted_boxes):
                track.box = predicted_boxes[track_index]
            track.missed += 1
            track.score *= 0.95

        for detection_index, detection in enumerate(detections):
            if detection_index not in matched_detections:
                self._tracks.append(self._new_track(detection))

        self._tracks = [
            track
            for track in self._tracks
            if track.missed <= self.max_missed_frames
        ]

        snapshots = []
        for track in sorted(self._tracks, key=lambda item: item.track_id):
            box = self._clip_box(
                track.box,
                frame_width,
                frame_height,
            )
            if box[2] - box[0] < 4 or box[3] - box[1] < 4:
                continue
            track_code = f"V{track.track_id:04d}"
            snapshots.append(
                {
                    "track_id": track_code,
                    "box": [int(round(value)) for value in box],
                    "label": f"{track.category} #{track.track_id}",
                    "category": track.category,
                    "score": round(float(track.score), 4),
                    "hits": track.hits,
                    "predicted": track.missed > 0,
                    "missed": track.missed,
                }
            )
        return snapshots

    def reset(self) -> None:
        self._tracks.clear()

