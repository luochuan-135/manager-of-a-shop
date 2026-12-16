"""Pytest wrapper: runs the executable Node DOM-stub regression for deploy/frontend/index.html."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).with_name("test_frontend_xss.mjs")


def test_frontend_xss_node_regression():
    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node is not available")
    proc = subprocess.run([node, str(SCRIPT)], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS: frontend XSS" in proc.stdout
