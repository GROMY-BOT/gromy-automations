
"""
shared/gemini_client.py

  # Credentials now come from shared/credentials.json
  from shared.credentials import get as _cred_get
  api_key   = _cred_get('gemini', 'api_key')
  model = _cred_get('gemini', 'model') or 'gemini-3.5-flash-lite'
  project = _cred_get('gemini', 'project') or ''
Usage:
    from shared.gemini_client import gemini_call, GeminiResult

    result = gemini_call(
        contact_id="20261003-0001",
        system_prompt="You are a ...",
        user_message="What time is my train?",
        response_format="text"   # or "json"
    )

    if result.ok:
        print(result.text)
    else:
        print(result.error)  # e.g. "token_exhausted", "api_error", "timeout"
"""

import json
import logging
import pathlib
import time
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger(__name__)

_ROOT = pathlib.Path(__file__).parent.parent

_client = None
_model = None


def _get_client():
    """Initialise and cache the Gemini client. Reads from shared/credentials.json."""
    global _client, _model
    if _client is not None:
        return _client, _model

    try:
        from google import genai
    except ImportError:
        raise RuntimeError(
            "google-genai package not installed. "
            "Run: collectors/venv/bin/pip install google-genai"
        )

    from shared.credentials import get as _cred_get
    api_key = _cred_get("gemini", "api_key")
    if not api_key:
        raise RuntimeError("gemini.api_key not found in shared/credentials.json")
    _client = genai.Client(
        http_options={"api_version": "v1beta"},
        api_key=api_key
    )
    _model = _cred_get("gemini", "model") or "gemini-3.5-flash-lite"
    log.debug("Gemini client initialised — model: %s", _model)
    return _client, _model


@dataclass
class GeminiResult:
    ok: bool
    text: Optional[str] = None
    tokens_used: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    error: Optional[str] = None
    error_detail: Optional[str] = None


EXHAUSTED_MSG = "💬 I've used up your AI allowance for this month — basic commands still work 🤖"


def gemini_call(
    contact_id: str,
    system_prompt: str,
    user_message: str,
    response_format: str = "text",
    timeout: float = 15.0,
    max_output_tokens: int = 1024,
) -> GeminiResult:
    """
    Make a Gemini API call for a given contact.

    Pre-checks token allowance, makes the call, records consumption.
    Returns GeminiResult — always returns, never raises.

    Args:
        contact_id:      Contact's ID string (e.g. "20261003-0001")
        system_prompt:   System prompt string
        user_message:    The user's message / query
        response_format: "text" (default) or "json" (adds JSON instruction to prompt)
        timeout:         Seconds before giving up on the API call (default 15)

    Returns:
        GeminiResult with ok=True and text set, or ok=False and error set.
    """

    try:
        from shared.token_tracker import check_token_allowance, consume_tokens
        ok, used, cap = check_token_allowance(contact_id)
        if not ok:
            log.info("Token exhausted for contact %s (used=%s cap=%s)", contact_id, used, cap)
            return GeminiResult(
                ok=False,
                error="token_exhausted",
                error_detail=f"used={used} cap={cap}"
            )
    except Exception as exc:
        log.warning("Token check failed for %s: %s — proceeding without cap", contact_id, exc)
        consume_tokens = None

    if response_format == "json":
        system_prompt = (
            system_prompt.rstrip()
            + "\n\nIMPORTANT: Respond with valid JSON only. "
            "No markdown fences, no preamble, no explanation — raw JSON only."
        )

    try:
        client, model = _get_client()
    except Exception as exc:
        log.error("Gemini client init failed: %s", exc)
        return GeminiResult(ok=False, error="config_error", error_detail=str(exc))

    import concurrent.futures as _cf

    t_start = time.monotonic()
    try:
        from google.genai import types as genai_types

        _config = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.2,
            max_output_tokens=max_output_tokens,
        )
        _pool = _cf.ThreadPoolExecutor(max_workers=1)
        _future = _pool.submit(
            client.models.generate_content,
            model=model,
            contents=user_message,
            config=_config,
        )
        try:
            response = _future.result(timeout=timeout)
        except _cf.TimeoutError:
            _pool.shutdown(wait=False)
            elapsed = time.monotonic() - t_start
            log.warning("Gemini hard timeout after %.1fs for %s", elapsed, contact_id)
            return GeminiResult(ok=False, error="timeout", error_detail=f"elapsed={elapsed:.1f}s")
        finally:
            _pool.shutdown(wait=False)

        elapsed = time.monotonic() - t_start
        log.debug("Gemini call completed in %.2fs", elapsed)

    except Exception as exc:
        elapsed = time.monotonic() - t_start
        err_str = str(exc)

        if "timeout" in err_str.lower() or elapsed >= timeout:
            log.warning("Gemini timeout after %.2fs for contact %s", elapsed, contact_id)
            return GeminiResult(ok=False, error="timeout", error_detail=f"elapsed={elapsed:.1f}s")

        log.error("Gemini API error for contact %s: %s", contact_id, exc)
        return GeminiResult(ok=False, error="api_error", error_detail=err_str[:200])

    try:
        reply_text = response.text.strip()
    except Exception as exc:
        log.error("Failed to extract text from Gemini response: %s", exc)
        return GeminiResult(ok=False, error="api_error", error_detail="no text in response")

    tokens_in = 0
    tokens_out = 0
    try:
        usage = response.usage_metadata
        tokens_in = getattr(usage, "prompt_token_count", 0) or 0
        tokens_out = getattr(usage, "candidates_token_count", 0) or 0
    except Exception:
        pass

    tokens_total = tokens_in + tokens_out

    if tokens_total > 0:
        try:
            if consume_tokens is not None:
                consume_tokens(contact_id, tokens_total)
                log.debug(
                    "Tokens recorded for %s: in=%d out=%d total=%d",
                    contact_id, tokens_in, tokens_out, tokens_total
                )
        except Exception as exc:
            log.warning("Failed to record token usage for %s: %s", contact_id, exc)

    return GeminiResult(
        ok=True,
        text=reply_text,
        tokens_used=tokens_total,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(message)s")

    contact_id = sys.argv[1] if len(sys.argv) > 1 else "test-contact"
    fmt = sys.argv[2] if len(sys.argv) > 2 else "text"

    print(f"\n--- Gemini client self-test (contact={contact_id}, format={fmt}) ---\n")

    result = gemini_call(
        contact_id=contact_id,
        system_prompt=(
            "You are a helpful assistant for the Family family. "
            "Answer concisely."
        ),
        user_message="What is 2 + 2? Reply in one line.",
        response_format=fmt,
    )

    print(f"ok:           {result.ok}")
    print(f"text:         {result.text!r}")
    print(f"tokens_in:    {result.tokens_in}")
    print(f"tokens_out:   {result.tokens_out}")
    print(f"tokens_used:  {result.tokens_used}")
    print(f"error:        {result.error}")
    print(f"error_detail: {result.error_detail}")
