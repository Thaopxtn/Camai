"""NO_PLATE_CATEGORIES phải luôn khớp với tên loại thật của bộ dò xe.

Đây là chuỗi lặp lại giữa hai tệp: `worker.NO_PLATE_CATEGORIES` viết tay tên
loại, còn nguồn sự thật là `UltralyticsVehicleDetector.VEHICLE_CLASSES`. Đổi
tên loại ở một nơi mà quên nơi kia thì bộ lọc âm thầm ngừng hoạt động — không
lỗi, không cảnh báo, chỉ là xe đạp lại bị đưa sang OCR như cũ.

Đã có tiền lệ đúng kiểu này với DEFAULT_ROI (xem tests/test_roi_default.py).
"""

import unittest

from app.vehicle import UltralyticsVehicleDetector
from app.worker import NO_PLATE_CATEGORIES


class NoPlateCategoriesTest(unittest.TestCase):
    def test_moi_ten_loai_deu_ton_tai_trong_bo_do_xe(self) -> None:
        ten_that = set(UltralyticsVehicleDetector.VEHICLE_CLASSES.values())
        thua = NO_PLATE_CATEGORIES - ten_that
        self.assertFalse(
            thua,
            f"NO_PLATE_CATEGORIES chứa tên không có trong VEHICLE_CLASSES: "
            f"{sorted(thua)}. Tên hợp lệ: {sorted(ten_that)}",
        )

    def test_khong_loc_nham_phuong_tien_co_bien(self) -> None:
        # Chặn kiểu lỗi ngược lại: vô tình thêm "Ô tô"/"Xe máy" vào danh sách
        # sẽ tắt OCR cho phần lớn phương tiện mà không có dấu hiệu gì.
        phai_co_bien = {"Ô tô", "Xe máy", "Xe tải", "Xe buýt"}
        self.assertFalse(
            NO_PLATE_CATEGORIES & phai_co_bien,
            "NO_PLATE_CATEGORIES đang loại phương tiện CÓ biển số",
        )


if __name__ == "__main__":
    unittest.main()
