"""Database identity and authenticated acceptance regression tests (no live writes)."""
import asyncio
import contextlib
import io
import sys
import types
import unittest
from unittest.mock import Mock, patch
import urllib.error

import release_identity_check as subject

TENANT = "11111111-1111-4111-8111-111111111111"
TOOL = "22222222-2222-4222-8222-222222222222"


class IdentityTests(unittest.TestCase):
    def check(self, tenant, tool):
        async def fetch(query, params):
            return tenant if "FROM tenants" in query else tool
        return asyncio.run(subject.check_records(fetch, TENANT, TOOL))

    def test_valid_tenant_scoped_and_global_tool(self):
        for owner in (TENANT, None):
            self.check({"id": TENANT, "is_active": True}, {"tenant_id": owner, "enabled": True, "type": "mcp"})

    def test_missing_tenant(self):
        with self.assertRaisesRegex(ValueError, "TENANT_ID does not exist"):
            self.check(None, {})

    def test_inactive_tenant(self):
        with self.assertRaisesRegex(ValueError,"tenant is inactive"):
            self.check({"id":TENANT,"is_active":False},{})

    def test_missing_tool(self):
        with self.assertRaisesRegex(ValueError, "not registered"):
            self.check({"id": TENANT, "is_active": True}, None)

    def test_disabled_wrong_kind_or_cross_tenant_tool(self):
        for tool in ({"tenant_id": TENANT, "enabled": False, "type": "mcp"},
                     {"tenant_id": TENANT, "enabled": True, "type": "builtin"},
                     {"tenant_id": TOOL, "enabled": True, "type": "mcp"}):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                self.check({"id": TENANT, "is_active": True}, tool)

    def test_http_success_and_rejection_keep_token_private(self):
        security = types.ModuleType("app.core.security")
        security.create_access_token = Mock(return_value="private-short-lived-token")
        fake_modules = {"app": types.ModuleType("app"), "app.core": types.ModuleType("app.core"), "app.core.security": security}
        response = Mock(status=200)
        response.read.return_value = b"[]"
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock(return_value=response)
        output = io.StringIO()
        with patch.dict(sys.modules, fake_modules), contextlib.redirect_stdout(output):
            subject.verify_http({"id": TOOL, "role": "member"}, TENANT, opener=opener)
            self.assertEqual(opener.call_count, 2)
            self.assertIn("frontend:3000/api/automations", opener.call_args.args[0].full_url)
            denied = Mock(side_effect=urllib.error.HTTPError("url", 403, "Forbidden", {}, None))
            with self.assertRaisesRegex(ValueError, "HTTP 403"):
                subject.verify_http({"id": TOOL, "role": "member"}, TENANT, opener=denied)
        self.assertNotIn("private-short-lived-token", output.getvalue())
        self.assertEqual(security.create_access_token.call_args.kwargs["expires_delta"].total_seconds(), 60)

    def test_http_rejects_invalid_or_oversized_listing(self):
        security = types.ModuleType("app.core.security")
        security.create_access_token = Mock(return_value="test")
        with patch.dict(sys.modules, {"app.core.security": security}):
            for body in (b"{}", b"x" * (1024 * 1024 + 1)):
                response = Mock(status=200)
                response.read.return_value = body
                response.__enter__ = Mock(return_value=response)
                response.__exit__ = Mock(return_value=False)
                with self.assertRaises(ValueError):
                    subject.verify_http({"id": TOOL, "role": "member"}, TENANT, opener=Mock(return_value=response))


if __name__ == "__main__":
    unittest.main()
