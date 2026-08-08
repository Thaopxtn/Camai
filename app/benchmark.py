from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2

from .config import settings
from .lpr import LprEngine


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = round((len(ordered) - 1) * percentile)
    return ordered[index]


def _vehicle_crops(
    frame_bgr: Any,
    objects: list[dict[str, Any]],
    attempts: dict[int, tuple[int, float]],
    *,
    done: set[int],
    max_attempts: int,
    min_attempts: int,
    growth: float,
    pad_ratio: float = 0.15,
) -> list[Any]:
    """Cắt ảnh quanh từng xe, ĐÚNG cách app/worker.py làm khi chạy thật.

    Giữ song song với RecognitionWorker._vehicle_crop_boxes. Sửa bên kia thì
    phải sửa cả bên này, nếu không phép đo sẽ đo một đường ống khác với đường
    ống đang chạy — tức là vô nghĩa.
    """
    frame_h, frame_w = frame_bgr.shape[:2]
    crops = []
    for obj in objects:
        if obj.get("predicted"):
            continue
        try:
            key = int(str(obj["track_id"])[1:])
        except (ValueError, KeyError, IndexError):
            continue
        if key in done:
            continue

        x1, y1, x2, y2 = (int(v) for v in obj["box"])
        width = max(1, x2 - x1)
        height = max(1, y2 - y1)
        area = float(width * height)
        seen, last_area = attempts.get(key, (0, 0.0))
        if seen >= max_attempts:
            continue
        if seen >= min_attempts and area < last_area * growth:
            continue
        attempts[key] = (seen + 1, area)

        pad_x = max(16, round(width * pad_ratio))
        pad_y = max(16, round(height * pad_ratio))
        crop = frame_bgr[
            max(0, y1 - pad_y):min(frame_h, y2 + pad_y),
            max(0, x1 - pad_x):min(frame_w, x2 + pad_x),
        ]
        if crop.size:
            crops.append((key, crop))
    return crops


def benchmark_video(
    video_path: Path,
    *,
    sample_fps: float,
    device: str,
    mode: str = "vehicle",
) -> dict[str, Any]:
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        capture.release()
        raise ValueError(f"Cannot open video: {video_path}")

    engine = LprEngine(
        settings.ai_min_detection_confidence,
        cpu_threads=settings.ai_cpu_threads,
        device=device,
    )
    detector = tracker = None
    if mode == "vehicle":
        from .vehicle import UltralyticsVehicleDetector, VehicleTracker

        detector = UltralyticsVehicleDetector(
            settings.vehicle_model_path,
            confidence_threshold=settings.vehicle_detection_confidence,
            nms_threshold=settings.vehicle_nms_iou,
            device=device,
            image_size=settings.vehicle_detection_image_size,
            max_detections=settings.vehicle_max_detections,
            half_precision=settings.vehicle_half_precision,
        )
        tracker = VehicleTracker(
            max_missed_frames=settings.vehicle_track_max_missed_frames,
            init_confidence=settings.vehicle_track_init_confidence,
            min_hits=settings.vehicle_track_min_hits,
            max_display_missed=settings.vehicle_track_max_display_missed,
            duplicate_iou=settings.vehicle_track_duplicate_iou,
        )
    ocr_calls = 0
    attempts: dict[int, tuple[int, float]] = {}
    done: set[int] = set()
    frames_with_vehicles = 0
    vehicle_detections = 0
    source_fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    sample_stride = max(1, round(source_fps / sample_fps)) if source_fps else 1
    sampled_frames = 0
    accepted_detections = 0
    latencies_ms: list[float] = []
    plates: dict[str, dict[str, Any]] = {}
    frame_index = 0

    try:
        while True:
            ok, frame_bgr = capture.read()
            if not ok or frame_bgr is None:
                break
            if frame_index % sample_stride:
                frame_index += 1
                continue

            height, width = frame_bgr.shape[:2]
            if width > settings.ai_max_frame_width:
                scale = settings.ai_max_frame_width / width
                frame_bgr = cv2.resize(
                    frame_bgr,
                    (settings.ai_max_frame_width, int(height * scale)),
                )

            if mode == "vehicle":
                detections = detector.predict(frame_bgr)
                # Đếm theo ngưỡng của BỘ BÁM (0,35), không phải ngưỡng dò
                # (0,05 — cố tình để rất thấp cho khỏi đứt khung bám). Đếm theo
                # ngưỡng dò cho ra 2945 "xe" trên 122 khung, tức 24 xe/khung:
                # con số đó vô nghĩa và làm chỉ số chất lượng thành vô dụng.
                thuc = [
                    d for d in detections
                    if d.score >= settings.vehicle_track_init_confidence
                ]
                if thuc:
                    frames_with_vehicles += 1
                    vehicle_detections += len(thuc)
                objects = tracker.update(
                    detections,
                    frame_bgr.shape[1],
                    frame_bgr.shape[0],
                )
                predictions = []
                for key, crop in _vehicle_crops(
                    frame_bgr,
                    objects,
                    attempts,
                    done=done,
                    max_attempts=settings.ocr_max_attempts_per_track,
                    min_attempts=settings.ocr_min_attempts_per_track,
                    growth=settings.ocr_retry_area_growth,
                ):
                    started = time.perf_counter()
                    found = engine.predict(crop)
                    latencies_ms.append((time.perf_counter() - started) * 1000.0)
                    ocr_calls += 1
                    if found:
                        done.add(key)
                    predictions.extend(found)
            else:
                roi_y = int(frame_bgr.shape[0] * settings.ai_roi_y_min_ratio)
                roi_bgr = frame_bgr[roi_y:, :]
                started = time.perf_counter()
                predictions = engine.predict(roi_bgr)
                latencies_ms.append((time.perf_counter() - started) * 1000.0)
                ocr_calls += 1
            sampled_frames += 1

            video_time_seconds = (
                frame_index / source_fps if source_fps else None
            )
            for prediction in predictions:
                if (
                    prediction.ocr_confidence
                    < settings.ai_min_ocr_confidence
                ):
                    continue
                accepted_detections += 1
                previous = plates.get(prediction.plate)
                observation = {
                    "plate": prediction.plate,
                    "display_plate": prediction.display_plate,
                    "best_ocr_confidence": prediction.ocr_confidence,
                    "best_detection_confidence": (
                        prediction.detection_confidence
                    ),
                    "first_seen_seconds": video_time_seconds,
                }
                if (
                    previous is None
                    or prediction.ocr_confidence
                    > previous["best_ocr_confidence"]
                ):
                    plates[prediction.plate] = observation

            frame_index += 1
    finally:
        capture.release()

    warm_latencies = latencies_ms[1:] if len(latencies_ms) > 1 else latencies_ms
    duration_seconds = frame_count / source_fps if source_fps else None
    return {
        "report_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(
            timespec="milliseconds"
        ),
        "dataset": {
            "file_name": video_path.name,
            "sha256": _sha256(video_path),
            "source_fps": source_fps,
            "frame_count": frame_count,
            "duration_seconds": duration_seconds,
            "ground_truth_annotations": False,
        },
        "runtime": {
            "mode": mode,
            "ocr_calls": ocr_calls,
            # Số biển đọc được trên MỖI lượt OCR: chỉ số so sánh giữa các cấu
            # hình. Đọc được nhiều biển hơn mà tốn ít lượt hơn mới là cải thiện
            # thật; hàng đợi ngắn đi chưa chắc (đã có lần siết hàng đợi về 0
            # nhưng số biển đọc được tụt 7 lần).
            "plates_per_ocr_call": (
                round(len(plates) / ocr_calls, 4) if ocr_calls else 0.0
            ),
            "requested_device": device,
            "provider": engine.provider,
            "model_version": engine.model_version,
            "sample_fps": sample_fps,
            "sampled_frames": sampled_frames,
            "cold_start_ms": latencies_ms[0] if latencies_ms else 0.0,
            "mean_inference_ms": (
                statistics.fmean(warm_latencies)
                if warm_latencies
                else 0.0
            ),
            "p50_inference_ms": _percentile(warm_latencies, 0.50),
            "p95_inference_ms": _percentile(warm_latencies, 0.95),
        },
        "observations": {
            "accepted_detections": accepted_detections,
            "unique_plate_candidates": list(plates.values()),
        },
        "accuracy": {
            "available": False,
            "reason": (
                "The video has no versioned ground-truth annotations; "
                "precision, recall, and miss rate cannot be claimed."
            ),
        },
        # Bộ dữ liệu vắng xe thì mọi con số bên trên đều vô nghĩa, mà nhìn vào
        # "0 biển" rất dễ kết luận nhầm là ĐƯỜNG ỐNG hỏng. Đã suýt mắc: một
        # đoạn 5 phút chỉ có xe ở 2% số khung vì ghi ban đêm ở camera vắng.
        # Nên báo cáo phải TỰ NÓI RA điều đó thay vì để người đọc tự đoán.
        "dataset_quality": _dataset_quality(
            mode,
            sampled_frames,
            frames_with_vehicles,
            vehicle_detections,
            len(plates),
            duration_seconds,
        ),
    }


def _dataset_quality(
    mode: str,
    sampled_frames: int,
    frames_with_vehicles: int,
    vehicle_detections: int,
    plates_found: int,
    duration_seconds: float | None,
) -> dict[str, Any]:
    """Nói thẳng bộ dữ liệu có dùng để so sánh được không.

    Vì sao cần: báo cáo "0 biển" mà không kèm bối cảnh rất dễ bị đọc thành
    "đường ống hỏng". Đã suýt mắc hai lần — một đoạn ghi ban đêm ở camera vắng
    (2% khung có xe), một đoạn đông xe nhưng chỉ dài 60 giây trong khi camera
    đó chỉ cho ~0,6 biển/phút.
    """
    if mode != "vehicle":
        return {
            "usable": None,
            "reason": (
                "Chế độ 'whole' không dò xe nên không đánh giá được bộ dữ liệu; "
                "chạy --mode vehicle để biết đoạn video có xe hay không."
            ),
        }

    ratio = frames_with_vehicles / sampled_frames if sampled_frames else 0.0
    phut = (duration_seconds or 0) / 60
    du_xe = ratio >= 0.10
    # Không đủ biển thì không so sánh được hai cấu hình: chênh 0 với 1 biển là
    # nhiễu, không phải tín hiệu.
    du_bien = plates_found >= 5

    if not du_xe:
        reason = (
            f"CHỈ {ratio:.1%} SỐ KHUNG CÓ XE — quá vắng để kết luận bất cứ điều "
            "gì. Số biển bằng 0 ở đây KHÔNG có nghĩa là đường ống hỏng. Hãy ghi "
            "đoạn mẫu ở camera đông xe và vào giờ đông."
        )
    elif not du_bien:
        reason = (
            f"Có xe ({ratio:.0%} số khung) nhưng chỉ đọc được {plates_found} "
            f"biển trong {phut:.1f} phút — CHƯA ĐỦ để so sánh giữa các cấu "
            "hình. Nguyên nhân thường gặp: đoạn quá ngắn so với nhịp ra biển "
            "của camera, hoặc camera đó cho biển quá nhỏ. Ghi đoạn dài hơn, "
            "hoặc chọn camera cho biển to hơn."
        )
    else:
        reason = "Đủ xe và đủ biển để so sánh giữa các cấu hình."

    return {
        "usable": du_xe and du_bien,
        "sampled_frames": sampled_frames,
        "frames_with_vehicles": frames_with_vehicles,
        "vehicle_detections": vehicle_detections,
        "frames_with_vehicles_ratio": round(ratio, 4),
        "plates_found": plates_found,
        "plates_per_minute": round(plates_found / phut, 2) if phut else 0.0,
        "reason": reason,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a non-accuracy CamAI smoke benchmark on a video."
    )
    parser.add_argument("video", type=Path)
    parser.add_argument("--sample-fps", type=float, default=2.0)
    parser.add_argument(
        "--device",
        choices=("auto", "cpu", "cuda"),
        default=settings.ai_device,
    )
    parser.add_argument(
        "--mode",
        choices=("vehicle", "whole"),
        default="vehicle",
        help=(
            "vehicle = cắt ảnh theo hộp xe, ĐÚNG như đường ống đang chạy; "
            "whole = đưa cả khung vào bộ dò biển (cách cũ, để so sánh)"
        ),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.sample_fps <= 0:
        parser.error("--sample-fps must be positive")
    report = benchmark_video(
        args.video,
        sample_fps=args.sample_fps,
        device=args.device,
        mode=args.mode,
    )
    output = args.output
    if output is None:
        output = (
            settings.data_dir
            / "benchmarks"
            / f"smoke-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(output)


if __name__ == "__main__":
    main()
