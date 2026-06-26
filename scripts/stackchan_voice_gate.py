from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import requests

from scripts.stackchan_frontend_wake import match_wake_word

DEFAULT_WAKE_WORDS = "年年"
DEFAULT_GATE_FALLBACK = "drop"

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class VoiceGateConfig:
    enabled: bool = True
    provider: str = "off"
    model: str = ""
    api_key: str = ""
    timeout: float = 4.0
    fallback: str = DEFAULT_GATE_FALLBACK
    wake_words: tuple[str, ...] = ("年年",)
    wake_word_bypass: bool = True


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    return default


def choose_gate_provider(raw_provider: str = "") -> str:
    provider = (raw_provider or os.environ.get("STACKCHAN_GATE_PROVIDER", "")).strip().lower()
    if provider:
        return provider
    if os.environ.get("STACKCHAN_GATE_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    return "off"


def default_gate_model(provider: str) -> str:
    if provider == "anthropic":
        return "claude-3-5-haiku-latest"
    if provider == "gemini":
        return "gemini-1.5-flash"
    return ""


def resolve_gate_api_key(provider: str) -> str:
    if os.environ.get("STACKCHAN_GATE_API_KEY"):
        return os.environ["STACKCHAN_GATE_API_KEY"]
    if provider == "anthropic":
        return os.environ.get("ANTHROPIC_API_KEY", "")
    if provider == "gemini":
        return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY", "")
    return ""


def build_gate_config(
    *,
    enabled: bool,
    wake_words: tuple[str, ...],
    provider: str = "",
    model: str = "",
    timeout: float = 4.0,
    fallback: str = DEFAULT_GATE_FALLBACK,
    wake_word_bypass: bool = True,
) -> VoiceGateConfig:
    selected_provider = choose_gate_provider(provider)
    selected_model = model or os.environ.get("STACKCHAN_GATE_MODEL", "") or default_gate_model(selected_provider)
    selected_fallback = (fallback or os.environ.get("STACKCHAN_GATE_FALLBACK", DEFAULT_GATE_FALLBACK)).lower()
    if selected_fallback not in {"drop", "forward"}:
        selected_fallback = DEFAULT_GATE_FALLBACK
    return VoiceGateConfig(
        enabled=enabled,
        provider=selected_provider,
        model=selected_model,
        api_key=resolve_gate_api_key(selected_provider),
        timeout=max(1.0, float(timeout)),
        fallback=selected_fallback,
        wake_words=wake_words,
        wake_word_bypass=wake_word_bypass,
    )


def evaluate_voice_gate(text: str, config: VoiceGateConfig) -> dict[str, Any]:
    transcript = text.strip()
    base: dict[str, Any] = {
        "allow": False,
        "provider": config.provider,
        "model": config.model,
        "wake_words": list(config.wake_words),
    }
    if not transcript:
        return {**base, "reason": "empty transcript"}

    matched, _, matched_word = match_wake_word(transcript, config.wake_words)
    if matched_word and config.wake_word_bypass:
        return {
            **base,
            "allow": True,
            "reason": "wake word matched",
            "wake_word": matched_word,
        }

    if not config.enabled:
        if config.wake_words:
            return {
                **base,
                "reason": "gate disabled and wake word not found",
                "wake_word_required": True,
            }
        return {**base, "allow": True, "reason": "gate disabled"}

    if config.provider in {"", "off", "none", "disabled"}:
        return _fallback_decision(config, base, "gate provider is off")
    if not config.api_key:
        return _fallback_decision(config, base, f"{config.provider} api key is not configured")
    if not config.model:
        return _fallback_decision(config, base, f"{config.provider} gate model is not configured")

    try:
        if config.provider == "anthropic":
            allow, reason, raw = _ask_anthropic_gate(transcript, config)
        elif config.provider == "gemini":
            allow, reason, raw = _ask_gemini_gate(transcript, config)
        else:
            return _fallback_decision(config, base, f"unsupported gate provider: {config.provider}")
    except requests.RequestException as exc:
        return _fallback_decision(config, base, f"gate request failed: {exc}")
    except (KeyError, TypeError, ValueError) as exc:
        return _fallback_decision(config, base, f"gate response could not be parsed: {exc}")

    return {
        **base,
        "allow": allow,
        "reason": reason,
        "raw": raw[:500],
    }


def _fallback_decision(config: VoiceGateConfig, base: dict[str, Any], reason: str) -> dict[str, Any]:
    allow = config.fallback == "forward"
    return {
        **base,
        "allow": allow,
        "reason": reason,
        "fallback": config.fallback,
    }


def _gate_prompt(transcript: str, wake_words: tuple[str, ...]) -> str:
    wake_word_text = ", ".join(wake_words) if wake_words else "(none)"
    return (
        "Classify whether a microphone transcript is intentionally addressed to a small desktop "
        "robot assistant named Stack-chan.\n"
        "Return JSON only, with this schema: "
        '{"addressed": true|false, "reason": "short reason"}.\n'
        "Use addressed=true for direct questions, commands, greetings, or wake-word speech aimed at "
        "the robot or assistant. Use addressed=false for TV audio, room conversation, music, ads, "
        "unclear fragments, or someone talking about the robot in third person.\n"
        f"Wake words: {wake_word_text}\n"
        f"Transcript: {json.dumps(transcript, ensure_ascii=False)}"
    )


def _ask_anthropic_gate(transcript: str, config: VoiceGateConfig) -> tuple[bool, str, str]:
    response = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "content-type": "application/json",
            "x-api-key": config.api_key,
            "anthropic-version": "2023-06-01",
        },
        json={
            "model": config.model,
            "max_tokens": 64,
            "temperature": 0,
            "messages": [{"role": "user", "content": _gate_prompt(transcript, config.wake_words)}],
        },
        timeout=config.timeout,
    )
    response.raise_for_status()
    payload = response.json()
    raw = "".join(
        str(block.get("text", ""))
        for block in payload.get("content", [])
        if isinstance(block, dict)
    ).strip()
    return _parse_gate_json(raw)


def _ask_gemini_gate(transcript: str, config: VoiceGateConfig) -> tuple[bool, str, str]:
    model = quote(config.model, safe="")
    response = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": config.api_key},
        json={
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": _gate_prompt(transcript, config.wake_words)}],
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 64,
                "responseMimeType": "application/json",
            },
        },
        timeout=config.timeout,
    )
    response.raise_for_status()
    payload = response.json()
    parts = payload["candidates"][0]["content"]["parts"]
    raw = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict)).strip()
    return _parse_gate_json(raw)


def _parse_gate_json(raw: str) -> tuple[bool, str, str]:
    cleaned = _strip_json_fence(raw)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        lowered = cleaned.strip().lower()
        if lowered in {"true", "yes", "allow", "addressed"}:
            return True, "model returned allow", raw
        if lowered in {"false", "no", "drop", "not addressed"}:
            return False, "model returned drop", raw
        raise
    allow = _json_bool(payload.get("addressed", payload.get("allow", False)))
    reason = str(payload.get("reason") or ("addressed" if allow else "not addressed"))
    return allow, reason[:200], raw


def _json_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in _TRUE_VALUES:
            return True
        if normalized in _FALSE_VALUES:
            return False
    return bool(value)


def _strip_json_fence(raw: str) -> str:
    text = raw.strip()
    match = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text
