"""Tests for scripts/bump_version.py."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS, TEMPLATE  # noqa: E402,F401
import bump_version  # noqa: E402
from lib.project_config import parse_config  # noqa: E402


class BumpVersionTests(unittest.TestCase):
    def test_compute_next_version_semver(self):
        self.assertEqual(bump_version.compute_next_version("1.2.3", "patch", "semver"), "1.2.4")
        self.assertEqual(bump_version.compute_next_version("1.2.3", "minor", "semver"), "1.3.0")
        self.assertEqual(bump_version.compute_next_version("1.2.3", "major", "semver"), "2.0.0")
        with self.assertRaises(bump_version.BumpError):
            bump_version.compute_next_version("1.2.3", "build", "semver")

    def test_compute_next_version_semver_build(self):
        self.assertEqual(bump_version.compute_next_version("1.2.3+7", "build", "semver+build"), "1.2.3+8")
        self.assertEqual(bump_version.compute_next_version("1.2.3+7", "patch", "semver+build"), "1.2.4+8")
        self.assertEqual(bump_version.compute_next_version("1.2.3+7", "minor", "semver+build"), "1.3.0+8")
        self.assertEqual(bump_version.compute_next_version("1.2.3+7", "major", "semver+build"), "2.0.0+8")

    def test_round_trip_all_formats(self):
        cases = [
            ("plain", "VERSION", "0.1.0\n", "0.1.0", "0.2.0", ""),
            (
                "package.json",
                "package.json",
                '{\n  "name": "demo",\n  "version": "1.0.0",\n  "dependencies": {\n    "x": "9.9.9"\n  }\n}\n',
                "1.0.0",
                "1.0.1",
                "",
            ),
            (
                "package.json",
                "package.json",
                '{"name":"demo","deps":{"version":"9.9.9"},"version":"0.1.0"}',
                "0.1.0",
                "0.2.0",
                "",
            ),
            (
                "pyproject.toml",
                "pyproject.toml",
                '[project]\nname = "demo"\nversion = "2.3.4"\n',
                "2.3.4",
                "2.4.0",
                "",
            ),
            (
                "cargo.toml",
                "Cargo.toml",
                '[package]\nname = "demo"\nversion = "0.5.0"\n',
                "0.5.0",
                "1.0.0",
                "",
            ),
            (
                "pubspec.yaml",
                "pubspec.yaml",
                "name: demo\nversion: 1.2.3+4\n",
                "1.2.3+4",
                "1.2.4+5",
                "",
            ),
            (
                "regex",
                "app.conf",
                "APP_VERSION=3.0.1\n",
                "3.0.1",
                "3.0.2",
                r"^APP_VERSION=(?P<version>\d+\.\d+\.\d+)$",
            ),
        ]
        for fmt, filename, content, old, new, regex in cases:
            with self.subTest(fmt=fmt), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / filename).write_text(content, encoding="utf-8")
                scheme = "semver+build" if "+" in old else "semver"
                cfg = parse_config(
                    {
                        "version": {
                            "file": filename,
                            "format": fmt,
                            "scheme": scheme,
                            "regex": regex,
                        }
                    }
                )
                self.assertEqual(bump_version.read_version(root, cfg), old)
                bump_version.write_version(root, cfg, new)
                self.assertEqual(bump_version.read_version(root, cfg), new)
                if fmt == "package.json":
                    # Ensure nested dependency version was untouched.
                    self.assertIn("9.9.9", (root / filename).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
