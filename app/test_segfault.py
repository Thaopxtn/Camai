import cv2
import numpy as np
from lpr import LprEngine

engine = LprEngine()
engine.warmup()
print("Engine warmed up.")

frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

print("Test 1: Full frame")
try:
    preds = engine.predict(frame)
    print(f"Test 1 success: {len(preds)} plates")
except Exception as e:
    print(f"Test 1 failed: {e}")

print("Test 2: Cropped view (non-contiguous)")
crop1 = frame[100:500, 200:600]
try:
    preds = engine.predict(crop1)
    print(f"Test 2 success: {len(preds)} plates")
except Exception as e:
    print(f"Test 2 failed: {e}")

print("Test 3: Cropped contiguous")
crop2 = np.ascontiguousarray(frame[100:500, 200:600])
try:
    preds = engine.predict(crop2)
    print(f"Test 3 success: {len(preds)} plates")
except Exception as e:
    print(f"Test 3 failed: {e}")

print("All tests finished successfully.")
