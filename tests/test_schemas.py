from unittest import TestCase

from pydantic import ValidationError

from app.schemas import CameraCreate, camera_to_public


class CameraSchemaTest(TestCase):
    def test_public_camera_never_contains_rtsp_url(self) -> None:
        public = camera_to_public(
            {
                "id": "cam_test",
                "name": "Gate",
                "location": "Entrance",
                "rtsp_url": "rtsp://user:secret@nvr.invalid/live",
            }
        )

        self.assertNotIn("rtsp_url", public)
        self.assertEqual(public["source_type"], "network")
        self.assertEqual(public["source_label"], "RTSP")

    def test_public_file_camera_only_exposes_file_name(self) -> None:
        public = camera_to_public(
            {
                "id": "cam_file",
                "name": "Test",
                "location": "Lab",
                "rtsp_url": "file:///data/videos/example.mp4",
            }
        )

        self.assertEqual(public["source_type"], "file")
        self.assertEqual(public["source_label"], "example.mp4")

    def test_camera_create_rejects_unknown_fields_and_non_rtsp_urls(self) -> None:
        with self.assertRaises(ValidationError):
            CameraCreate(
                name="Gate",
                location="Entrance",
                rtsp_url="file:///etc/passwd",
                unexpected=True,
            )
