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
            # 2,5 giây. Điều cần bắt là khởi động CHỜ MẠNG — trước đây lifespan
            # await một yêu cầu HTTP tới go2rtc, riêng phần chờ kết nối đã 4
            # giây, nên ngưỡng 2,5s vẫn bắt gọn lỗi đó.
            # Đã nới hai lần vì đỏ OAN, không phải vì mã hỏng: 0,25s -> 1s (vòng
            # lặp bị chặn 0,22s bởi khởi tạo đồng bộ khi 5 tiến trình suy luận
            # đang chạy), rồi 1s -> 2,5s (2026-08-09, đỏ đúng lúc container vừa
            # dựng lại; chạy riêng và 4 lần chạy sau đều xanh).
            # Một kiểm thử hay kêu nhầm thì lâu dần bị bỏ qua, và đó mới là
            # cách thật sự mất đi lớp bảo vệ này.
            context = main.lifespan(main.app)
            await asyncio.wait_for(context.__aenter__(), timeout=2.5)
            try:
                await asyncio.wait_for(
                    registration_started.wait(),
                    timeout=2.5,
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
