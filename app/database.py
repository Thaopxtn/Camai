from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


@dataclass(frozen=True, slots=True)
class EventRecord:
    plate: str
    display_plate: str
    ocr_confidence: float
    detection_confidence: float
    captured_at: str
    camera: str
    location: str
    vehicle_type: str
    image_path: str
    plate_image_path: str


@dataclass(frozen=True, slots=True)
class CameraRecord:
    id: str
    name: str
    location: str
    rtsp_url: str
    nvr_id: str | None = None
    channel: int | None = None
    stream_key: str | None = None
    # Bật/tắt AI cho riêng camera này; lưu vào DB nên giữ được sau khi khởi động lại.
    enabled: int = 1
    # "high" = luồng chính, "sub" = luồng phụ. PHẢI lưu lại: khi dựng lại URL
    # RTSP lúc sửa chữa mà không biết luồng nào thì camera bị đổi độ nét ngầm.
    quality: str = "high"
    # Toạ độ để ghim lên bản đồ. Để trống khi chưa khảo sát vị trí thật.
    latitude: float | None = None
    longitude: float | None = None
    # Vùng nhận diện: JSON danh sách điểm [[x,y],...] theo TỈ LỆ 0-1 của khung
    # hình, nên không phụ thuộc độ phân giải. Để trống = nửa dưới khung hình.
    roi_polygon: str | None = None
    ignore_polygons: str | None = None


@dataclass(frozen=True, slots=True)
class NvrRecord:
    id: str
    name: str
    vendor: str
    host: str
    http_port: int
    tcp_port: int
    rtsp_port: int
    username: str
    password: str
    status: str = "offline"
    last_seen_at: str | None = None



class EventDatabase:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._lock, self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plate TEXT NOT NULL,
                    display_plate TEXT NOT NULL,
                    ocr_confidence REAL NOT NULL,
                    detection_confidence REAL NOT NULL,
                    captured_at TEXT NOT NULL,
                    camera TEXT NOT NULL,
                    location TEXT NOT NULL,
                    vehicle_type TEXT NOT NULL,
                    image_path TEXT NOT NULL,
                    plate_image_path TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_captured_at
                    ON events(captured_at DESC);
                CREATE INDEX IF NOT EXISTS idx_events_plate
                    ON events(plate);
                
                CREATE TABLE IF NOT EXISTS cameras (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    location TEXT NOT NULL,
                    rtsp_url TEXT NOT NULL,
                    nvr_id TEXT,
                    channel INTEGER,
                    stream_key TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1
                );
                
                CREATE TABLE IF NOT EXISTS nvrs (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    host TEXT NOT NULL,
                    http_port INTEGER NOT NULL,
                    tcp_port INTEGER NOT NULL,
                    rtsp_port INTEGER NOT NULL,
                    username TEXT NOT NULL,
                    password TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                
                CREATE TABLE IF NOT EXISTS camera_health_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    camera_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_health_camera_time
                    ON camera_health_logs(camera_id, timestamp);
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            # Safe migrations for existing cameras table
            for col in [
                "nvr_id TEXT",
                "channel INTEGER",
                "stream_key TEXT",
                "enabled INTEGER NOT NULL DEFAULT 1",
                "quality TEXT NOT NULL DEFAULT 'high'",
                "latitude REAL",
                "longitude REAL",
                "roi_polygon TEXT",
                # Vùng BỎ QUA: nhiều đa giác, để loại chữ in chìm
                # (tên camera, đồng hồ) khỏi khâu nhận diện biển.
                "ignore_polygons TEXT",
            ]:
                try:
                    connection.execute(f"ALTER TABLE cameras ADD COLUMN {col}")
                except sqlite3.OperationalError:
                    pass
            for col in ["last_seen_at TEXT"]:
                try:
                    connection.execute(f"ALTER TABLE nvrs ADD COLUMN {col}")
                except sqlite3.OperationalError:
                    pass

    def insert(self, event: EventRecord) -> int:
        values = asdict(event)
        columns = ", ".join(values)
        placeholders = ", ".join(f":{name}" for name in values)
        with self._lock, self._connection() as connection:
            cursor = connection.execute(
                f"INSERT INTO events ({columns}) VALUES ({placeholders})", values
            )
            return int(cursor.lastrowid)

    def list_events(
        self,
        *,
        search: str = "",
        date_from: str = "",
        date_to: str = "",
        camera: str = "",
        vehicle_type: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        parameters: dict[str, Any] = {"limit": limit, "offset": offset}
        if search:
            clauses.append("plate LIKE :search")
            parameters["search"] = f"%{search}%"
        if date_from:
            clauses.append("captured_at >= :date_from")
            parameters["date_from"] = date_from
        if date_to:
            clauses.append("captured_at <= :date_to")
            parameters["date_to"] = date_to
        if camera:
            clauses.append("camera = :camera")
            parameters["camera"] = camera
        if vehicle_type:
            clauses.append("vehicle_type = :vehicle_type")
            parameters["vehicle_type"] = vehicle_type

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM events
                {where}
                ORDER BY captured_at DESC, id DESC
                LIMIT :limit OFFSET :offset
                """,
                parameters,
            ).fetchall()
            total = connection.execute(
                f"SELECT COUNT(*) AS count FROM events {where}", parameters
            ).fetchone()["count"]

        return {"items": [dict(row) for row in rows], "total": int(total)}

    def stats(
        self,
        today_start: str = "0000",
        tomorrow_start: str = "9999",
    ) -> dict[str, int]:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(
                        CASE WHEN captured_at >= :today_start
                                  AND captured_at < :tomorrow_start
                             THEN 1 ELSE 0 END
                    ) AS today,
                    COUNT(DISTINCT plate) AS unique_plates
                FROM events
                """,
                {
                    "today_start": today_start,
                    "tomorrow_start": tomorrow_start,
                },
            ).fetchone()
        return {
            "total": int(row["total"] or 0),
            "today": int(row["today"] or 0),
            "unique_plates": int(row["unique_plates"] or 0),
        }

    def clear_events(self) -> None:
        with self._lock, self._connection() as connection:
            connection.execute("DELETE FROM events")

    def add_health_log(
        self,
        camera_id: str,
        status: str,
        timestamp: str,
    ) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                """
                INSERT INTO camera_health_logs (camera_id, timestamp, status)
                VALUES (:camera_id, :timestamp, :status)
                """,
                {
                    "camera_id": camera_id,
                    "timestamp": timestamp,
                    "status": status,
                },
            )

    def get_health_timeline(
        self,
        camera_id: str,
        date_from: str,
    ) -> list[dict[str, Any]]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                """
                SELECT timestamp, status
                FROM camera_health_logs
                WHERE camera_id = :camera_id AND timestamp >= :date_from
                ORDER BY timestamp ASC, id ASC
                """,
                {"camera_id": camera_id, "date_from": date_from},
            ).fetchall()
        return [dict(row) for row in rows]

    def latest_for_plate(self, plate: str) -> dict[str, Any] | None:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM events
                WHERE plate = ?
                ORDER BY captured_at DESC, id DESC
                LIMIT 1
                """,
                (plate,),
            ).fetchone()
        return dict(row) if row else None

    def add_camera(self, camera: CameraRecord) -> None:
        values = asdict(camera)
        with self._lock, self._connection() as connection:
            connection.execute(
                """
                INSERT INTO cameras
                    (id, name, location, rtsp_url, nvr_id, channel, stream_key,
                     enabled, quality, latitude, longitude, roi_polygon,
                     ignore_polygons)
                VALUES
                    (:id, :name, :location, :rtsp_url, :nvr_id, :channel, :stream_key,
                     :enabled, :quality, :latitude, :longitude, :roi_polygon,
                     :ignore_polygons)
                """,
                values
            )

    def list_cameras(self) -> list[dict[str, Any]]:
        with self._lock, self._connection() as connection:
            rows = connection.execute("SELECT * FROM cameras ORDER BY name ASC").fetchall()
            return [dict(row) for row in rows]

    def delete_camera(self, camera_id: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))

    def get_camera(self, camera_id: str) -> dict[str, Any] | None:
        with self._lock, self._connection() as connection:
            row = connection.execute("SELECT * FROM cameras WHERE id = ?", (camera_id,)).fetchone()
            return dict(row) if row else None

    def add_nvr(self, nvr: NvrRecord) -> None:
        values = asdict(nvr)
        with self._lock, self._connection() as connection:
            connection.execute(
                """
                INSERT INTO nvrs (id, name, vendor, host, http_port, tcp_port, rtsp_port, username, password, status, last_seen_at)
                VALUES (:id, :name, :vendor, :host, :http_port, :tcp_port, :rtsp_port, :username, :password, :status, :last_seen_at)
                """,
                values
            )

    def list_nvrs(self) -> list[dict[str, Any]]:
        with self._lock, self._connection() as connection:
            rows = connection.execute("SELECT * FROM nvrs ORDER BY name ASC").fetchall()
            return [dict(row) for row in rows]

    def delete_nvr(self, nvr_id: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute("DELETE FROM nvrs WHERE id = ?", (nvr_id,))

    def get_nvr(self, nvr_id: str) -> dict[str, Any] | None:
        with self._lock, self._connection() as connection:
            row = connection.execute("SELECT * FROM nvrs WHERE id = ?", (nvr_id,)).fetchone()
            return dict(row) if row else None

    def update_nvr_status(self, nvr_id: str, status: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE nvrs SET status = ?, last_seen_at = ? WHERE id = ?",
                (
                    status,
                    datetime.now(timezone.utc).isoformat(timespec="seconds")
                    if status == "online"
                    else None,
                    nvr_id,
                ),
            )

    def update_nvr(self, nvr_id: str, changes: dict[str, Any]) -> None:
        """Cập nhật một phần bản ghi NVR; bỏ qua khóa không hợp lệ."""
        allowed = {
            "name", "vendor", "host", "http_port", "tcp_port",
            "rtsp_port", "username", "password",
        }
        fields = {k: v for k, v in changes.items() if k in allowed}
        if not fields:
            return
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        with self._lock, self._connection() as connection:
            connection.execute(
                f"UPDATE nvrs SET {assignments} WHERE id = :id",
                {**fields, "id": nvr_id},
            )

    def update_camera(self, camera_id: str, changes: dict[str, Any]) -> None:
        allowed = {
            "name", "location", "rtsp_url", "channel", "stream_key", "enabled",
            "quality", "latitude", "longitude", "roi_polygon",
            "ignore_polygons",
        }
        fields = {k: v for k, v in changes.items() if k in allowed}
        if not fields:
            return
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        with self._lock, self._connection() as connection:
            connection.execute(
                f"UPDATE cameras SET {assignments} WHERE id = :id",
                {**fields, "id": camera_id},
            )

    def count_cameras_by_nvr(self) -> dict[str, int]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT nvr_id, COUNT(*) AS total FROM cameras "
                "WHERE nvr_id IS NOT NULL GROUP BY nvr_id"
            ).fetchall()
            return {row["nvr_id"]: int(row["total"]) for row in rows}

    # ------------------------------------------------------------ Cài đặt chạy
    # Chỉ lưu tham số NGƯỜI DÙNG đã đổi. Không có bản ghi = dùng giá trị mặc
    # định/biến môi trường, nên nâng cấp phần mềm vẫn đổi được mặc định.
    def get_settings_overrides(self) -> dict[str, str]:
        with self._lock, self._connection() as connection:
            return {
                row[0]: row[1]
                for row in connection.execute("SELECT key, value FROM app_settings")
            }

    def set_setting_override(self, key: str, value: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def clear_setting_override(self, key: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute("DELETE FROM app_settings WHERE key = ?", (key,))
