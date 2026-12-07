import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
BACKUP = DEPLOY / "backup.sh"


def run_backup(**env: str) -> subprocess.CompletedProcess[str]:
    # Môi trường sạch: không thừa hưởng AGE_RECIPIENT/BACKUP_REMOTE của máy chạy test.
    return subprocess.run(
        ["bash", str(BACKUP)], env={"PATH": "/usr/bin:/bin", "BACKUP_ENV": "/nonexistent", **env}, capture_output=True, text=True, timeout=30
    )


@pytest.mark.parametrize(
    ("env", "missing"),
    [
        ({}, "AGE_RECIPIENT"),
        ({"BACKUP_REMOTE": "/tmp/x"}, "AGE_RECIPIENT"),
        ({"AGE_RECIPIENT": "age1abc"}, "BACKUP_REMOTE"),
    ],
)
def test_backup_requires_variables(env: dict[str, str], missing: str) -> None:
    result = run_backup(**env)
    assert result.returncode != 0
    assert f"thiếu biến {missing}" in result.stderr


def test_backup_syntax_and_retention() -> None:
    assert subprocess.run(["bash", "-n", str(BACKUP)]).returncode == 0
    text = BACKUP.read_text()
    assert 'KEEP="${KEEP:-14}"' in text
    assert "set -euo pipefail" in text


def test_public_pages_state_required_facts() -> None:
    for name in ("privacy", "terms", "support"):
        html = (DEPLOY / "public" / f"{name}.html").read_text()
        assert 'lang="vi"' in html
        assert "<script" not in html and "http://" not in html and "https://" not in html
    privacy = (DEPLOY / "public" / "privacy.html").read_text()
    for needle in ("Email", "Tên hiển thị", "Dữ liệu Nhà", "Token thiết bị", "Không có quảng cáo", "14 ngày", "Thành viên đã rời", "Nhật ký thao tác", "12 tháng"):
        assert needle in privacy


def test_env_example_has_every_compose_secret() -> None:
    example = (DEPLOY / ".env.example").read_text()
    for name in ("POSTGRES_PASSWORD", "REDIS_PASSWORD", "JWT_SECRET", "OTP_SECRET", "API_DOMAIN", "ADMIN_DOMAIN", "APNS_KEY_FILE"):
        assert f"\n{name}=" in "\n" + example


def test_backup_reads_env_file_safely(tmp_path: Path) -> None:
    marker = tmp_path / "pwned"
    envfile = tmp_path / "backup.env"
    envfile.write_text(f"AGE_RECIPIENT=age1abc\nEVIL=$(touch {marker})\nBACKUP_REMOTE=a&b <c>\n")
    # BACKUP_DIR tạm và PG_DUMP_CMD=false: dù máy có age/rclone, test không bao giờ chạy sao lưu thật.
    result = run_backup(BACKUP_ENV=str(envfile), PATH="/usr/bin:/bin", BACKUP_DIR=str(tmp_path / "bk"), PG_DUMP_CMD="false")
    assert not marker.exists()
    assert "thiếu biến" not in result.stderr  # đã đọc được cả hai khoá từ file


def test_env_example_secrets_in_urls_are_hex() -> None:
    example = (DEPLOY / ".env.example").read_text()
    assert "openssl rand -hex 24" in example
    assert "openssl rand -base64" in example  # chỉ dành cho JWT/OTP
    before_pw = example.split("POSTGRES_PASSWORD=")[0]
    assert before_pw.rstrip().splitlines()[-1].startswith("# Sinh: openssl rand -hex")


def test_compose_bounds_logs_and_gates_worker() -> None:
    compose = (DEPLOY / "docker-compose.yml").read_text()
    assert compose.count("logging: *default_logging") == 5
    assert "api: {condition: service_healthy}" in compose


def test_privacy_names_processors_and_ip() -> None:
    privacy = (DEPLOY / "public" / "privacy.html").read_text()
    for needle in ("Expo", "APNs", "SMTP", "Địa chỉ IP", "Không bán dữ liệu"):
        assert needle in privacy
    assert "chia sẻ dữ liệu cho bên khác" not in privacy


def test_uv_version_matches_between_dockerfile_and_ci() -> None:
    import re

    root = DEPLOY.parent
    docker = re.search(r"astral-sh/uv:(\S+) ", (root / "apps/api/Dockerfile").read_text())
    ci = re.search(r'version: "([^"]+)"', (root / ".github/workflows/api.yml").read_text())
    assert docker and ci
    assert docker.group(1) == ci.group(1) == "0.13.13"
