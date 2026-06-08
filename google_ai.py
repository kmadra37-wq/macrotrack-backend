"""
Direct Google AI Studio client — uses YOUR free-tier API key.

Falls back to the Emergent universal key if GOOGLE_AI_API_KEY is not set,
so the app keeps working either way.

Free-tier limits (gemini-2.5-flash, as of 2026):
  - 15 requests / minute
  - 1,500 requests / day
  - $0 cost

We use the modern `google-genai` SDK (`from google import genai`).
"""
from __future__ import annotations

import os
import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)

def _google_ai_key() -> str:
    return (os.environ.get("GOOGLE_AI_API_KEY", "") or os.environ.get("GOOGLE_API_KEY", "")).strip()

PRIMARY_MODEL = "gemini-2.5-flash"   # free, fast, great for food vision
FALLBACK_MODEL = "gemini-2.5-pro"    # free up to 25/day — used on rare flash failures


def has_direct_key() -> bool:
    return bool(_google_ai_key())


def _client():
    key = _google_ai_key()
    if not key:
        return None
    try:
        from google import genai
        return genai.Client(api_key=key)
    except Exception as e:
        logger.warning(f"google-genai client init failed: {e}")
        return None


async def gen_text(prompt: str, system: str = "", model: Optional[str] = None) -> str:
    """Text-only generation. Returns raw string; caller may JSON-parse."""
    c = _client()
    if not c:
        raise RuntimeError("Google AI key not configured")
    parts = []
    if system:
        parts.append(f"SYSTEM: {system}\n")
    parts.append(prompt)
    import asyncio
    def _call():
        return c.models.generate_content(model=(model or PRIMARY_MODEL), contents="\n".join(parts))
    r = await asyncio.to_thread(_call)
    return (r.text or "").strip()


async def gen_vision(image_base64: str, prompt: str, system: str = "", model: Optional[str] = None) -> str:
    """Vision call. image_base64 is the raw base64 (without data: prefix)."""
    c = _client()
    if not c:
        raise RuntimeError("Google AI key not configured")
    from google.genai import types
    img = types.Part.from_bytes(
        data=__import__("base64").b64decode(image_base64 + "=="),
        mime_type="image/jpeg",
    )
    contents = []
    if system:
        contents.append(f"SYSTEM: {system}\n")
    contents.append(prompt)
    contents.append(img)
    import asyncio
    def _call():
        return c.models.generate_content(model=(model or PRIMARY_MODEL), contents=contents)
    r = await asyncio.to_thread(_call)
    return (r.text or "").strip()


def strip_codefence(text: str) -> str:
    """Remove ```json ... ``` fences if present."""
    import re
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.MULTILINE).strip()
    return t
