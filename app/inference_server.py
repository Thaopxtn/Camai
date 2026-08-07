"""Chạy nhận diện xe trong một tiến trình RIÊNG để thoát khỏi GIL.

Đo trên máy thật (RTX 3060, 21 camera đang chạy, cùng lô 8 ảnh):

    tiến trình riêng   :   17,7 ms/ảnh
    trong tiến trình chính: 1256   ms/ảnh

Cùng GPU, cùng mô hình, cùng khối lượng tính toán — chênh 71 lần. GPU lúc
đó chỉ dùng 39%, còn `python` kịch trần ~200-280% CPU dù nhiều lõi bỏ không.
Nguyên nhân là các luồng camera bỏ đói luồng suy luận ở GIL, nên tách tiến
trình là cách duy nhất lấy lại tốc độ.

Khung hình đi qua `shared_memory` để không phải pickle vài trăm KB mỗi lần.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import queue
import threading
import time
from multiprocessing import shared_memory
from typing import Any

import numpy as np

from .vehicle import VehicleDetection

LOGGER = logging.getLogger(__name__)

# Ô nhớ chia sẻ đủ cho một khung BGR ở kích thước chụp tối đa.
# LƯU Ý: nằm trên /dev/shm — Docker mặc định chỉ cấp 64MB, phải đặt
# shm_size trong compose cho đủ (số ô × cỡ ô), nếu không tiến trình sẽ sập
# ngay khi khung hình bắt đầu chảy.
_SLOT_SHAPE = (1088, 1920, 3)
_SLOT_BYTES = int(np.prod(_SLOT_SHAPE))


KIND_VEHICLE = "vehicle"
KIND_PLATE = "plate"


def _server_main(
    request_queue: Any,
    result_queue: Any,
    slot_names: list[str],
    detector_kwargs: dict[str, Any],
    lpr_kwargs: dict[str, Any] | None = None,
    handler_threads: int = 16,
) -> None:
    """Tiến trình con: nhiều luồng cùng nhận yêu cầu để lớp gom lô có việc.

    Nếu xử lý tuần tự từng yêu cầu thì lô luôn chỉ có 1 ảnh — rơi đúng vào
    đường chậm (~86ms/ảnh) mà việc gom lô sinh ra để tránh. Ở tiến trình này
    không có luồng camera tranh GIL nên chạy nhiều luồng là an toàn.

    Cả nhận diện xe và đọc biển số đều ở đây để dùng chung một GPU context.
    """
    logging.basicConfig(level=logging.INFO)
    from .vehicle import UltralyticsVehicleDetector

    slots = [shared_memory.SharedMemory(name=name) for name in slot_names]
    detector = UltralyticsVehicleDetector(**detector_kwargs)
    lpr = None
    if lpr_kwargs is not None:
        from .lpr import LprEngine

        lpr = LprEngine(**lpr_kwargs)
    stop = threading.Event()

    def handle() -> None:
        while not stop.is_set():
            message = request_queue.get()
            if message is None:
                stop.set()
                # Đánh thức các luồng anh em đang chờ trên hàng đợi.
                request_queue.put(None)
                return
            request_id, kind, slot, height, width = message
            try:
                buffer = np.ndarray(
                    (height, width, 3),
                    dtype=np.uint8,
                    buffer=slots[slot].buf,
                )
                # Sao chép ra khỏi ô nhớ chung trước khi trả ô cho người khác.
                frame = buffer.copy()
                if kind == KIND_PLATE:
                    if lpr is None:
                        raise RuntimeError("LPR chưa được bật ở tiến trình con")
                    payload = [
                        (
                            p.plate,
                            p.display_plate,
                            p.ocr_confidence,
                            p.detection_confidence,
                            p.box,
                            p.region,
                        )
                        for p in lpr.predict(frame)
                    ]
                else:
                    payload = [
                        (d.box, d.class_id, d.category, d.score)
                        for d in detector.predict(frame)
                    ]
                result_queue.put((request_id, payload, None))
            except Exception as exc:
                result_queue.put(
                    (request_id, None, f"{type(exc).__name__}: {exc}")
                )

    threads = [
        threading.Thread(target=handle, name=f"infer-{i}", daemon=True)
        for i in range(max(1, handler_threads))
    ]
    for thread in threads:
        thread.start()
    try:
        for thread in threads:
            thread.join()
    finally:
        for slot in slots:
            slot.close()


class RemoteVehicleDetector:
    """Giao diện giống VehicleDetector nhưng chạy trên tiến trình con.

    Có cùng các phương thức mà worker đang dùng (`predict`, `ready`,
    `pending_requests`, ...) nên chỗ gọi không phải sửa gì.
    """

    def __init__(
        self,
        detector_kwargs: dict[str, Any],
        *,
        lpr_kwargs: dict[str, Any] | None = None,
        slots: int = 32,
        processes: int = 3,
        handler_threads: int = 4,
        start_timeout: float = 180.0,
    ) -> None:
        self._detector_kwargs = detector_kwargs
        self._start_timeout = start_timeout
        self.provider = "remote:starting"
        self.last_error: str | None = None
        self.model_version = "remote"

        self._shm: list[shared_memory.SharedMemory] = [
            shared_memory.SharedMemory(create=True, size=_SLOT_BYTES)
            for _ in range(slots)
        ]
        self._free_slots: queue.Queue[int] = queue.Queue()
        for index in range(slots):
            self._free_slots.put(index)

        # CUDA đã khởi tạo ở tiến trình cha (LprEngine) nên fork() sẽ hỏng
        # context; bắt buộc dùng spawn.
        context = mp.get_context("spawn")
        self._request_queue = context.Queue()
        self._result_queue = context.Queue()
        # NHIỀU tiến trình con cùng rút từ một hàng đợi yêu cầu. Một tiến
        # trình con là chưa đủ: nhét cả nhận diện xe lẫn OCR vào đó thì các
        # luồng lại tranh chính GIL của nó (đo được: xe tụt từ 17,7ms lên
        # 536ms). Client phân phối kết quả theo request_id nên con nào trả
        # lời cũng được.
        self._processes = [
            context.Process(
                target=_server_main,
                args=(
                    self._request_queue,
                    self._result_queue,
                    [block.name for block in self._shm],
                    detector_kwargs,
                    lpr_kwargs,
                    handler_threads,
                ),
                daemon=True,
            )
            for _ in range(max(1, processes))
        ]
        for process in self._processes:
            process.start()

        self._pending: dict[int, dict[str, Any]] = {}
        self._pending_lock = threading.Lock()
        self._next_id = 0
        self._ready = False
        self._closed = False
        self._thread_stats = threading.local()

        self._reader = threading.Thread(
            target=self._drain_results, name="vehicle-remote-reader", daemon=True
        )
        self._reader.start()

    # --- Giao diện mà worker đang dùng ---

    @property
    def ready(self) -> bool:
        return self._ready

    def last_call_stats(self) -> dict[str, float]:
        return dict(
            getattr(
                self._thread_stats,
                "value",
                {"wait_ms": 0.0, "inference_ms": 0.0},
            )
        )

    def pending_requests(self) -> int:
        with self._pending_lock:
            return len(self._pending)

    def estimated_wait_ms(self) -> float:
        # Ô nhớ chia sẻ đã là hàng rào tự nhiên: hết ô thì người gọi phải chờ.
        # Không cần ước lượng thêm, tránh vòng phản hồi bỏ khung như trước.
        return 0.0

    def _submit(self, frame_bgr: np.ndarray, kind: str) -> list[Any]:
        """Gửi một khung sang tiến trình con và chờ kết quả."""
        if self._closed or frame_bgr is None:
            return []
        if frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3:
            raise ValueError("Expected a BGR image with shape (height, width, 3)")
        height, width = frame_bgr.shape[:2]
        if height * width * 3 > _SLOT_BYTES:
            raise ValueError(f"Khung {width}x{height} lớn hơn ô nhớ chia sẻ")

        started = time.perf_counter()
        slot = self._free_slots.get()
        try:
            target = np.ndarray(
                (height, width, 3), dtype=np.uint8, buffer=self._shm[slot].buf
            )
            np.copyto(target, frame_bgr)

            with self._pending_lock:
                request_id = self._next_id
                self._next_id += 1
                entry: dict[str, Any] = {
                    "done": threading.Event(),
                    "payload": None,
                    "error": None,
                }
                self._pending[request_id] = entry

            self._request_queue.put((request_id, kind, slot, height, width))
            sent_at = time.perf_counter()
            if not entry["done"].wait(timeout=self._start_timeout):
                with self._pending_lock:
                    self._pending.pop(request_id, None)
                raise TimeoutError("Tiến trình nhận diện không phản hồi")
        finally:
            self._free_slots.put(slot)

        self._thread_stats.value = {
            "wait_ms": (sent_at - started) * 1000.0,
            "inference_ms": (time.perf_counter() - sent_at) * 1000.0,
        }

        if entry["error"]:
            self.last_error = entry["error"]
            raise RuntimeError(entry["error"])
        self.last_error = None
        self._ready = True
        if self.provider == "remote:starting":
            self.provider = "remote:cuda"
        return entry["payload"] or []

    def predict(self, frame_bgr: np.ndarray) -> list[VehicleDetection]:
        return [
            VehicleDetection(
                box=tuple(box), class_id=class_id, category=category, score=score
            )
            for box, class_id, category, score in self._submit(
                frame_bgr, KIND_VEHICLE
            )
        ]

    def predict_plates(self, frame_bgr: np.ndarray) -> list[Any]:
        from .lpr import PlatePrediction

        return [
            PlatePrediction(
                plate=plate,
                display_plate=display_plate,
                ocr_confidence=ocr_confidence,
                detection_confidence=detection_confidence,
                box=tuple(box),
                region=region,
            )
            for (
                plate,
                display_plate,
                ocr_confidence,
                detection_confidence,
                box,
                region,
            ) in self._submit(frame_bgr, KIND_PLATE)
        ]

    # --- Nội bộ ---

    def _drain_results(self) -> None:
        while not self._closed:
            try:
                request_id, payload, error = self._result_queue.get()
            except (EOFError, OSError):
                break
            with self._pending_lock:
                entry = self._pending.pop(request_id, None)
            if entry is None:
                continue
            entry["payload"] = payload
            entry["error"] = error
            entry["done"].set()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            # Mỗi tiến trình con cần một tín hiệu dừng; luồng nhận được sẽ
            # đẩy lại None cho các luồng anh em trong cùng tiến trình.
            for _ in self._processes:
                self._request_queue.put(None)
            for process in self._processes:
                process.join(timeout=10)
        except Exception:
            pass
        for process in self._processes:
            if process.is_alive():
                process.terminate()
        for block in self._shm:
            try:
                block.close()
                block.unlink()
            except Exception:
                pass


class RemoteLprEngine:
    """Vỏ bọc để EventProcessor gọi OCR biển số ở tiến trình con.

    Dùng CHUNG tiến trình với nhận diện xe: một GPU context, một lần nạp
    thư viện. Đo được OCR chỉ tốn 82ms nhưng phải chờ 1118ms vì bị các
    luồng camera bỏ đói GIL — đúng vấn đề đã gặp ở nhận diện xe.
    """

    def __init__(self, remote: RemoteVehicleDetector, model_version: str) -> None:
        self._remote = remote
        self._model_version = model_version

    @property
    def ready(self) -> bool:
        return self._remote.ready

    @property
    def last_error(self) -> str | None:
        return self._remote.last_error

    @property
    def provider(self) -> str:
        return self._remote.provider

    @property
    def model_version(self) -> str:
        return self._model_version

    def last_call_stats(self) -> dict[str, float]:
        return self._remote.last_call_stats()

    def predict(self, frame_bgr: np.ndarray) -> list[Any]:
        return self._remote.predict_plates(frame_bgr)
