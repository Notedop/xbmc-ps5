#!/usr/bin/env python3
"""Verify pinned Pacbrew recipes build without local patching."""

import ps5_test_paths
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


HERE = ps5_test_paths.HERE


class PacbrewBootstrapTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.script = self.root / "tools/ps5/scripts/prepare/pacbrew.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copyfile(HERE / "scripts/prepare/pacbrew.sh", self.script)
        self.repo = self.root / "external/pacbrew-repo"
        self.repo.mkdir(parents=True)
        self.recipe = self.repo / "libminizip/PKGBUILD"
        self.recipe.parent.mkdir()
        self.recipe.write_text("unchanged pinned recipe\n")
        (self.repo / "ci-libs.sh").write_text("PKGS=(sdk libminizip)\n")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands"
        for name, body in (
                ("sudo", 'printf "%s\\n" "sudo $*" >> "$CAPTURE"\nexit 0'),
                ("makepkg", '[ "$LC_ALL" = C.UTF-8 ] || exit 87\n'
                 '[ "${BUILD_RESULT:-0}" = 0 ] || exit "$BUILD_RESULT"\n'
                 'printf "%s\\n" "build $(basename "$PWD")" >> "$CAPTURE"\n'
                 "echo BUILD_REACHED; touch ps5-payload-fixture.pkg.tar.gz")):
            path = self.bin / name
            path.write_text(f"#!/bin/sh\n{body}\n")
            path.chmod(0o755)
        self.env = {**os.environ, "WORK": str(self.repo.parent),
                    "LANG": "C", "LC_ALL": "C", "CAPTURE": str(self.log),
                    "PATH": str(self.bin) + os.pathsep + os.environ["PATH"]}

    def run_bootstrap(self, first="libminizip", last="libminizip", **overrides):
        return subprocess.run(
            ["bash", str(self.script), first, last], env={**self.env, **overrides},
            text=True, capture_output=True)

    def test_build_uses_utf8_without_modifying_pinned_recipes(self):
        for _ in range(2):
            result = self.run_bootstrap()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("BUILD_REACHED", result.stdout)
            self.assertEqual(self.recipe.read_text(), "unchanged pinned recipe\n")
            self.assertIn("--noconfirm -U", self.log.read_text())

    def test_sdk_only_run_does_not_build_or_install(self):
        result = self.run_bootstrap("sdk", "sdk")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("sdk (skipped)", result.stdout)
        self.assertNotIn("BUILD_REACHED", result.stdout)
        self.assertNotIn("pacman", self.log.read_text())

    def test_failed_build_stops_before_installing(self):
        result = self.run_bootstrap(BUILD_RESULT="17")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("libminizip failed", result.stdout)
        self.assertNotIn("pacman", self.log.read_text())

    def test_kodi_selection_preserves_upstream_order_and_excludes_other_packages(self):
        manifest = self.root / "tools/ps5/dependency-manifest.json"
        manifest.write_text(json.dumps({"dependencies": [
            {"name": "pacbrew-repo", "packages": ["libass", "libminizip"]}]}))
        (self.repo / "ci-libs.sh").write_text("PKGS=(sdk libminizip SDL2 libass websrv)\n")
        for name in ("SDL2", "libass", "websrv"):
            (self.repo / name).mkdir()
        result = self.run_bootstrap("kodi", "")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        builds = [line for line in self.log.read_text().splitlines()
                  if line.startswith("build ")]
        self.assertEqual(builds, ["build libminizip", "build libass"])

    def test_missing_required_package_fails_before_building_or_installing(self):
        manifest = self.root / "tools/ps5/dependency-manifest.json"
        manifest.write_text(json.dumps({"dependencies": [
            {"name": "pacbrew-repo", "packages": ["libminizip", "missing"]}]}))
        result = self.run_bootstrap("kodi", "")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Required Kodi package 'missing'", result.stderr)
        self.assertNotIn("BUILD_REACHED", result.stdout)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
