"""Application settings, read from SGMEM_* environment variables and .env."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SGMEM_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://sgmem:sgmem@localhost:5432/sgmem"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    healthz_db_timeout_s: float = 2.0


def get_settings() -> Settings:
    """Build settings fresh each call (no caching) so tests can set env vars."""
    return Settings()
