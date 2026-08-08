from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from app import main


class PublicApiTest(TestCase):
    camera = {
        "id": "cam_test",
        "name": "Gate",
        "location": "Entrance",
        "rtsp_url": "rtsp://admin:secret@nvr.invalid/live",
    }

    def test_camera_endpoints_do_not_return_rtsp_credentials(self) -> None:
        with patch.object(
            main.database,
            "list_cameras",
            return_value=[self.camera],
        ):
            camera_payload = main.get_cameras()
            config_payload = main.public_config()

        serialized = repr((camera_payload, config_payload))
        self.assertNotIn("rtsp_url", serialized)
        self.assertNotIn("admin", serialized)
        self.assertNotIn("secret", serialized)

    def test_go2rtc_http_api_is_not_publicly_proxied(self) -> None:
        proxy_route = next(
            route
            for route in main.app.routes
            if getattr(route, "path", None) == "/go2rtc/{path:path}"
        )

        self.assertEqual(proxy_route.methods, {"GET"})

class PlayerAccessTest(IsolatedAsyncioTestCase):
    """Chỉ mã camera có thật mới mở được trình phát.

    Đây là chốt chặn chống SSRF: nếu nhận bừa giá trị `src`, kẻ tấn công đưa
    được một URL bất kỳ vào và biến proxy thành cầu đi tới mạng nội bộ.
    """

    camera = PublicApiTest.camera

    async def test_only_registered_camera_ids_can_open_player(self) -> None:
        # Hàm này giờ tra theo khoá chính (get_camera) thay vì quét cả bảng, và
        # là coroutine vì truy vấn SQLite được đẩy sang luồng khác.
        def fake_get_camera(camera_id: str):
            return self.camera if camera_id == self.camera["id"] else None

        with patch.object(main.database, "get_camera", new=fake_get_camera):
            self.assertTrue(await main._camera_id_is_registered("cam_test"))
            self.assertFalse(await main._camera_id_is_registered("rtsp://attacker"))
            self.assertFalse(await main._camera_id_is_registered(""))
            self.assertFalse(await main._camera_id_is_registered(None))
