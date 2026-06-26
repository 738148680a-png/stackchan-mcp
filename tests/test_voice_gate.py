import json

from scripts.stackchan_voice_gate import (
    VoiceGateConfig,
    build_gate_config,
    evaluate_voice_gate,
)


def test_voice_gate_allows_configured_wake_word_without_model(monkeypatch):
    monkeypatch.delenv("STACKCHAN_GATE_API_KEY", raising=False)
    config = VoiceGateConfig(provider="off", wake_words=("年年",))

    decision = evaluate_voice_gate("年年，帮我看看状态", config)

    assert decision["allow"] is True
    assert decision["wake_word"] == "年年"


def test_voice_gate_drops_background_when_gate_is_unavailable(monkeypatch):
    monkeypatch.delenv("STACKCHAN_GATE_API_KEY", raising=False)
    config = VoiceGateConfig(provider="off", wake_words=("年年",), fallback="drop")

    decision = evaluate_voice_gate("电视里有人在说今天的新闻", config)

    assert decision["allow"] is False
    assert decision["fallback"] == "drop"


def test_voice_gate_parses_anthropic_json(monkeypatch):
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"addressed": True, "reason": "direct command"}),
                    }
                ]
            }

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("scripts.stackchan_voice_gate.requests.post", fake_post)
    config = VoiceGateConfig(
        provider="anthropic",
        model="claude-haiku-test",
        api_key="test-key",
        wake_words=("年年",),
    )

    decision = evaluate_voice_gate("帮我抬头看一下", config)

    assert decision["allow"] is True
    assert decision["reason"] == "direct command"
    assert calls[0][0] == "https://api.anthropic.com/v1/messages"
    assert calls[0][1]["json"]["model"] == "claude-haiku-test"


def test_voice_gate_treats_string_false_as_false(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"addressed": "false", "reason": "background"}),
                    }
                ]
            }

    monkeypatch.setattr("scripts.stackchan_voice_gate.requests.post", lambda *_args, **_kwargs: FakeResponse())
    config = VoiceGateConfig(
        provider="anthropic",
        model="claude-haiku-test",
        api_key="test-key",
        wake_words=("年年",),
    )

    decision = evaluate_voice_gate("今天新闻说天气不错", config)

    assert decision["allow"] is False
    assert decision["reason"] == "background"


def test_build_gate_config_auto_selects_gemini(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")

    config = build_gate_config(enabled=True, wake_words=("年年",))

    assert config.provider == "gemini"
    assert config.api_key == "gemini-key"
