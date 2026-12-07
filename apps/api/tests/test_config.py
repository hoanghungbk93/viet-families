import json
import logging

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import configure_logging

GOOD = "a" * 40
OTHER = "b" * 40


def test_prod_guard_rejects_weak_secrets():
    with pytest.raises(ValidationError):
        Settings(env="prod", jwt_secret="change-me", otp_secret="x" * 40, email_provider="smtp")
    with pytest.raises(ValidationError):
        Settings(env="prod", jwt_secret=GOOD, otp_secret=GOOD, email_provider="smtp")


def test_prod_guard_rejects_mock_email():
    with pytest.raises(ValidationError):
        Settings(env="prod", jwt_secret=GOOD, otp_secret=OTHER, email_provider="mock")


def test_prod_guard_accepts_strong_config():
    s = Settings(env="prod", jwt_secret=GOOD, otp_secret=OTHER, email_provider="smtp")
    assert s.access_token_minutes == 30


def test_log_is_json(capsys):
    configure_logging("prod")
    logging.getLogger("t").info("xin chào")
    line = capsys.readouterr().out.strip().splitlines()[-1]
    data = json.loads(line)
    assert {"level", "msg", "logger", "ts"} <= data.keys()
    assert data["msg"] == "xin chào"
