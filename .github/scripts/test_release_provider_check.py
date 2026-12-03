"""Configured providers must be reachable; probes must never submit desktop input."""
import contextlib
import io
import json
import sys
import types
import unittest
import urllib.error
from unittest.mock import Mock, patch
import release_identity_check as subject


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.security = types.ModuleType("app.core.security")
        self.security.create_access_token = Mock(return_value="test-secret")
        self.modules = patch.dict(sys.modules, {"app.core.security": self.security})
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def response(self, body):
        result = Mock(status=200)
        result.read.return_value = json.dumps(body).encode()
        result.__enter__ = Mock(return_value=result)
        result.__exit__ = Mock(return_value=False)
        return result

    def verify(self, opener):
        with contextlib.redirect_stdout(io.StringIO()):
            subject.verify_http({"id":"user", "role":"member"}, "tenant", opener=opener)

    def test_desktop_inventory_is_read_only_and_required_when_configured(self):
        opener=Mock(return_value=self.response([]))
        with patch.dict(subject.os.environ,{"AUTOMATION_SANDBOX_URL":"http://private-host"},clear=True):
            self.verify(opener)
        requests=[call.args[0] for call in opener.call_args_list]
        self.assertEqual(len(requests),4)
        self.assertEqual(sum(req.full_url.endswith("/desktops") for req in requests),2)
        self.assertTrue(all(req.get_method()=="GET" for req in requests))

    def test_inventory_unavailable_rejects_healthy_service(self):
        opener=Mock(side_effect=[self.response([]),urllib.error.HTTPError("private",503,"Unavailable",{},None)])
        with patch.dict(subject.os.environ,{"AUTOMATION_SANDBOX_URL":"http://private-host"},clear=True):
            with self.assertRaisesRegex(ValueError,"HTTP 503"):
                self.verify(opener)

    def test_compiler_get_health_without_executing_code(self):
        for health, valid in (({"ready":True,"compiler_fingerprint":"pinned"},True),({"ready":False},False),([],False)):
            with self.subTest(health=health), patch.dict(subject.os.environ,{"AUTOMATION_COMPILER_URL":"http://private/compile"},clear=True):
                opener=Mock(side_effect=[self.response([]),self.response([]),self.response(health)])
                if valid:
                    self.verify(opener)
                    self.assertEqual(opener.call_args.args[0].get_method(),"GET")
                    self.assertIsNone(opener.call_args.args[0].data)
                else:
                    with self.assertRaises(ValueError):
                        self.verify(opener)

    def test_compiler_connection_failure_is_sanitized(self):
        opener=Mock(side_effect=[self.response([]),self.response([]),OSError("secret=do-not-print")])
        with patch.dict(subject.os.environ,{"AUTOMATION_COMPILER_URL":"http://private/compile"},clear=True):
            with self.assertRaisesRegex(ValueError,"compiler health is unavailable") as error:
                self.verify(opener)
        self.assertNotIn("secret",str(error.exception))


if __name__ == "__main__":
    unittest.main()
