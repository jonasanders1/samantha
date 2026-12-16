"""The Swift UI's pure logic (scripts/app/ui files without AppKit), compiled and run by scripts/app/tests.
Skipped where there is no Swift compiler."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "scripts" / "app" / "ui"
SOURCES = [UI / "TypeBox.swift", ROOT / "scripts" / "app" / "tests" / "main.swift"]


@pytest.mark.skipif(shutil.which("swiftc") is None, reason="no Swift compiler")
def test_swift_ui_logic(tmp_path):
    exe = tmp_path / "ui-logic"
    subprocess.run(["swiftc", "-swift-version", "5", "-o", str(exe), *map(str, SOURCES)], check=True,
                   capture_output=True, text=True, timeout=600)
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
