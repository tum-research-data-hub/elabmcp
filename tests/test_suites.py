"""Pytest entry point for the offline suites.

The repository's suites are standalone scripts (``python tests/test_<name>.py``)
that run with their own PASS/FAIL lines and exit codes. This module makes
``pytest`` the single command: every offline script is executed as a
subprocess in a clean interpreter, in dependency order, and its exit code is
asserted. Live suites (``test_live_tools.py``, ``test_proxy_live.py``) need a
real eLabFTW API key and are not run here.

    pytest tests/test_suites.py -q
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Order matters: test_tools_offline writes offline_requests.json, which
# test_api_contract validates against the OpenAPI specification.
OFFLINE_SUITES = [
    "test_tools_offline.py",
    "test_api_contract.py",
    "test_profiles.py",
    "test_ai_tools.py",
    "test_transports.py",
    "test_profile_http.py",
    "test_proxy_offline.py",
]


def _run(script: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUNBUFFERED": "1"}
    return subprocess.run(
        [sys.executable, str(ROOT / "tests" / script)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )


@pytest.mark.parametrize("script", OFFLINE_SUITES, ids=lambda s: s.removesuffix(".py"))
def test_offline_suite(script: str) -> None:
    result = _run(script)
    if result.returncode != 0:
        pytest.fail(
            f"{script} exited with {result.returncode}\n"
            f"--- stdout ---\n{result.stdout[-4000:]}\n"
            f"--- stderr ---\n{result.stderr[-2000:]}"
        )
