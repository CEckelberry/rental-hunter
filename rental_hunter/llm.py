"""Thin Claude API wrapper: forced tool calls give us reliable JSON."""
from __future__ import annotations

import base64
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


def call_tool(model: str, system: str, content: list[dict] | str, tool: dict, max_tokens: int = 4000) -> dict[str, Any]:
    """Ask Claude to answer only by calling `tool`; return the tool input dict."""
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    resp = client().messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        tools=[tool],
        tool_choice={"type": "tool", "name": tool["name"]},
        messages=[{"role": "user", "content": content}],
    )
    for block in resp.content:
        if getattr(block, "type", "") == "tool_use":
            return dict(block.input)
    raise RuntimeError(f"model returned no tool call (stop_reason={resp.stop_reason})")


def image_block(data: bytes, media_type: str) -> dict:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(data).decode()},
    }
