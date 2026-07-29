from unittest import TestCase

from app.main import app


class RouteOrderTest(TestCase):
    def test_timeline_route_precedes_static_mount(self) -> None:
        timeline_index = next(
            index
            for index, route in enumerate(app.routes)
            if getattr(route, "path", None) == "/api/cameras/timeline"
        )
        static_mount_index = next(
            index
            for index, route in enumerate(app.routes)
            if getattr(route, "name", None) == "static"
        )

        self.assertLess(timeline_index, static_mount_index)
