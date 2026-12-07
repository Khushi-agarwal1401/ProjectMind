"""Optional, guarded local LLM access; deterministic verdicts never use providers."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import json


class Provider(Protocol):
    def complete(self, task: str, prompt: str) -> str: ...


class OllamaProvider:
    """Local Ollama chat endpoint; remote endpoints are rejected by the guard."""
    def __init__(self, base_url: str, model: str, timeout: int = 45):
        self.base_url, self.model, self.timeout = base_url.rstrip("/"), model, timeout

    def complete(self, task: str, prompt: str) -> str:
        del task
        url = self.base_url if self.base_url.endswith("/api/chat") else self.base_url + "/api/chat"
        body = json.dumps({"model": self.model, "messages": [{"role": "user", "content": prompt}], "stream": False}).encode()
        request = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code in {404, 429}:
                raise FreeOnlyError(f"Local Ollama returned {exc.code}; optional generation is unavailable for this run.") from exc
            raise FreeOnlyError(f"Local Ollama request failed with HTTP {exc.code}.") from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise FreeOnlyError(f"Local Ollama request failed ({type(exc).__name__}); continue with deterministic manual input.") from exc
        content = (payload.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise FreeOnlyError("Local Ollama returned no message content; continue with deterministic manual input.")
        return content


class GuardedProvider:
    def __init__(self, provider: Provider, guard: FreeOnlyGuard):
        self.provider, self.guard = provider, guard

    def complete(self, task: str, prompt: str, *, includes_code: bool = False,
                 allow_code_sharing: bool = False, fallback: str = "") -> str:
        self.guard.reserve_call(includes_code=includes_code, allow_code_sharing=allow_code_sharing)
        try:
            return self.provider.complete(task, prompt)
        except FreeOnlyError as exc:
            if any(token in str(exc) for token in ("returned 404", "returned 429")):
                self.guard.quota_error()
                return fallback
            raise


class FreeOnlyError(RuntimeError):
    """An LLM call is disabled by provider, key, URL, or call-cap policy."""


@dataclass
class FreeOnlyGuard:
    provider: str = "none"
    base_url: str | None = None
    confirmed_free: bool = False
    api_key: str | None = None
    call_cap: int = 20
    daily_cap: int = 100
    calls_this_run: int = 0
    calls_today: int = 0
    disabled_for_run: bool = False

    def check(self) -> None:
        if self.disabled_for_run:
            raise FreeOnlyError("LLM features are disabled for the rest of this run after a provider limit or quota error.")
        if self.provider not in {"none", "ollama", "gemini", "openai_compatible"}:
            raise FreeOnlyError(f"Provider {self.provider!r} is not allowed. Choose none, ollama, gemini, or openai_compatible.")
        if self.provider == "none":
            raise FreeOnlyError("LLM features are disabled; deterministic ProjectMind behavior remains available.")
        if self.calls_this_run >= self.call_cap or self.calls_today >= self.daily_cap:
            raise FreeOnlyError("The configured LLM call cap has been reached; continue without LLM features.")
        parsed = urlparse(self.base_url or "")
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if self.provider == "ollama" and (not local or parsed.scheme not in {"http", "https"}):
            raise FreeOnlyError("Ollama is allowed only through a localhost HTTP endpoint.")
        if self.provider == "gemini":
            if not self.api_key:
                raise FreeOnlyError("Gemini needs the user's API key in an environment variable.")
            if parsed.scheme != "https" or parsed.hostname != "generativelanguage.googleapis.com":
                raise FreeOnlyError("Gemini requests must use the Google Generative Language HTTPS endpoint.")
        if self.provider == "openai_compatible":
            if not self.base_url:
                raise FreeOnlyError("openai_compatible needs a user-supplied base URL and model.")
            if not local and not self.confirmed_free:
                raise FreeOnlyError("A non-local openai_compatible URL requires confirmed_free=true.")

    def reserve_call(self, *, includes_code: bool = False, allow_code_sharing: bool = False) -> None:
        self.check()
        if self.provider == "gemini" and includes_code and not allow_code_sharing:
            raise FreeOnlyError("Gemini code sharing is off. Enable it explicitly after reviewing the data-sharing warning.")
        self.calls_this_run += 1
        self.calls_today += 1

    def quota_error(self) -> None:
        """Disable calls for this run after a 429, 404, or quota response."""
        self.disabled_for_run = True


def input_cache_key(task: str, prompt: str) -> str:
    return hashlib.sha256((task + "\0" + prompt).encode("utf-8")).hexdigest()


def get_provider(name: str, **settings) -> GuardedProvider | None:
    if name == "none":
        return None
    if name not in {"ollama", "gemini", "openai_compatible"}:
        raise FreeOnlyError(f"Provider {name!r} is not allowed.")
    default_url = "http://localhost:11434" if name == "ollama" else settings.get("base_url")
    guard = settings.get("guard") or FreeOnlyGuard(provider=name, base_url=settings.get("base_url", default_url),
                                                      confirmed_free=settings.get("confirmed_free", False),
                                                      api_key=settings.get("api_key"))
    guard.check()
    if name != "ollama":
        raise FreeOnlyError(f"{name} is not connected: ProjectMind only implements local Ollama so the free-only policy cannot silently incur charges.")
    model = settings.get("model")
    if not isinstance(model, str) or not model.strip():
        raise FreeOnlyError("Local Ollama needs an explicit model name. Provide model='…' after installing and selecting a local model.")
    return GuardedProvider(OllamaProvider(guard.base_url or "http://localhost:11434", model, settings.get("timeout", 45)), guard)
