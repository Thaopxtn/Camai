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


def benchmark_video(
    video_path: Path,
    *,
    sample_fps: float,
    device: str,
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

            roi_y = int(frame_bgr.shape[0] * settings.ai_roi_y_min_ratio)
            roi_bgr = frame_bgr[roi_y:, :]
            started = time.perf_counter()
            predictions = engine.predict(roi_bgr)
            latencies_ms.append((time.perf_counter() - started) * 1000.0)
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
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.sample_fps <= 0:
        parser.error("--sample-fps must be positive")
    report = benchmark_video(
        args.video,
        sample_fps=args.sample_fps,
        device=args.device,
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
