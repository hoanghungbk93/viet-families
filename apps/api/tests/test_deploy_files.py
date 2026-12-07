import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
BACKUP = DEPLOY / "backup.sh"


def run_backup(**env: str) -> subprocess.CompletedProcess[str]:
    # Môi trường sạch: không thừa hưởng AGE_RECIPIENT/BACKUP_REMOTE của máy chạy test.
    return subprocess.run(
        ["bash", str(BACKUP)], env={"PATH": "/usr/bin:/bin", **env}, capture_output=True, text=True, timeout=30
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
    for needle in ("Email", "Tên hiển thị", "Dữ liệu Nhà", "Token thiết bị", "Không có quảng cáo", "14 ngày", "Thành viên đã rời"):
        assert needle in privacy


def test_env_example_has_every_compose_secret() -> None:
    example = (DEPLOY / ".env.example").read_text()
    for name in ("POSTGRES_PASSWORD", "REDIS_PASSWORD", "JWT_SECRET", "OTP_SECRET", "API_DOMAIN", "ADMIN_DOMAIN", "APNS_KEY_FILE"):
        assert f"\n{name}=" in "\n" + example
