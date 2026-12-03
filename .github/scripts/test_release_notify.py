"""Notification contract tests; all network transport is mocked."""

from contextlib import redirect_stderr, redirect_stdout
from http.client import IncompleteRead
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

spec = importlib.util.spec_from_file_location(
    "release_notify", Path(__file__).with_name("release_notify.py")
)
notify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notify)

WEBHOOK = "https://example.invalid/hook/test-secret-token?token=test-secret-token"


class ReleaseNotifyTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "FEISHU_DEPLOY_WEBHOOK": WEBHOOK,
            "DRONE_TAG": 'v1.0"quoted\\slash\n第二行',
            "DRONE_BUILD_LINK": "https://ci.example.invalid/build/619",
            "DRONE_COMMIT": "abc123",
        }
        self.transport = self.enterContext(patch.object(notify, "build_opener"))
        self.open = self.transport.return_value.open
        self.response = MagicMock()
        self.response.status = 200
        self.response.read.return_value = b'{"code":0,"msg":"success"}'
        self.open.return_value.__enter__.return_value = self.response

    def invoke(self, outcome="success", env=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(notify.os, "environ", self.env if env is None else env):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = notify.main([outcome])
        output = stdout.getvalue() + stderr.getvalue()
        self.assertNotIn(WEBHOOK, output)
        self.assertNotIn("test-secret-token", output)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_missing_or_blank_webhook_fails_before_transport(self):
        for env in ({}, {"FEISHU_DEPLOY_WEBHOOK": ""}, {"FEISHU_DEPLOY_WEBHOOK": " \t\n"}):
            for outcome in ("check", "success", "failure"):
                with self.subTest(env=env, outcome=outcome):
                    code, stdout, stderr = self.invoke(outcome, env)
                    self.assertEqual(code, 1)
                    self.assertEqual(stdout, "")
                    self.assertIn("FEISHU_DEPLOY_WEBHOOK is required", stderr)
        self.transport.assert_not_called()

    def test_invalid_webhook_fails_without_echoing_value(self):
        for url in (
            "test-secret-token", "ftp://example.invalid/test-secret-token",
            "https:///test-secret-token", "https://user:test-secret-token@example.invalid",
            "https://example.invalid:invalid/test-secret-token",
            "https://example.invalid:65536/test-secret-token",
            "https://example.invalid:0/test-secret-token",
            "https://[broken/test-secret-token", "https://example.invalid/#test-secret-token",
            " https://example.invalid/test-secret-token", "https://example.invalid/a\nb",
            "https://example.invalid/中文", "https://example.invalid/\x00",
        ):
            with self.subTest(url=url):
                code, _, stderr = self.invoke(env={"FEISHU_DEPLOY_WEBHOOK": url})
                self.assertEqual(code, 1)
                self.assertIn("FEISHU_DEPLOY_WEBHOOK must be a valid HTTP(S) URL", stderr)
                self.assertNotIn(url, stderr)
        self.transport.assert_not_called()

    def test_check_accepts_http_and_https_without_transport(self):
        for url in (WEBHOOK, "http://example.invalid:8080/hook", "https://[::1]/hook"):
            with self.subTest(url=url):
                code, stdout, stderr = self.invoke("check", {"FEISHU_DEPLOY_WEBHOOK": url})
                self.assertEqual(code, 0)
                self.assertIn("no message sent", stdout)
                self.assertEqual(stderr, "")
        self.transport.assert_not_called()

    def test_success_and_failure_send_correct_json_once_with_timeout(self):
        for outcome in ("success", "failure"):
            with self.subTest(outcome=outcome):
                self.open.reset_mock()
                code, stdout, stderr = self.invoke(outcome)
                self.assertEqual(code, 0)
                self.assertIn("accepted by Feishu", stdout)
                self.assertEqual(stderr, "")
                self.open.assert_called_once()
                args, kwargs = self.open.call_args
                self.assertEqual(kwargs, {"timeout": 10})
                request = args[0]
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.full_url, WEBHOOK)
                self.assertEqual(request.get_header("Content-type"), "application/json; charset=utf-8")
                payload = json.loads(request.data)
                self.assertEqual(payload, {"msg_type": "text", "content": {"text": "\n".join((
                    f"Clawith release deployment: {outcome}",
                    f"Tag: {self.env['DRONE_TAG']}",
                    f"Build: {self.env['DRONE_BUILD_LINK']}",
                    f"Commit: {self.env['DRONE_COMMIT']}",
                ))}})
                self.response.read.assert_called_with(65537)
                self.open.return_value.__exit__.assert_called()

    def test_metadata_absence_is_explicit_in_message(self):
        payload = json.loads(notify.build_payload("failure", {}))
        self.assertEqual(payload["content"]["text"].count("(not provided)"), 3)

    def test_transport_errors_are_sanitized_and_not_retried(self):
        for error in (
            URLError(WEBHOOK), TimeoutError(WEBHOOK), OSError(WEBHOOK),
            IncompleteRead(WEBHOOK.encode()), ValueError(WEBHOOK),
            HTTPError(WEBHOOK, 503, WEBHOOK, {}, io.BytesIO(WEBHOOK.encode())),
            HTTPError(WEBHOOK, 302, WEBHOOK, {}, io.BytesIO(WEBHOOK.encode())),
        ):
            with self.subTest(error=type(error).__name__):
                self.open.reset_mock()
                self.open.side_effect = error
                code, stdout, stderr = self.invoke()
                self.assertEqual(code, 1)
                self.assertEqual(stdout, "")
                self.assertIn("not retried", stderr)
                self.open.assert_called_once()
                if isinstance(error, HTTPError):
                    self.assertTrue(error.fp.closed)

    def test_response_read_error_is_sanitized(self):
        self.response.read.side_effect = TimeoutError(WEBHOOK)
        self.assertEqual(self.invoke()[0], 1)
        self.open.assert_called_once()

    def test_invalid_json_or_encoding_is_sanitized(self):
        for body in (WEBHOOK.encode(), b"", b"\xff"):
            with self.subTest(body=body):
                self.response.read.return_value = body
                code, _, stderr = self.invoke()
                self.assertEqual(code, 1)
                self.assertIn("invalid JSON", stderr)

    def test_api_error_and_invalid_response_shapes_fail(self):
        for result in (
            {"code": 19024, "msg": WEBHOOK}, {}, [], None,
            {"code": "0", "msg": WEBHOOK}, {"code": False}, {"code": 0.0},
            {"code": WEBHOOK},
        ):
            with self.subTest(result=result):
                self.response.read.return_value = json.dumps(result).encode()
                code, stdout, stderr = self.invoke()
                self.assertEqual(code, 1)
                self.assertEqual(stdout, "")
                self.assertIn("Feishu webhook", stderr)

    def test_non_success_http_status_fails_even_with_code_zero(self):
        self.response.status = 500
        code, _, stderr = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("HTTP status", stderr)
        self.response.read.assert_not_called()

    def test_oversized_response_is_rejected(self):
        self.response.read.return_value = b" " * 65537
        code, _, stderr = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("size limit", stderr)

    def test_redirect_handler_does_not_follow_or_replay(self):
        handler = notify.NoRedirects()
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, WEBHOOK))

    def test_invalid_cli_outcome_never_opens_transport(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                notify.main(["unknown"])
        self.assertEqual(error.exception.code, 2)
        self.transport.assert_not_called()


if __name__ == "__main__":
    unittest.main()
