from functools import lru_cache
from typing import Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

WEAK_MARK = "change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "dev"
    database_url: str = "postgresql+asyncpg://giadinh:giadinh@127.0.0.1:5436/giadinh"
    redis_url: str = "redis://127.0.0.1:6383/0"

    jwt_secret: str = "change-me"
    otp_secret: str = "change-me-otp"
    access_token_minutes: int = 30
    refresh_token_days: int = 30

    rate_limit_auth_per_minute: int = 60
    rate_limit_user_per_minute: int = 120
    login_fail_threshold: int = 10
    login_fail_window_seconds: int = 900
    trusted_proxies: list[str] = []

    email_provider: str = "mock"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = ""

    expo_access_token: str = ""
    apns_key_path: str = ""
    apns_key_id: str = ""
    apns_team_id: str = ""
    apns_bundle_id: str = ""
    apns_host: str = "https://api.push.apple.com"

    @model_validator(mode="after")
    def _prod_guard(self) -> Self:
        if self.env != "prod":
            return self
        for name in ("jwt_secret", "otp_secret"):
            value = getattr(self, name)
            if len(value) < 32 or WEAK_MARK in value:
                raise ValueError(f"{name} yếu: cần >= 32 ký tự và không chứa '{WEAK_MARK}'")
        if self.jwt_secret == self.otp_secret:
            raise ValueError("jwt_secret và otp_secret phải khác nhau")
        if self.email_provider == "mock":
            raise ValueError("email_provider không được là 'mock' ở prod")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
