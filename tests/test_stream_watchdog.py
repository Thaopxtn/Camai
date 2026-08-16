from pathlib import Path
from unittest import TestCase


STATIC_DIR = Path(__file__).parents[1] / "app" / "static"


class StreamWatchdogSourceTest(TestCase):
    def test_live_page_refreshes_stale_mounted_players(self) -> None:
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

        self.assertIn("const STREAM_AUTO_REFRESH_MS", source)
        self.assertIn("function reloadLiveFrame", source)
        self.assertIn("frame.dataset.lastVideoProgressAt", source)
        self.assertIn('reloadLiveFrame(frame, "watchdog")', source)
        self.assertIn("startLiveStreamWatchdog();", source)

    def test_wall_page_refreshes_stale_mounted_players(self) -> None:
        source = (STATIC_DIR / "wall.js").read_text(encoding="utf-8")

        self.assertIn("const STREAM_AUTO_REFRESH_MS", source)
        self.assertIn("function reloadTileFrame", source)
        self.assertIn("frame.dataset.lastVideoProgressAt", source)
        self.assertIn('reloadTileFrame(frame, "watchdog")', source)
        self.assertIn("startStreamWatchdog();", source)

    def test_refresh_notice_styles_exist(self) -> None:
        live_css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
        wall_css = (STATIC_DIR / "wall.css").read_text(encoding="utf-8")

        self.assertIn(".video-stage.is-refreshing-stream::after", live_css)
        self.assertIn(".tile.is-refreshing-stream::before", wall_css)
