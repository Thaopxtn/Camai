from __future__ import annotations

import cv2
import numpy as np


def order_quad(points: np.ndarray) -> np.ndarray:
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    ordered = np.zeros((4, 2), dtype=np.float32)
    sums = pts.sum(axis=1)
    diffs = np.diff(pts, axis=1).reshape(-1)
    ordered[0] = pts[np.argmin(sums)]
    ordered[2] = pts[np.argmax(sums)]
    ordered[1] = pts[np.argmin(diffs)]
    ordered[3] = pts[np.argmax(diffs)]
    return ordered


def perspective_crop(frame_bgr: np.ndarray, points: np.ndarray) -> np.ndarray:
    rect = order_quad(points)
    tl, tr, br, bl = rect
    width = max(1, int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl))))
    height = max(1, int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl))))
    target = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(rect, target)
    return cv2.warpPerspective(frame_bgr, matrix, (width, height), flags=cv2.INTER_CUBIC)


def enhance_plate(crop_bgr: np.ndarray) -> np.ndarray:
    if crop_bgr.size == 0:
        return crop_bgr
    height, width = crop_bgr.shape[:2]
    scale = max(1.0, 160.0 / max(height, 1))
    resized = cv2.resize(crop_bgr, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_CUBIC)
    lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB)
    lightness, a, b = cv2.split(lab)
    lightness = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lightness)
    return cv2.cvtColor(cv2.merge((lightness, a, b)), cv2.COLOR_LAB2BGR)
