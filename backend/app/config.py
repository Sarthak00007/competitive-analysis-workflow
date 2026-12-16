"""Application settings, read from environment variables."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    n8n_webhook_url: str
    # SecretStr keeps the value out of logs and error messages.
    workflow_secret: SecretStr
    # An analysis with no result after this long is marked as failed.
    analysis_timeout_minutes: int = 10


@lru_cache
def get_settings() -> Settings:
    return Settings()
