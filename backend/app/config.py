"""Application settings, read from environment variables."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    n8n_webhook_base_url: str
    # SecretStr keeps the value out of logs and error messages.
    workflow_secret: SecretStr
    token_encryption_key: SecretStr
    # Leave the client ID empty to run without email.
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_redirect_uri: str = "http://localhost:8000/oauth/google/callback"
    # An analysis with no result after this long is marked as failed.
    analysis_timeout_minutes: int = 15
    delivery_timeout_minutes: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
