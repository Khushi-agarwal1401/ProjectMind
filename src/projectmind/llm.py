"""Optional provider contracts and hard free-only checks; no provider performs calls yet."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse


class Provider(Protocol):
    def complete(self, task: str, prompt: str) -> str: ...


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


def get_provider(name: str, **settings) -> Provider | None:
    if name == "none":
        return None
    if name not in {"ollama", "gemini", "openai_compatible"}:
        raise FreeOnlyError(f"Provider {name!r} is not allowed.")
    raise NotImplementedError(f"DESIGNED ONLY: the {name} provider adapter is not implemented; no network call was made.")
