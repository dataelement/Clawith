"""Positive/negative preflight coverage; Python standard library only."""
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    "deploy_check", Path(__file__).with_name("desktop_automation_deploy_check.py")
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.secrets = self.root / "secrets"
        self.secrets.mkdir()
        for name in ("signing-key", "driver-token"):
            (self.secrets / name).write_text("test-only-secret")
        self.nginx = self.root / "nginx.conf"
        self.nginx.write_text("\n".join(
            f"location {route} {{ set $upstream http://clawith-desktop-automation:8080; proxy_pass $upstream; }}"
            for route in ("/api/automations", "/api/automation-mcp/")
        ))
        self.config = {"services": {"desktop-automation": {
            "volumes": [{"target": "/run/automation", "source": str(self.secrets),
                         "type": "bind", "read_only": True}],
            "environment": dict.fromkeys(("DATABASE_URL", "REDIS_URL", "SECRET_KEY", "JWT_SECRET_KEY"), "ci-test"),
        }}}
        self.config["services"]["desktop-automation"]["environment"].update({
            "AUTOMATION_TENANT_ID": "11111111-1111-4111-8111-111111111111",
            "AUTOMATION_DRIVER_TOOL_ID": "22222222-2222-4222-8222-222222222222",
            "AUTOMATION_DRIVER_URL": "http://private-driver:8080",
            "AUTOMATION_MCP_URL": "http://clawith-desktop-automation:8080/api/automation-mcp",
            "AUTOMATION_SIGNING_KEY_FILE": "/run/automation/signing-key",
            "AUTOMATION_DRIVER_TOKEN_FILE": "/run/automation/driver-token",
        })

    def test_valid_private_configuration(self):
        module.check(self.config, self.nginx)

    def test_invalid_private_configuration(self):
        # Host preflight must not read root-owned container secret files.
        from unittest.mock import patch
        with patch.object(Path, "read_bytes", side_effect=PermissionError("container-only")):
            module.check(self.config, self.nginx)
        config = copy.deepcopy(self.config)
        config["services"]["desktop-automation"]["volumes"][0]["source"] = str(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "existing read-only"):
            module.check(config, self.nginx)
        config = copy.deepcopy(self.config)
        config["services"]["desktop-automation"]["environment"]["JWT_SECRET_KEY"] = ""
        with self.assertRaisesRegex(ValueError, "JWT_SECRET_KEY"):
            module.check(config, self.nginx)

    def test_optional_providers_require_their_private_tokens(self):
        env = self.config["services"]["desktop-automation"]["environment"]
        for provider in ("SANDBOX", "COMPILER"):
            with self.subTest(provider=provider):
                env[f"AUTOMATION_{provider}_URL"] = "http://private-provider"
                with self.assertRaisesRegex(ValueError, "TOKEN_FILE"):
                    module.check(self.config, self.nginx)
                env[f"AUTOMATION_{provider}_TOKEN_FILE"] = f"/wrong/{provider.lower()}-token"
                with self.assertRaisesRegex(ValueError, "TOKEN_FILE"):
                    module.check(self.config, self.nginx)
                env[f"AUTOMATION_{provider}_TOKEN_FILE"] = f"/run/automation/{provider.lower()}-token"
                module.check(self.config, self.nginx)

    def test_required_ids_and_urls_fail_before_replacement(self):
        for key, values in (
            ("AUTOMATION_TENANT_ID", (None, "", "invalid")),
            ("AUTOMATION_DRIVER_TOOL_ID", (None, "", "invalid")),
            ("AUTOMATION_DRIVER_URL", (None, "", "file:///tmp/driver", "http:///missing-host")),
            ("AUTOMATION_MCP_URL", (None, "", "ftp://private-host", "http:///missing-host")),
        ):
            for value in values:
                with self.subTest(key=key, value=value):
                    config = copy.deepcopy(self.config)
                    if value is None:
                        del config["services"]["desktop-automation"]["environment"][key]
                    else:
                        config["services"]["desktop-automation"]["environment"][key] = value
                    with self.assertRaisesRegex(ValueError, key):
                        module.check(config, self.nginx)

    def test_explicit_compiler_token_without_url_is_still_validated(self):
        env = self.config["services"]["desktop-automation"]["environment"]
        env["AUTOMATION_COMPILER_TOKEN_FILE"] = "/run/automation/compiler-token"
        module.check(self.config, self.nginx)

    def test_routes_must_be_active_proxy_blocks(self):
        self.nginx.write_text("# location /api/automations { proxy_pass http://clawith-desktop-automation:8080; }")
        with self.assertRaisesRegex(ValueError, "nginx must proxy"):
            module.check(self.config, self.nginx)
        self.nginx.write_text("location /api/automations { proxy_pass http://backend:8000; }")
        with self.assertRaisesRegex(ValueError, "nginx must proxy"):
            module.check(self.config, self.nginx)


if __name__ == "__main__":
    unittest.main()
