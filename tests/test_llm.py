import unittest

from projectmind.llm import FreeOnlyError, FreeOnlyGuard, GuardedProvider, OllamaProvider, get_provider, input_cache_key


class FreeOnlyGuardTests(unittest.TestCase):
    def test_default_none_and_unknown_or_paid_provider_are_rejected(self):
        with self.assertRaisesRegex(FreeOnlyError, "disabled"):
            FreeOnlyGuard().reserve_call()
        with self.assertRaisesRegex(FreeOnlyError, "not allowed"):
            FreeOnlyGuard(provider="paid_service").reserve_call()
        self.assertIsNone(get_provider("none"))
        with self.assertRaisesRegex(FreeOnlyError, "only implements local Ollama"):
            get_provider("gemini", base_url="https://generativelanguage.googleapis.com", api_key="local-test")
        self.assertIsNotNone(get_provider("ollama", model="test-model"))

    def test_keys_urls_code_sharing_call_caps_and_quota_fallback(self):
        with self.assertRaisesRegex(FreeOnlyError, "API key"):
            FreeOnlyGuard(provider="gemini", base_url="https://generativelanguage.googleapis.com").reserve_call()
        with self.assertRaisesRegex(FreeOnlyError, "confirmed_free"):
            FreeOnlyGuard(provider="openai_compatible", base_url="https://example.invalid/v1").reserve_call()
        with self.assertRaisesRegex(FreeOnlyError, "code sharing is off"):
            FreeOnlyGuard(provider="gemini", base_url="https://generativelanguage.googleapis.com", api_key="local-test").reserve_call(includes_code=True)
        guard = FreeOnlyGuard(provider="ollama", base_url="http://localhost:11434", call_cap=1)
        guard.reserve_call()
        with self.assertRaisesRegex(FreeOnlyError, "call cap"):
            guard.reserve_call()
        quota = FreeOnlyGuard(provider="ollama", base_url="http://127.0.0.1:11434")
        quota.quota_error()
        with self.assertRaisesRegex(FreeOnlyError, "rest of this run"):
            quota.reserve_call()

    def test_cache_key_is_deterministic_and_task_sensitive(self):
        key = input_cache_key("clarify", "same input")
        self.assertEqual(key, input_cache_key("clarify", "same input"))
        self.assertNotEqual(key, input_cache_key("plan", "same input"))

    def test_fake_provider_is_guarded_and_quota_falls_back(self):
        class FakeProvider:
            def __init__(self): self.calls = []
            def complete(self, task, prompt):
                self.calls.append((task, prompt))
                return "fake answer"
        guard = FreeOnlyGuard(provider="ollama", base_url="http://localhost:11434", call_cap=1)
        fake = FakeProvider()
        provider = GuardedProvider(fake, guard)
        self.assertEqual(provider.complete("clarify", "input"), "fake answer")
        self.assertEqual(fake.calls, [("clarify", "input")])
        with self.assertRaisesRegex(FreeOnlyError, "call cap"):
            provider.complete("clarify", "again")

        quota_guard = FreeOnlyGuard(provider="ollama", base_url="http://localhost:11434")
        quota_provider = GuardedProvider(FakeProvider(), quota_guard)
        quota_provider.provider.complete = lambda *_: (_ for _ in ()).throw(FreeOnlyError("Local Ollama returned 429; unavailable"))
        self.assertEqual(quota_provider.complete("plan", "prompt", fallback="manual path"), "manual path")
        with self.assertRaisesRegex(FreeOnlyError, "rest of this run"):
            quota_provider.complete("plan", "again")

    def test_ollama_provider_uses_local_chat_request(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return None
            def read(self): return b'{"message":{"content":"local result"}}'
        requests = []
        from unittest import mock
        with mock.patch("projectmind.llm.urlopen", side_effect=lambda request, timeout: (requests.append((request, timeout)) or Response())):
            provider = OllamaProvider("http://127.0.0.1:11434", "small-model")
            self.assertEqual(provider.complete("task", "prompt"), "local result")
        self.assertEqual(requests[0][0].full_url, "http://127.0.0.1:11434/api/chat")


if __name__ == "__main__":
    unittest.main()
