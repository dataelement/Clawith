"""Standard-library release storage gate regression tests; no Docker required."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "release_storage_check", Path(__file__).with_name("release_storage_check.py")
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.release = self.root / "release"
        self.docker = self.root / "docker"
        self.tmp = self.root / "tmp"
        for path in (self.release, self.docker, self.tmp):
            path.mkdir()
        self.addCleanup(patch.stopall)
        patch.object(module, "SCP_TEMP_DIR", self.tmp).start()
        self.size = 1024 * 1024 * 1024
        self.margin = 512 * 1024 * 1024

    def capacity(self, devices, free):
        # Patch only the helper stat operation; Path still checks real directories.
        fake_os = SimpleNamespace(stat=lambda path: SimpleNamespace(st_dev=devices[path]))
        patch.object(module, "os", fake_os).start()
        patch.object(module.shutil, "disk_usage",
                     side_effect=lambda path: SimpleNamespace(free=free[path])).start()

    def check(self):
        return module.check({"archive_bytes": self.size}, self.release, self.docker)

    def test_shared_device_exact_threshold_is_enough(self):
        paths = (self.tmp, self.release, self.docker)
        required = 4 * self.size + self.margin
        self.capacity(dict.fromkeys(paths, 1), dict.fromkeys(paths, required))
        report, = self.check()
        self.assertEqual(report["required_bytes"], required)
        self.assertEqual(len(report["paths"]), 3)

    def test_shared_device_individually_enough_but_aggregate_short(self):
        paths = (self.tmp, self.release, self.docker)
        self.capacity(dict.fromkeys(paths, 1),
                      dict.fromkeys(paths, 4 * self.size + self.margin - 1))
        with self.assertRaisesRegex(ValueError, "shortfall_bytes=1"):
            self.check()

    def test_three_separate_devices_each_have_their_own_margin(self):
        paths = (self.tmp, self.release, self.docker)
        required = (self.size + self.margin, self.size + self.margin,
                    2 * self.size + self.margin)
        self.capacity(dict(zip(paths, (1, 2, 3))), dict(zip(paths, required)))
        self.assertEqual([r["required_bytes"] for r in self.check()], list(required))

    def test_release_and_tmp_shared_docker_separate(self):
        self.capacity({self.tmp: 1, self.release: 1, self.docker: 2},
                      dict.fromkeys((self.tmp, self.release, self.docker),
                                    2 * self.size + self.margin))
        self.assertEqual([r["required_bytes"] for r in self.check()],
                         [2 * self.size + self.margin] * 2)

    def test_each_separate_device_can_block_release(self):
        paths = (self.tmp, self.release, self.docker)
        required = (self.size + self.margin, self.size + self.margin,
                    2 * self.size + self.margin)
        for short_path in paths:
            with self.subTest(path=short_path):
                with patch.object(module, "os", SimpleNamespace(
                    stat=lambda path: SimpleNamespace(st_dev=paths.index(path))
                )), patch.object(module.shutil, "disk_usage", side_effect=lambda path:
                    SimpleNamespace(free=required[paths.index(path)] - (path == short_path))
                ):
                    with self.assertRaisesRegex(ValueError, "shortfall_bytes=1"):
                        self.check()

    def test_invalid_sizes_rejected_before_filesystem_queries(self):
        invalid = [None, [], 1, {}, {"archive_bytes": None}]
        invalid += [{"archive_bytes": value} for value in
                    (0, -1, True, False, 1.0, "123", [], {})]
        with patch.object(module.shutil, "disk_usage") as usage:
            for metadata in invalid:
                with self.subTest(metadata=metadata):
                    with self.assertRaisesRegex(ValueError, "archive_bytes"):
                        module.check(metadata, self.release, self.docker)
            usage.assert_not_called()

    def test_missing_or_non_directory_paths_fail_without_creation(self):
        missing = self.root / "missing"
        with self.assertRaises(FileNotFoundError):
            module.check({"archive_bytes": 1}, missing, self.docker)
        self.assertFalse(missing.exists())
        file = self.root / "file"
        file.write_text("not a directory")
        with self.assertRaisesRegex(ValueError, "existing directory"):
            module.check({"archive_bytes": 1}, self.release, file)
        with self.assertRaisesRegex(ValueError, "existing directory"):
            module.check({"archive_bytes": 1}, self.release, "")

    def run_cli(self, content):
        metadata = self.root / "size.json"
        metadata.write_text(content)
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = module.main([str(metadata), "--release-dir", str(self.release),
                                  "--docker-root", str(self.docker)])
        return result, stdout.getvalue(), stderr.getvalue()

    def test_cli_reports_capacity_and_returns_zero(self):
        paths = (self.tmp, self.release, self.docker)
        self.capacity(dict.fromkeys(paths, 1),
                      dict.fromkeys(paths, 4 * self.size + self.margin))
        code, stdout, stderr = self.run_cli(json.dumps({"archive_bytes": self.size}))
        self.assertEqual(code, 0)
        self.assertIn(f"required_bytes={4 * self.size + self.margin}", stdout)
        self.assertEqual(stderr, "")

    def test_cli_fails_for_shortage_and_bad_metadata(self):
        paths = (self.tmp, self.release, self.docker)
        self.capacity(dict.fromkeys(paths, 1), dict.fromkeys(paths, 0))
        for content, error in ((json.dumps({"archive_bytes": self.size}),
                                "insufficient release storage"),
                               ("{", "Release storage check failed"),
                               (" " * 4097, "at most 4096 bytes"),
                               ('{"archive_bytes":true}', "positive integer")):
            with self.subTest(content=content):
                code, stdout, stderr = self.run_cli(content)
                self.assertEqual(code, 1)
                self.assertEqual(stdout, "")
                self.assertIn(error, stderr)


if __name__ == "__main__":
    unittest.main()
