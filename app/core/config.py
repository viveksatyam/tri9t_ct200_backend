from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Tri9T CT-200 QA Backend"
    database_url: str = "sqlite:///./ct200.db"
    generated_store_dir: Path = Path("./generated_output")

    llm_provider: str = "mock"
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_model: str = "llama-3.3-70b-versatile"
    llm_max_retries: int = 2

    ocr_enabled: bool = True
    ocr_min_text_chars: int = 80

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache

def get_settings() -> Settings:
    return Settings()
