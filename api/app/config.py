from __future__ import annotations
import os
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    llm_mode: str = "mock"  # mock | live
    expedia_mode: str = "mock"  # mock | live
    expedia_api_key: str | None = None
    expedia_mcp_base_url: str = "http://localhost:9900"
    expedia_fallback_to_mock: bool = True
    database_url: str = "sqlite:///./data/concierge.db"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    log_level: str = "INFO"
    app_version: str = "0.1.0"

    @property
    def effective_llm_mode(self) -> str:
        return "live" if self.llm_mode == "live" and self.deepseek_api_key else "mock"

    @property
    def effective_expedia_mode(self) -> str:
        return "live" if self.expedia_mode == "live" and self.expedia_api_key else "mock"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
