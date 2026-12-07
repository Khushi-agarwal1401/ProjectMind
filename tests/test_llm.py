import unittest

from projectmind.llm import FreeOnlyError, FreeOnlyGuard, get_provider, input_cache_key


class FreeOnlyGuardTests(unittest.TestCase):
    def test_default_none_and_unknown_or_paid_provider_are_rejected(self):
        with self.assertRaisesRegex(FreeOnlyError, "disabled"):
            FreeOnlyGuard().reserve_call()
        with self.assertRaisesRegex(FreeOnlyError, "not allowed"):
            FreeOnlyGuard(provider="paid_service").reserve_call()
        self.assertIsNone(get_provider("none"))
        with self.assertRaisesRegex(NotImplementedError, "no network call"):
            get_provider("ollama")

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


if __name__ == "__main__":
    unittest.main()
