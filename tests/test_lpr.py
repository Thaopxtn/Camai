import threading
import time
from unittest import TestCase

import numpy as np

from app.lpr import LprEngine


class LprEngineTest(TestCase):
    def test_session_options_limit_cpu_threads(self) -> None:
        engine = LprEngine(detector_threshold=0.35, cpu_threads=2)

        options = engine._create_session_options()

        self.assertEqual(options.intra_op_num_threads, 2)
        self.assertEqual(options.inter_op_num_threads, 1)

    def test_cpu_device_never_selects_cuda(self) -> None:
        engine = LprEngine(device="cpu")

        providers, ocr_device = engine._provider_config()

        self.assertEqual(providers, ["CPUExecutionProvider"])
        self.assertEqual(ocr_device, "cpu")

    def test_concurrent_predictions_wait_instead_of_dropping(self) -> None:
        first_started = threading.Event()
        release_first = threading.Event()
        calls: list[int] = []
        calls_lock = threading.Lock()

        class BlockingModel:
            def predict(self, _frame):
                with calls_lock:
                    call_index = len(calls)
                    calls.append(call_index)
                if call_index == 0:
                    first_started.set()
                    release_first.wait(timeout=2)
                return []

        engine = LprEngine(device="cpu")
        engine._model = BlockingModel()
        frame = np.zeros((16, 16, 3), dtype=np.uint8)
        results: list[list] = []

        first = threading.Thread(target=lambda: results.append(engine.predict(frame)))
        second = threading.Thread(target=lambda: results.append(engine.predict(frame)))
        first.start()
        self.assertTrue(first_started.wait(timeout=1))
        second.start()
        time.sleep(0.05)

        self.assertTrue(second.is_alive())
        release_first.set()
        first.join(timeout=2)
        second.join(timeout=2)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(calls, [0, 1])
        self.assertEqual(results, [[], []])
