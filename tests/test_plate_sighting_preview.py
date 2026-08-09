"""Ảnh xem trước của xe trượt biển phải là khung CÓ BIỂN, không phải khung xe to.

Camera đặt chéo: khung xe to nhất thường là lúc xe đã đi ngang qua và biển
quay đi mất. Chọn theo diện tích xe vì thế hay ra đúng cái ảnh vô dụng cho
người đang cần nhìn biển bằng mắt.

Nguồn thông tin là hộp biển bộ dò NHÌN THẤY nhưng OCR không ra chuỗi hợp lệ —
trước đây bị vứt hoàn toàn trong lpr.py.
"""

import unittest
from unittest import mock

import numpy as np

from app.lpr import LprEngine


class SeenPlateBoxesTest(unittest.TestCase):
    """LprEngine phải GIỮ LẠI hộp biển nhìn thấy mà không đọc được."""

    def _engine(self) -> LprEngine:
        engine = LprEngine(vietnam_only=True)
        engine._model = mock.Mock()
        return engine

    @staticmethod
    def _ket_qua(text: str | None, box=(10, 20, 60, 40)):
        bbox = mock.Mock(x1=box[0], y1=box[1], x2=box[2], y2=box[3])
        detection = mock.Mock(bounding_box=bbox, confidence=0.9)
        ocr = None
        if text is not None:
            ocr = mock.Mock(text=text, confidence=0.8, region=None)
        return mock.Mock(detection=detection, ocr=ocr)

    def test_chuoi_sai_dinh_dang_van_giu_lai_hop_bien(self) -> None:
        engine = self._engine()
        engine._model.predict.return_value = [self._ket_qua("XX!!??")]
        ket = engine.predict(np.zeros((80, 120, 3), dtype=np.uint8))
        self.assertEqual(ket, [], "chuỗi rác không được thành sự kiện")
        self.assertEqual(
            engine.last_seen_plate_boxes(),
            [(10, 20, 60, 40)],
            "nhưng hộp biển thì phải giữ: nó chứng tỏ khung này CÓ biển",
        )

    def test_khong_doc_ra_chu_nao_van_giu_hop_bien(self) -> None:
        engine = self._engine()
        engine._model.predict.return_value = [self._ket_qua(None)]
        engine.predict(np.zeros((80, 120, 3), dtype=np.uint8))
        self.assertEqual(engine.last_seen_plate_boxes(), [(10, 20, 60, 40)])

    def test_bien_doc_duoc_KHONG_nam_trong_danh_sach_nay(self) -> None:
        engine = self._engine()
        engine._model.predict.return_value = [self._ket_qua("30A12345")]
        ket = engine.predict(np.zeros((80, 120, 3), dtype=np.uint8))
        self.assertEqual(len(ket), 1)
        self.assertEqual(
            engine.last_seen_plate_boxes(),
            [],
            "biển đọc được đã nằm trong giá trị trả về, không lặp lại ở đây",
        )

    def test_lan_goi_sau_khong_giu_lai_ket_qua_lan_truoc(self) -> None:
        engine = self._engine()
        engine._model.predict.return_value = [self._ket_qua("XX!!??")]
        engine.predict(np.zeros((80, 120, 3), dtype=np.uint8))
        engine._model.predict.return_value = []
        engine.predict(np.zeros((80, 120, 3), dtype=np.uint8))
        self.assertEqual(
            engine.last_seen_plate_boxes(), [], "phải reset mỗi lần gọi"
        )


if __name__ == "__main__":
    unittest.main()
