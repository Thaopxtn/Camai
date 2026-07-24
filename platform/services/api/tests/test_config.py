from app.config import Settings
from app.schemas import LoginRequest


def test_csv_host_and_origin_environment_values(monkeypatch) -> None:
    monkeypatch.setenv("ALLOWED_HOSTS", "localhost,127.0.0.1,camai.local")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:8090,http://127.0.0.1:8090")
    loaded = Settings(_env_file=None)
    assert loaded.allowed_hosts == ["localhost", "127.0.0.1", "camai.local"]
    assert loaded.allowed_origins == ["http://localhost:8090", "http://127.0.0.1:8090"]


def test_default_bootstrap_email_is_accepted_by_login_schema(monkeypatch) -> None:
    monkeypatch.delenv("BOOTSTRAP_ADMIN_EMAIL", raising=False)
    loaded = Settings(_env_file=None)
    login = LoginRequest(email=loaded.bootstrap_admin_email, password="valid-password")
    assert login.email == "admin@camai.vn"
