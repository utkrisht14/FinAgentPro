from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    mode: Literal["demo", "live"] = Field("demo", validation_alias="FINSIGHT_MODE")
    data_dir: Path = Field(Path("runtime"), validation_alias="FINSIGHT_DATA_DIR")
    sec_user_agent: str = ""
    llm_provider: Literal["ollama", "openai"] = "ollama"
    llm_model: str = "qwen3:8b"
    chat_model: str = ""  # Research chat only; empty means llm_model.
    openai_api_key: str = Field("", repr=False)
    llm_api_key: str = Field("", repr=False)
    ollama_base_url: str = "http://localhost:11434"
    fred_api_key: str = Field("", repr=False)
    pinecone_api_key: str = Field("", repr=False)
    gmail_address: str = ""
    gmail_app_password: str = Field("", repr=False)
    alert_email_to: str = ""
    app_env: str = "development"

    def prepare(self) -> "Settings":
        self.data_dir = self.data_dir.resolve()
        for directory in ("cache", "artifacts", "reports", "db"):
            (self.data_dir / directory).mkdir(parents=True, exist_ok=True)
        return self
