"""Vùng bỏ qua: chặn chữ in chìm mà không chặn nhầm biển thật.

Bộ dò biển bắt cả chữ in chìm trên video. Đo được trong 6 phút nó đọc ra
"TIUYCIIG02" (tên camera THUY CHIEN 02), "MEED1MMT" (MEDIAMART) và "20802170"
(dấu vết đồng hồ ngày giờ). Những dòng đó ĐỨNG YÊN nên khung nào cũng đọc ra,
sinh sự kiện rác lặp lại ở đúng một chỗ.
"""

import unittest

from app.worker import RecognitionWorker

# Góc trên-phải, đúng chỗ đồng hồ ngày giờ hay nằm.
VUNG_DONG_HO = [[[0.7, 0.0], [1.0, 0.0], [1.0, 0.12], [0.7, 0.12]]]


class ParseIgnorePolygonsTest(unittest.TestCase):
    def test_doc_duoc_danh_sach_nhieu_vung(self) -> None:
        ra = RecognitionWorker._parse_ignore_polygons(
            '[[[0,0],[1,0],[1,0.1],[0,0.1]],[[0,0.9],[1,0.9],[1,1],[0,1]]]'
        )
        self.assertEqual(len(ra), 2)

    def test_du_lieu_hong_thi_KHONG_bo_qua_gi(self) -> None:
        # Ngả về "không bỏ qua" chứ không phải "bỏ qua tất cả": nếu ngược lại,
        # camera sẽ im lặng hoàn toàn trong khi mọi chỉ số vẫn xanh.
        for hong in ("khong-phai-json", "[[[0,0]]]", "", None, "[]"):
            self.assertEqual(
                RecognitionWorker._parse_ignore_polygons(hong), (),
                f"dữ liệu hỏng {hong!r} phải cho vùng trống",
            )

    def test_bo_da_giac_thieu_diem(self) -> None:
        ra = RecognitionWorker._parse_ignore_polygons(
            '[[[0,0],[1,0]],[[0,0],[1,0],[1,1]]]'
        )
        self.assertEqual(len(ra), 1, "đa giác 2 điểm không phải vùng")


class InIgnoreZoneTest(unittest.TestCase):
    def _worker(self, raw):
        w = object.__new__(RecognitionWorker)
        w._ignore_polygons = RecognitionWorker._parse_ignore_polygons(raw)
        return w

    def test_diem_trong_vung_dong_ho_bi_chan(self) -> None:
        import json

        w = self._worker(json.dumps(VUNG_DONG_HO))
        # 1920x1080; góc trên-phải
        self.assertTrue(w._in_ignore_zone(1800, 60, 1920, 1080))

    def test_bien_that_giua_duong_KHONG_bi_chan(self) -> None:
        import json

        w = self._worker(json.dumps(VUNG_DONG_HO))
        self.assertFalse(
            w._in_ignore_zone(900, 800, 1920, 1080),
            "biển ở nửa dưới khung không được dính vùng đồng hồ",
        )

    def test_khong_co_vung_thi_khong_chan_gi(self) -> None:
        w = self._worker(None)
        self.assertFalse(w._in_ignore_zone(1800, 60, 1920, 1080))


if __name__ == "__main__":
    unittest.main()
