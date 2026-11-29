"""Thin Claude API wrapper: forced tool calls give us reliable JSON."""
from __future__ import annotations

import base64
import json
import logging
from typing import Any

from .config import env

log = logging.getLogger(__name__)
_client = None


def client():
    global _client
    if _client is None:
        import anthropic

        key = env("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        _client = anthropic.Anthropic(api_key=key, max_retries=3)
    return _client


# Keywords the structured-outputs JSON schema subset rejects; ranges are clamped in code instead.
_UNSUPPORTED = {"minimum", "maximum", "maxItems", "minLength", "maxLength"}


def _strict_schema(node: Any) -> Any:
    """Copy a tool input_schema into a form structured outputs accepts."""
    if isinstance(node, list):
        return [_strict_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {k: _strict_schema(v) for k, v in node.items() if k not in _UNSUPPORTED}
    if out.get("type") == "object" or "properties" in out:
        out["additionalProperties"] = False
    return out


def call_tool(model: str, system: str, content: list[dict] | str, tool: dict, max_tokens: int = 16000) -> dict[str, Any]:
    """Get JSON matching `tool["input_schema"]` back from Claude.

    Uses structured outputs (output_config.format) rather than a forced tool call: current models
    (Sonnet 5.5, Opus 5.5, ...) reject tool_choice "tool"/"any" with a 400. max_tokens is generous
    because adaptive thinking counts against it.
    """
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    resp = client().messages.create(
        model=model,
        max_tokens=max(max_tokens, 16000),
        system=f"{system}\n\nTask: {tool['description']}",
        output_config={"format": {"type": "json_schema", "schema": _strict_schema(tool["input_schema"])}},
        messages=[{"role": "user", "content": content}],
    )
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"no usable answer from {model} (stop_reason={resp.stop_reason})")
    text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), None)
    if text is None:
        raise RuntimeError(f"model returned no JSON (stop_reason={resp.stop_reason})")
    return json.loads(text)


def image_block(data: bytes, media_type: str) -> dict:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(data).decode()},
    }
