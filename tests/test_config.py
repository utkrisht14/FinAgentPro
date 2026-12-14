from unittest.mock import patch

import pytest

from finsight.agents.models import make_model
from finsight.config import Settings


def test_credentials_load_from_dotenv_and_environment_overrides(tmp_path, monkeypatch):
    for name in ("OPENAI_API_KEY", "LLM_API_KEY", "FRED_API_KEY", "SEC_USER_AGENT"):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        'OPENAI_API_KEY="fake-openai-key"\n'
        'FRED_API_KEY="fake-fred-key"\n'
        'SEC_USER_AGENT="FinSight Test test@example.com"\n',
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    assert settings.openai_api_key == "fake-openai-key"
    assert settings.fred_api_key == "fake-fred-key"
    assert settings.sec_user_agent == "FinSight Test test@example.com"
    assert "fake-openai-key" not in repr(settings)
    assert "fake-fred-key" not in repr(settings)
    monkeypatch.setenv("OPENAI_API_KEY", "fake-environment-key")
    assert Settings(_env_file=env_file).openai_api_key == "fake-environment-key"


@pytest.mark.parametrize(
    ("openai_key", "legacy_key", "expected"),
    [
        ("fake-openai", "", "fake-openai"),
        ("fake-openai", "fake-legacy", "fake-openai"),
        ("", "fake-legacy", "fake-legacy"),
        ("  ", "fake-legacy", "fake-legacy"),
    ],
)
def test_openai_adapter_credential_selection(openai_key, legacy_key, expected):
    settings = Settings(
        llm_provider="openai",
        llm_model="gpt-4.1-mini",
        openai_api_key=openai_key,
        llm_api_key=legacy_key,
        _env_file=None,
    )
    with patch("langchain_openai.ChatOpenAI") as model:
        assert make_model(settings) is model.return_value
    assert model.call_args.kwargs["api_key"] == expected


def test_blank_openai_credentials_fail_before_creating_client():
    settings = Settings(llm_provider="openai", openai_api_key="", llm_api_key="", _env_file=None)
    with patch("langchain_openai.ChatOpenAI") as model:
        with pytest.raises(ValueError, match="Set OPENAI_API_KEY"):
            make_model(settings)
    model.assert_not_called()
