import re
from pathlib import Path
from unittest import TestCase

from app.worker import RecognitionWorker


STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
# Ba trang đều tự chứa, không dùng chung mô-đun, nên mỗi trang phải giữ một bản
# sao của vùng mặc định.
FRONTEND_FILES = ("app.js", "wall.js", "nvr.js")
DEFAULT_ROI_PATTERN = re.compile(
    r"const DEFAULT_ROI\s*=\s*(\[\[.*?\]\])\s*;", re.DOTALL
)


def _parse_points(literal: str) -> tuple[tuple[float, float], ...]:
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", literal)]
    return tuple(zip(numbers[0::2], numbers[1::2]))


class DefaultRoiStaysInSyncTest(TestCase):
    """Vùng mặc định phải GIỐNG NHAU ở worker và cả ba trang giao diện.

    Lệch nhau thì người dùng thấy một vùng vẽ trên màn hình còn máy lại đọc theo
    vùng khác — một chỉ báo nói dối, tệ hơn là không có chỉ báo. Đã xảy ra thật:
    lúc hạ mặc định từ 0,5 xuống 0,4 thì bản sao trong nvr.js bị bỏ sót.
    """

    def test_frontend_defaults_match_worker(self) -> None:
        expected = tuple(
            (float(x), float(y)) for x, y in RecognitionWorker.DEFAULT_ROI_POINTS
        )
        for name in FRONTEND_FILES:
            with self.subTest(file=name):
                source = (STATIC / name).read_text(encoding="utf-8")
                match = DEFAULT_ROI_PATTERN.search(source)
                self.assertIsNotNone(
                    match, f"{name} phải khai báo hằng DEFAULT_ROI"
                )
                self.assertEqual(
                    _parse_points(match.group(1)),
                    expected,
                    f"DEFAULT_ROI trong {name} lệch với "
                    "RecognitionWorker.DEFAULT_ROI_POINTS",
                )

    def test_default_covers_bottom_of_frame(self) -> None:
        """Vùng mặc định phải là dải chạm đáy khung — nơi biển đủ to để đọc."""
        ys = [y for _, y in RecognitionWorker.DEFAULT_ROI_POINTS]
        self.assertEqual(max(ys), 1.0, "vùng mặc định phải chạm mép dưới")
        self.assertLess(min(ys), 0.5, "vùng mặc định phải cao hơn nửa khung")
