from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(default="https://api.deepseek.com", alias="DEEPSEEK_BASE_URL")
    deepseek_model: str = Field(default="deepseek-v4-flash", alias="DEEPSEEK_MODEL")
    app_data_dir: Path = Field(default=Path("../data"), alias="APP_DATA_DIR")
    app_cors_origins: str = Field(
        default="http://127.0.0.1:5173,http://localhost:5173",
        alias="APP_CORS_ORIGINS",
    )
    max_analysis_files: int = Field(default=180, alias="MAX_ANALYSIS_FILES")
    max_file_bytes: int = Field(default=120_000, alias="MAX_FILE_BYTES")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def data_dir(self) -> Path:
        return self.app_data_dir.resolve()

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.app_cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "repos").mkdir(parents=True, exist_ok=True)
    return settings
