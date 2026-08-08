from unittest import TestCase

from app.plates import display_plate, is_plausible_plate, normalize_plate


class PlateUtilitiesTest(TestCase):
    def test_normalize_plate(self) -> None:
        self.assertEqual(normalize_plate("38A-352.10"), "38A35210")

    def test_vietnam_car_display(self) -> None:
        self.assertEqual(display_plate("38A35210"), "38A-352.10")

    def test_vietnam_motorbike_display(self) -> None:
        self.assertEqual(display_plate("38P157793"), "38-P1 577.93")

    def test_plausibility(self) -> None:
        self.assertTrue(is_plausible_plate("38A35210"))
        self.assertFalse(is_plausible_plate("1234"))
        self.assertFalse(is_plausible_plate("ABCDEFG"))

    def test_accepts_real_vietnamese_formats(self) -> None:
        for plate in (
            "38A35210",    # ô tô, 5 số
            "20L15472",
            "38P157793",   # xe máy, sê-ri chữ + số
            "29LD12345",   # sê-ri hai chữ
            "11A1234",     # 4 số
        ):
            with self.subTest(plate=plate):
                self.assertTrue(is_plausible_plate(plate))

    def test_rejects_garbage_seen_in_real_data(self) -> None:
        """Các chuỗi này lấy TỪ dữ liệu thật đã lưu, không phải bịa ra.

        Chúng đến từ xe ở xa: biển chỉ 9-33px nên OCR không đọc nổi nhưng vẫn
        đoán bừa ra chuỗi. Luật lỏng cũ cho lọt hết, chiếm 32% số bản ghi.
        """
        for rac in (
            "LL52169", "ZC55269", "2U5516B", "CJ52169",  # mở đầu bằng chữ cái
            "AAA9999", "JJ111", "TR0000", "CI8888",
            "00A00762",                                   # mã tỉnh 00 không tồn tại
            "2CL52169", "2L152169",                       # chỉ một số ở đầu
        ):
            with self.subTest(rac=rac):
                self.assertFalse(is_plausible_plate(rac))

    def test_loose_mode_still_available(self) -> None:
        """Lối thoát cho biển nước ngoài phải còn dùng được."""
        self.assertFalse(is_plausible_plate("AB12345"))
        self.assertTrue(is_plausible_plate("AB12345", vietnam_only=False))

