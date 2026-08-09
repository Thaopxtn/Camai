"""Ngưỡng điểm hiển thị: chặn hộp ma mà KHÔNG giết track.

Bối cảnh: vehicle_detection_confidence để rất thấp (0,05) nhằm không đứt track
khi xe bị che, nên detection yếu vẫn nối tiếp được track cũ. Cái giá là track
lạc bám vào nền và trôi trên tường/lề đường, hiện ra thành hộp ghi 29%.

Hai điều phải đúng cùng lúc, và chúng kéo ngược nhau:
  1. Track tụt điểm kéo dài thì NGỪNG VẼ.
  2. Track đó vẫn SỐNG, gặp lại detection mạnh là hiện lại ngay — nếu không,
     xe bị che vài khung sẽ bị mất hẳn rồi sinh track mới với id khác.
"""

import unittest

from app.vehicle import VehicleDetection, VehicleTracker

HOP = (100, 100, 200, 200)


def det(score: float) -> VehicleDetection:
    return VehicleDetection(box=HOP, class_id=2, category="Ô tô", score=score)


class VehicleDisplayScoreTest(unittest.TestCase):
    def _tracker(self) -> VehicleTracker:
        return VehicleTracker(
            init_confidence=0.35,
            min_hits=1,
            min_display_score=0.5,
        )

    def test_hop_manh_duoc_ve(self) -> None:
        tracker = self._tracker()
        ra = tracker.update([det(0.9)], 640, 480, captured_at=1.0)
        self.assertEqual(len(ra), 1, "detection mạnh phải được vẽ")

    def test_diem_tut_keo_dai_thi_ngung_ve(self) -> None:
        tracker = self._tracker()
        tracker.update([det(0.9)], 640, 480, captured_at=1.0)
        # Làm mượt 0,6/0,4: 0,9 -> 0,58 -> 0,388 (đã dưới ngưỡng 0,5)
        tracker.update([det(0.1)], 640, 480, captured_at=1.1)
        ra = tracker.update([det(0.1)], 640, 480, captured_at=1.2)
        self.assertEqual(len(ra), 1, "track vẫn phải nằm trong danh sách")
        self.assertFalse(ra[0]["hien_thi"], "nhưng bị đánh dấu KHÔNG vẽ")

    def test_track_diem_thap_VAN_duoc_doc_bien(self) -> None:
        """Đây là điều suýt hỏng: bộ lọc hộp ma từng LOẠI track khỏi danh sách,
        mà danh sách đó cũng là đầu vào của khâu đọc biển — hộp ma biến mất
        khỏi màn hình nhưng xe thật mất luôn cơ hội được đọc."""
        tracker = self._tracker()
        tracker.update([det(0.9)], 640, 480, captured_at=1.0)
        tracker.update([det(0.1)], 640, 480, captured_at=1.1)
        ra = tracker.update([det(0.1)], 640, 480, captured_at=1.2)
        self.assertTrue(
            any("box" in o for o in ra),
            "track điểm thấp vẫn phải có hộp để khâu đọc biển dùng",
        )

    def test_mot_khung_yeu_don_le_KHONG_lam_nhap_nhay(self) -> None:
        tracker = self._tracker()
        tracker.update([det(0.9)], 640, 480, captured_at=1.0)
        ra = tracker.update([det(0.1)], 640, 480, captured_at=1.1)
        self.assertTrue(
            ra[0]["hien_thi"],
            "một khung yếu đơn lẻ không được làm biến mất hộp của xe thật",
        )

    def test_track_van_song_va_hien_lai_khi_gap_detection_manh(self) -> None:
        tracker = self._tracker()
        tracker.update([det(0.9)], 640, 480, captured_at=1.0)
        for i in range(2):
            tracker.update([det(0.1)], 640, 480, captured_at=1.1 + i * 0.1)
        ra = tracker.update([det(0.95)], 640, 480, captured_at=1.4)
        self.assertEqual(len(ra), 1, "track phải hiện lại, không bị giết")
        self.assertEqual(
            ra[0]["track_id"], "V0001",
            "phải là ĐÚNG track cũ, không phải track mới id khác",
        )

    def test_nguong_0_giu_nguyen_hanh_vi_cu(self) -> None:
        tracker = VehicleTracker(min_hits=1, min_display_score=0.0)
        tracker.update([det(0.9)], 640, 480, captured_at=1.0)
        ra = tracker.update([det(0.06)], 640, 480, captured_at=1.1)
        self.assertTrue(ra[0]["hien_thi"], "ngưỡng 0 phải không lọc gì cả")


if __name__ == "__main__":
    unittest.main()
