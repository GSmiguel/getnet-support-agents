import pytest

from app.bootstrap import create_anthropic
from app.config import Settings


def test_missing_credentials_fail_at_startup(monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        create_anthropic(Settings(_env_file=None, anthropic_api_key=""))


def test_key_from_settings_is_used():
    assert create_anthropic(Settings(_env_file=None, anthropic_api_key="k")).api_key == "k"
