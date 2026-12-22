"""Tests for the settings the reader sets in the app.

Two things matter here and they are different in kind.

The first is *precedence*: the ``.env`` is how the machine is configured and the
panel is how the person using it is, so what the panel writes has to win -- and
clearing a value has to mean "go back to the .env" rather than "use an empty one",
because clearing is how someone undoes a typo.

The second is *disclosure*. The browser is told whether a key is set and a hint that
identifies which one, and never the key itself: these tests assert that against the
serialised response, because a field that leaks a credential is the kind of thing
that gets added back by a well-meaning refactor.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings

SECRET = "sk-test-1234567890abcdef"


def a_settings(tmp_path, **env) -> Settings:
    """Settings whose file lives somewhere disposable, with the env part fixed.

    The environment's values are passed to the constructor, because that is where
    they come from in the app -- ``Settings.load()`` builds the dataclass from
    ``os.environ`` and only then overlays the file. They start empty so the machine
    running the tests cannot decide what they are testing.
    """
    values = {
        "llm_base_url": "",
        "llm_api_key": "",
        "llm_model": "",
        "lookup_llm_base_url": "",
        "lookup_llm_api_key": "",
        "lookup_llm_model": "",
        "weave_llm_base_url": "",
        "weave_llm_api_key": "",
        "weave_llm_model": "",
    }
    values.update(env)
    return Settings(data_dir=tmp_path / "data", **values)


def test_what_the_panel_writes_is_read_back(tmp_path):
    settings = a_settings(tmp_path)
    assert settings.saved() == {}
    settings.update_saved({"llm_base_url": "https://api.example.com/v1/", "llm_model": "a-model",
                           "llm_api_key": SECRET})
    stored = json.loads(settings.settings_file.read_text(encoding="utf-8"))
    assert stored["llm_model"] == "a-model"
    assert stored["llm_base_url"] == "https://api.example.com/v1/"
    assert settings.saved()["llm_api_key"] == SECRET


def test_the_panel_wins_over_the_environment(tmp_path):
    """The reader's deliberate act in the app is the recent one, so it takes effect."""
    settings = a_settings(tmp_path, llm_base_url="https://from-env.example/v1", llm_model="env-model",
                          llm_api_key="env-key")
    assert settings.llm_from == "env"

    settings.update_saved({"llm_model": "app-model"})
    settings.apply_saved()
    assert settings.llm_model == "app-model"
    assert settings.llm_base_url == "https://from-env.example/v1", "untouched values stay as they were"
    assert settings.llm_from == "app"


def test_clearing_a_value_hands_it_back_to_the_environment(tmp_path):
    """Empty means "forget this", not "use an empty key" -- otherwise undoing a typo
    would leave a key that is present and wrong."""
    settings = a_settings(tmp_path, llm_api_key="env-key", llm_model="env-model")
    settings.update_saved({"llm_api_key": SECRET, "llm_model": "app-model"})
    assert settings.saved()["llm_api_key"] == SECRET

    settings.update_saved({"llm_api_key": "", "llm_model": ""})
    assert settings.saved() == {}
    settings.apply_saved()
    assert settings.llm_api_key == "env-key", "back to the .env value"
    assert settings.llm_model == "env-model"


def test_the_file_holds_only_what_the_panel_owns(tmp_path):
    """It is a file a reader can open, so it says what it is for and holds nothing
    else -- no corpus path, no proxy, nothing that a stray edit could break."""
    settings = a_settings(tmp_path)
    settings.update_saved({"llm_model": "a-model", "llm_api_key": SECRET,
                           "data_dir": "/somewhere/else", "proxy": "http://evil.example"})
    stored = json.loads(settings.settings_file.read_text(encoding="utf-8"))
    assert set(stored) == {"llm_model", "llm_api_key"}


def test_a_damaged_settings_file_does_not_stop_the_app(tmp_path):
    """A file a person can edit is a file a person can break, and losing the app
    because of it would be a bad trade for a convenience."""
    settings = a_settings(tmp_path, llm_model="env-model")
    settings.settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings.settings_file.write_text("{not json at all", encoding="utf-8")
    assert settings.saved() == {}
    settings.apply_saved()
    assert settings.llm_model == "env-model"

    settings.settings_file.write_text('["a list, not an object"]', encoding="utf-8")
    assert settings.saved() == {}


def test_the_hint_identifies_a_key_without_being_one(tmp_path):
    settings = a_settings(tmp_path, llm_api_key=SECRET)
    hint = settings.key_hint()
    assert hint and hint != SECRET
    assert SECRET not in hint
    assert len(hint) < len(SECRET) / 2
    # Short keys are not partially disclosed either -- there is nothing to hint at.
    short = a_settings(tmp_path, llm_api_key="abc123")
    assert short.key_hint() == "set"


def test_nothing_is_reported_as_ready_until_all_three_are_there(tmp_path):
    settings = a_settings(tmp_path)
    assert not settings.llm_ready
    settings.update_saved({"llm_base_url": "https://api.example.com/v1"})
    assert not settings.llm_ready, "a base URL with no key and no model is not ready"
    settings.update_saved({"llm_api_key": SECRET, "llm_model": "a-model"})
    assert settings.llm_ready


def test_task_roles_inherit_default_until_overridden(tmp_path):
    settings = a_settings(
        tmp_path,
        llm_base_url="https://api.example.com/v1",
        llm_api_key=SECRET,
        llm_model="big-model",
    )
    lookup = settings.resolve_llm("lookup")
    weave = settings.resolve_llm("weave")
    assert lookup.inherited and lookup.ready and lookup.model == "big-model"
    assert weave.inherited and weave.ready and weave.model == "big-model"

    # Model-only override shares default base_url and api_key.
    settings.update_saved({"lookup_llm_model": "fast-model"})
    lookup = settings.resolve_llm("lookup")
    assert not lookup.inherited and lookup.ready
    assert lookup.base_url == "https://api.example.com/v1"
    assert lookup.api_key == SECRET
    assert lookup.model == "fast-model"


def test_local_lookup_override_does_not_leak_cloud_key_and_needs_no_key(tmp_path):
    settings = a_settings(
        tmp_path,
        llm_base_url="https://api.example.com/v1",
        llm_api_key=SECRET,
        llm_model="cloud-big",
    )
    settings.update_saved({
        "lookup_llm_base_url": "http://localhost:11434/v1/",
        "lookup_llm_model": "qwen3:4b",
    })
    lookup = settings.resolve_llm("lookup")
    assert not lookup.inherited
    assert lookup.local
    assert lookup.ready
    assert lookup.base_url == "http://localhost:11434/v1"
    assert lookup.api_key == "", "default cloud API key must never leak to a different host"

    # Non-secret serialization never discloses any key.
    dumped = json.dumps({
        "llm": settings.role_settings("default"),
        "lookup_llm": settings.role_settings("lookup"),
        "weave_llm": settings.role_settings("weave"),
        "describe": settings.describe(),
    })
    assert SECRET not in dumped


def test_runtime_routes_lookup_and_weave_to_separate_clients(tmp_path, monkeypatch):
    from app.llm import LLMClient
    from app.runtime import App

    settings = a_settings(
        tmp_path,
        llm_base_url="https://api.default.example/v1",
        llm_api_key="sk-default-1234567890",
        llm_model="default-model",
    )
    settings.update_saved({
        "lookup_llm_base_url": "http://127.0.0.1:11434/v1",
        "lookup_llm_model": "local-small",
        "weave_llm_base_url": "https://api.weave.example/v1",
        "weave_llm_api_key": "sk-weave-1234567890",
        "weave_llm_model": "cloud-large",
    })

    app = App(settings)
    try:
        assert app.tutor is not None and app.tutor.client.model == "default-model"
        assert app.lookup_tutor is not None
        assert app.lookup_tutor.client.base_url == "http://127.0.0.1:11434/v1"
        assert app.lookup_tutor.client.model == "local-small"
        assert app.lookup_tutor.client.api_key == ""
        assert app.weave_tutor is not None
        assert app.weave_tutor.client.base_url == "https://api.weave.example/v1"
        assert app.weave_tutor.client.model == "cloud-large"

        # Verify resolve_word uses lookup_tutor, not default or weave tutor.
        seen_models: list[str] = []

        def fake_complete_json(self, prompt, **kwargs):
            seen_models.append(self.model)
            return ({"lemma": "gato", "display": "gato", "pos": "noun", "gloss": "cat"}, None)

        monkeypatch.setattr(LLMClient, "complete_json", fake_complete_json)
        res = app.resolve_word("gato", "El gato duerme.", None)
        assert res["gloss"] == "cat"
        assert seen_models == ["local-small"]

        # Clearing lookup override restores inheritance from default tutor.
        settings.update_saved({"lookup_llm_base_url": "", "lookup_llm_model": "", "lookup_llm_api_key": ""})
        app.reload_models()
        assert app.lookup_tutor is app.tutor
    finally:
        app.jobs.stop()
        app.store.close()


def test_local_llm_client_omits_authorization_header_when_key_empty(monkeypatch):
    import io

    from app.llm import LLMClient

    captured_headers: dict[str, str] = {}

    def fake_urlopen(request, timeout=None):
        captured_headers.update(dict(request.header_items()))
        payload = {
            "model": "qwen3:4b",
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        }
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr("app.llm.urllib.request.urlopen", fake_urlopen)
    client = LLMClient("http://localhost:11434/v1", "", "qwen3:4b", max_attempts=1)
    result = client.complete("hi")
    assert result.text == "ok"
    assert "Authorization" not in captured_headers


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions only")
def test_settings_file_uses_owner_only_permissions_on_posix(tmp_path):
    settings = a_settings(tmp_path)
    old_umask = os.umask(0o022)
    try:
        settings.update_saved({"llm_api_key": SECRET})
        assert stat.S_IMODE(settings.settings_file.stat().st_mode) == 0o600

        # Replacing an existing permissive file must also produce a 0o600 file.
        os.chmod(settings.settings_file, 0o644)
        assert stat.S_IMODE(settings.settings_file.stat().st_mode) == 0o644
        settings.update_saved({"llm_model": "a-model"})
        assert stat.S_IMODE(settings.settings_file.stat().st_mode) == 0o600
    finally:
        os.umask(old_umask)
