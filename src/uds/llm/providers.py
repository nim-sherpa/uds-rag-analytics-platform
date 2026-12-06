"""
AI model providers, behind one small interface.

    provider = get_provider("ollama")      # or "gemini", "fake"
    text = provider.generate_json(system_prompt, user_prompt, json_schema)

Both real providers are called over HTTP with Python's standard library, so
no vendor SDK is needed:
  * ollama - a model running on this machine (http://localhost:11434).
  * gemini - Google's Gemini API. The key comes from GEMINI_API_KEY in the
             environment or the project's .env file (git-ignored), and is
             sent in a header, never in the URL.
  * fake   - deterministic stand-in for tests; no network.

Nothing here decides WHETHER data may be sent; that's gate.py, which every
caller checks first. Nothing here logs prompt text.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .. import config
from .gate import llm_settings


class ProviderError(RuntimeError):
    """The provider couldn't be reached or returned something unusable."""


def _load_dotenv() -> None:
    """Read KEY=VALUE lines from the project's .env into os.environ (if unset)."""
    path = config.PROJECT_ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _post(url: str, body: dict, headers: dict, timeout: int = 300) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # The error body may echo the request; keep only the status + a short reason.
        raise ProviderError(f"HTTP {exc.code} from {url.split('?')[0]}: {exc.reason}") from None
    except urllib.error.URLError as exc:
        raise ProviderError(f"Couldn't reach {url.split('?')[0]}: {exc.reason}") from None


@dataclass
class Provider:
    name: str
    model: str
    location: str                       # local | cloud
    _call: Callable[[str, str, dict], str]
    min_interval_s: float = 0.0
    _last: float = 0.0

    def generate_json(self, system: str, user: str, schema: dict, retries: int = 3) -> str:
        """Return the model's raw JSON text. Retries on rate limits / transient errors."""
        for attempt in range(retries + 1):
            wait = self.min_interval_s - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                return self._call(system, user, schema)
            except ProviderError as exc:
                transient = any(code in str(exc) for code in ("429", "500", "502", "503", "504"))
                if attempt == retries or not transient:
                    raise
                time.sleep(min(60, 5 * 2 ** attempt))
        raise ProviderError("unreachable")


def _ollama(cfg: dict) -> Provider:
    url, model = cfg["url"].rstrip("/"), cfg["model"]

    def call(system: str, user: str, schema: dict) -> str:
        out = _post(f"{url}/api/chat", {
            "model": model, "stream": False, "format": schema,
            "options": {"temperature": 0},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }, {})
        try:
            return out["message"]["content"]
        except (KeyError, TypeError):
            raise ProviderError("Ollama returned an unexpected response shape") from None

    return Provider("ollama", model, "local", call)


def _gemini(cfg: dict) -> Provider:
    _load_dotenv()
    key = os.environ.get(cfg.get("api_key_env", "GEMINI_API_KEY"))
    if not key:
        raise ProviderError(
            f"No Gemini API key. Add {cfg.get('api_key_env', 'GEMINI_API_KEY')}=... to "
            "the project's .env file (it's git-ignored). Never commit or paste the key.")
    url, model = cfg["url"].rstrip("/"), cfg["model"]

    def call(system: str, user: str, schema: dict) -> str:
        out = _post(f"{url}/models/{model}:generateContent", {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                 "responseSchema": schema},
        }, {"x-goog-api-key": key})
        try:
            return out["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("Gemini returned no usable content "
                                "(possibly blocked by its safety filter)") from None

    rpm = float(cfg.get("requests_per_minute", 0) or 0)
    return Provider("gemini", model, "cloud", call, min_interval_s=60 / rpm if rpm else 0.0)


# --- fake provider for tests -------------------------------------------------
FAKE_RESPONDER: Callable[[str, str, dict], str] | None = None
FAKE_LOCATION = "local"      # tests set "cloud" to exercise the cloud guardrails


def _fake(_: dict) -> Provider:
    def call(system: str, user: str, schema: dict) -> str:
        if FAKE_RESPONDER is None:
            raise ProviderError("fake provider has no responder set")
        return FAKE_RESPONDER(system, user, schema)
    return Provider("fake", "fake-1", FAKE_LOCATION, call)


def get_provider(name: str | None = None) -> Provider:
    cfg = llm_settings()
    name = name or cfg["provider"]
    if name == "fake":
        return _fake({})
    builders = {"ollama": _ollama, "gemini": _gemini}
    if name not in builders:
        raise ValueError(f"Unknown AI provider {name!r} (choose from {sorted(builders)} or 'fake')")
    return builders[name](cfg["providers"][name])
