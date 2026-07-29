import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from app import main


class LifespanTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        main.workers.clear()

    async def asyncTearDown(self) -> None:
        main.workers.clear()

    async def test_lifespan_does_not_wait_for_camera_registration(self) -> None:
        camera = {
            "id": "cam_test",
            "name": "Test camera",
            "location": "Test",
            "rtsp_url": "rtsp://example.invalid/live",
        }
        registration_started = asyncio.Event()
        keep_registration_pending = asyncio.Event()

        async def slow_registration(camera_id: str, rtsp_url: str) -> None:
            registration_started.set()
            await keep_registration_pending.wait()

        with (
            patch.object(main.database, "list_cameras", return_value=[camera]),
            patch.object(
                main,
                "register_camera_to_go2rtc",
                new=slow_registration,
            ),
        ):
            context = main.lifespan(main.app)
            await asyncio.wait_for(context.__aenter__(), timeout=0.25)
            try:
                await asyncio.wait_for(
                    registration_started.wait(),
                    timeout=0.25,
                )
            finally:
                await context.__aexit__(None, None, None)

    async def test_initialize_camera_worker_wires_named_dependencies(self) -> None:
        camera = SimpleNamespace(
            id="cam_test",
            rtsp_url="rtsp://example.invalid/live",
        )
        captured: dict[str, object] = {}

        class FakeWorker:
            def __init__(
                self,
                *,
                settings,
                processor,
                camera,
                vehicle_detector,
            ) -> None:
                captured.update(
                    settings=settings,
                    processor=processor,
                    camera=camera,
                    vehicle_detector=vehicle_detector,
                )

            def start(self) -> None:
                captured["started"] = True

        async def no_registration(camera_id: str, rtsp_url: str) -> None:
            return None

        with (
            patch.object(main, "register_camera_to_go2rtc", new=no_registration),
            patch.object(main, "RecognitionWorker", new=FakeWorker),
        ):
            worker = await main.initialize_camera_worker(camera)

        self.assertIsInstance(worker, FakeWorker)
        self.assertIs(captured["settings"], main.settings)
        self.assertIs(captured["processor"], main.processor)
        self.assertIs(captured["camera"], camera)
        self.assertIs(captured["vehicle_detector"], main.vehicle_detector)
        self.assertTrue(captured["started"])
