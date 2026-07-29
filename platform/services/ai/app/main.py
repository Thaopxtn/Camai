from __future__ import annotations

import logging
import multiprocessing as mp
import signal
import time

import httpx

from .config import settings
from .worker import CameraWorker


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
LOGGER = logging.getLogger("camai.ai")


def run_camera(camera: dict, ai_config: dict) -> None:
    CameraWorker(camera, ai_config).run()


class Supervisor:
    def __init__(self) -> None:
        self.children: dict[str, mp.Process] = {}
        self.stopping = False

    def stop(self, *_args) -> None:
        self.stopping = True

    def sync(self, cameras: list[dict], ai_config: dict) -> None:
        desired = {item["id"]: item for item in cameras if item.get("enabled") and item.get("ai_enabled")}
        
        # If config changed significantly, we restart everything
        if getattr(self, "current_config", None) != ai_config:
            self.current_config = ai_config
            for process in self.children.values():
                if process.is_alive():
                    process.terminate()
            
        for camera_id, process in list(self.children.items()):
            if camera_id not in desired or not process.is_alive():
                if process.is_alive():
                    process.terminate()
                process.join(timeout=5)
                self.children.pop(camera_id, None)
        for camera_id, camera in desired.items():
            if camera_id not in self.children:
                process = mp.Process(target=run_camera, args=(camera, ai_config), name=f"camera-{camera_id}", daemon=False)
                process.start()
                self.children[camera_id] = process

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        client = httpx.Client(base_url=settings.camai_api_url, timeout=10)
        while not self.stopping:
            try:
                cam_resp = client.get("/ingest/cameras", headers={"X-CamAI-Token": settings.internal_ai_token})
                cam_resp.raise_for_status()
                conf_resp = client.get("/ingest/config", headers={"X-CamAI-Token": settings.internal_ai_token})
                conf_resp.raise_for_status()
                self.sync(cam_resp.json(), conf_resp.json())
            except Exception:
                LOGGER.exception("Unable to synchronize camera workers")
            for _ in range(30):
                if self.stopping:
                    break
                time.sleep(1)
        client.close()
        for process in self.children.values():
            process.terminate()
        for process in self.children.values():
            process.join(timeout=5)


if __name__ == "__main__":
    mp.set_start_method("spawn")
    Supervisor().run()
