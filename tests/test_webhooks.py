import unittest

from projectmind.webhooks import signature, verify_signature


class WebhookTests(unittest.TestCase):
    def test_hmac_signing_and_incoming_validation(self):
        payload = b'{"event":"gate.changed"}'
        signed = signature(payload, "local-test-secret")
        self.assertTrue(signed.startswith("sha256="))
        self.assertTrue(verify_signature(payload, signed, "local-test-secret"))
        self.assertFalse(verify_signature(payload + b" ", signed, "local-test-secret"))
        self.assertFalse(verify_signature(payload, signed, "wrong-secret"))
        self.assertFalse(verify_signature(payload, "", "local-test-secret"))

    def test_delivery_url_policy(self):
        from projectmind.webhooks import deliver_webhook
        with self.assertRaisesRegex(ValueError, "HTTPS or loopback"):
            deliver_webhook("http://example.invalid/hook", "run.completed", {}, "secret")
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            deliver_webhook("https://example.invalid/hook", "run.completed", {}, "")


if __name__ == "__main__":
    unittest.main()
