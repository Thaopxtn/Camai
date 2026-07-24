from __future__ import annotations

import queue
import threading
import time

import cv2
import numpy as np


class LatestFrameReader:
    def __init__(self, url: str) -> None:
        self.url = url
        self.frames: queue.Queue[np.ndarray] = queue.Queue(maxsize=1)
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name="frame-reader", daemon=True)

    def start(self) -> "LatestFrameReader":
        self.thread.start()
        return self

    def _put_latest(self, frame: np.ndarray) -> None:
        if self.frames.full():
            try:
                self.frames.get_nowait()
            except queue.Empty:
                pass
        self.frames.put_nowait(frame)

    def _run(self) -> None:
        backoff = 1.0
        while not self.stopped.is_set():
            capture = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            try:
                if not capture.isOpened():
                    time.sleep(backoff)
                    backoff = min(30.0, backoff * 2)
                    continue
                backoff = 1.0
                while not self.stopped.is_set():
                    ok, frame = capture.read()
                    if not ok:
                        break
                    self._put_latest(frame)
            finally:
                capture.release()
            time.sleep(backoff)

    def read(self, timeout: float = 5.0) -> np.ndarray | None:
        try:
            return self.frames.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.stopped.set()
        self.thread.join(timeout=5)
