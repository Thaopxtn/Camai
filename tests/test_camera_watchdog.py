from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from app import main
from app.database import CameraRecord


class CameraWatchdogReasonTest(TestCase):
    def setUp(self) -> None:
        self.camera = CameraRecord(
            id="cam-watchdog",
            name="Watchdog camera",
            location="Test",
            rtsp_url="rtsp://go2rtc:8554/cam-watchdog",
            enabled=1,
        )
        self.now = datetime(2026, 8, 15, 12, 0, tzinfo=timezone.utc)

    def reason(self, stat: dict, *, observed_at: float = 0.0) -> str | None:
        state = main.CameraWatchdogState(observed_at=observed_at)
        return main._camera_watchdog_reason(
            self.camera,
            stat,
            state,
            now_monotonic=100.0,
            now_utc=self.now,
            stall_seconds=45.0,
            startup_grace_seconds=90.0,
        )

    def test_requests_restart_when_frames_are_stale(self) -> None:
        stat = {
            "enabled": True,
            "running": True,
            "stream_connected": True,
            "last_frame_at": (self.now - timedelta(seconds=46)).isoformat(),
        }
        self.assertEqual(self.reason(stat), "frames_stalled")

    def test_allows_recent_frame(self) -> None:
        stat = {
            "enabled": True,
            "running": True,
            "stream_connected": True,
            "last_frame_at": (self.now - timedelta(seconds=10)).isoformat(),
        }
        self.assertIsNone(self.reason(stat))

    def test_requests_restart_when_worker_never_produces_a_frame(self) -> None:
        stat = {
            "enabled": True,
            "running": True,
            "stream_connected": False,
            "last_frame_at": None,
        }
        self.assertEqual(self.reason(stat), "no_initial_frame")

    def test_does_not_restart_during_startup_grace(self) -> None:
        stat = {
            "enabled": True,
            "running": True,
            "stream_connected": False,
            "last_frame_at": None,
        }
        self.assertIsNone(self.reason(stat, observed_at=20.0))

    def test_does_not_restart_disabled_or_file_camera(self) -> None:
        disabled = {"enabled": False, "running": True}
        self.assertIsNone(self.reason(disabled))

        file_camera = CameraRecord(
            id="file-camera",
            name="File camera",
            location="Test",
            rtsp_url="file:///data/test.mp4",
            enabled=1,
        )
        state = main.CameraWatchdogState(observed_at=0.0)
        self.assertIsNone(
            main._camera_watchdog_reason(
                file_camera,
                {"enabled": True, "running": False},
                state,
                now_monotonic=100.0,
                now_utc=self.now,
                stall_seconds=45.0,
                startup_grace_seconds=90.0,
            )
        )


class CameraWatchdogBackoffTest(TestCase):
    def test_backoff_grows_and_is_capped(self) -> None:
        old_base = main.settings.ai_watchdog_backoff_seconds
        old_max = main.settings.ai_watchdog_max_backoff_seconds
        try:
            main.settings.ai_watchdog_backoff_seconds = 30.0
            main.settings.ai_watchdog_max_backoff_seconds = 300.0
            state = main.CameraWatchdogState(consecutive_restarts=1)
            self.assertEqual(main._camera_watchdog_backoff(state), 30.0)
            state.consecutive_restarts = 3
            self.assertEqual(main._camera_watchdog_backoff(state), 120.0)
            state.consecutive_restarts = 20
            self.assertEqual(main._camera_watchdog_backoff(state), 300.0)
        finally:
            main.settings.ai_watchdog_backoff_seconds = old_base
            main.settings.ai_watchdog_max_backoff_seconds = old_max


class CameraWatchdogRestartTest(IsolatedAsyncioTestCase):
    async def test_recycles_only_the_stalled_camera_and_records_recovery(self) -> None:
        camera = CameraRecord(
            id="cam-restart",
            name="Restart camera",
            location="Test",
            rtsp_url="rtsp://127.0.0.1:8554/nvr-channel",
            nvr_id="nvr-id",
            channel=4,
            stream_key="nvr-id_4",
            enabled=1,
        )

        class FakeWorker:
            def __init__(self) -> None:
                self.enabled = True
                self.stopped = False

            def set_enabled(self, enabled: bool) -> None:
                self.enabled = enabled

            def stop(self) -> None:
                self.stopped = True

        old_worker = FakeWorker()
        new_worker = SimpleNamespace()
        main.workers[camera.id] = old_worker
        state = main.CameraWatchdogState(observed_at=0.0)

        async def initialize(record: CameraRecord):
            main.workers[record.id] = new_worker
            return new_worker

        try:
            with (
                patch.object(
                    main.database, "get_camera", return_value=asdict(camera)
                ),
                patch.object(
                    main, "remove_go2rtc_stream", new_callable=AsyncMock
                ) as remove_stream,
                patch.object(
                    main, "ensure_nvr_source_stream", new_callable=AsyncMock
                ) as ensure_source,
                patch.object(
                    main,
                    "initialize_camera_worker",
                    new=AsyncMock(side_effect=initialize),
                ),
                patch.object(main.asyncio, "sleep", new_callable=AsyncMock),
            ):
                await main._restart_stalled_camera(
                    camera, "frames_stalled", state
                )

            self.assertFalse(old_worker.enabled)
            self.assertTrue(old_worker.stopped)
            self.assertIs(main.workers[camera.id], new_worker)
            self.assertEqual(
                [call.args[0] for call in remove_stream.await_args_list],
                [camera.id, camera.stream_key],
            )
            ensure_source.assert_awaited_once()
            self.assertEqual(state.restart_count, 1)
            self.assertEqual(state.last_restart_reason, "frames_stalled")
            self.assertEqual(state.last_restart_result, "success")
            self.assertFalse(state.restarting)
        finally:
            main.workers.pop(camera.id, None)
