"""Application configuration loaded from environment variables / .env."""

from functools import lru_cache
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_db: str = "askdb"
    db_host: str = "localhost"
    db_port: int = 5432

    reader_db_user: str = "askdb_reader"
    reader_db_password: str = ""

    logger_db_user: str = "askdb_logger"
    logger_db_password: str = ""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    query_timeout_seconds: int = 5
    max_result_rows: int = 200
    rate_limit_per_minute: int = 10

    def reader_database_url(self) -> str:
        user = quote_plus(self.reader_db_user)
        password = quote_plus(self.reader_db_password)
        dbname = quote_plus(self.postgres_db)
        return (
            f"postgresql+psycopg://{user}:{password}"
            f"@{self.db_host}:{self.db_port}/{dbname}"
        )

    def logger_database_url(self) -> str:
        user = quote_plus(self.logger_db_user)
        password = quote_plus(self.logger_db_password)
        dbname = quote_plus(self.postgres_db)
        return (
            f"postgresql+psycopg://{user}:{password}"
            f"@{self.db_host}:{self.db_port}/{dbname}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
