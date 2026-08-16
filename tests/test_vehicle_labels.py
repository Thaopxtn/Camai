from pathlib import Path
from unittest import TestCase


STATIC_DIR = Path(__file__).parents[1] / "app" / "static"


class VehicleLabelSourceTest(TestCase):
    def test_live_compact_label_keeps_vehicle_category(self) -> None:
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

        self.assertIn('`${category} · ${trackId}`', source)
        self.assertNotIn(
            'querySelector(".tracking-label").textContent = trackId',
            source,
        )

    def test_wall_does_not_hide_compact_vehicle_label(self) -> None:
        source = (STATIC_DIR / "wall.css").read_text(encoding="utf-8")

        self.assertNotIn(
            ".track-box.is-compact .track-label { display: none; }",
            source,
        )
