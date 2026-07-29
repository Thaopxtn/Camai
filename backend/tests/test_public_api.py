from unittest import TestCase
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

    def test_only_registered_camera_ids_can_open_player(self) -> None:
        with patch.object(
            main.database,
            "list_cameras",
            return_value=[self.camera],
        ):
            self.assertTrue(main._camera_id_is_registered("cam_test"))
            self.assertFalse(main._camera_id_is_registered("rtsp://attacker"))
