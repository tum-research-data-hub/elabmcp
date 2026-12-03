"""Live proof: a real HTTP server in each profile exposes exactly the tools it claims.

Starts `elabftw-mcp` as its own process, does the MCP handshake over streamable
HTTP and reads tools/list — the same path a client takes.

    python tests/test_profile_http.py
"""
from __future__ import annotations

import json
import os
import pathlib
import socket
import subprocess
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    RESULTS.append((name, ok, note))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' — ' + note) if note else ''}")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def list_tools_via_http(port: int, path: str = "/mcp") -> list[str]:
    """One JSON-RPC round trip: initialize, then tools/list."""
    url = f"http://127.0.0.1:{port}{path}"
    headers = {"Accept": "application/json, text/event-stream",
               "Content-Type": "application/json"}
    with httpx.Client(timeout=30, headers=headers) as client:
        init = client.post(url, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2026-07-28", "capabilities": {},
                       "clientInfo": {"name": "profile-probe", "version": "0"}},
        })
        session = init.headers.get("mcp-session-id")
        if session:
            client.headers["mcp-session-id"] = session
        client.post(url, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        resp = client.post(url, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        body = resp.text
    payload = None
    for line in body.splitlines():
        if line.startswith("data: "):
            payload = json.loads(line[len("data: "):])
            break
    if payload is None:
        payload = json.loads(body)
    return [tool["name"] for tool in (payload.get("result") or {}).get("tools", [])]


def server_ready(port: int) -> bool:
    """The MCP endpoint answers POST only, so a GET says nothing about readiness."""
    try:
        with httpx.Client(timeout=2) as client:
            resp = client.post(
                f"http://127.0.0.1:{port}/mcp",
                headers={"Accept": "application/json, text/event-stream",
                         "Content-Type": "application/json"},
                json={"jsonrpc": "2.0", "id": 0, "method": "initialize",
                      "params": {"protocolVersion": "2026-07-28", "capabilities": {},
                                 "clientInfo": {"name": "probe", "version": "0"}}},
            )
            return resp.status_code < 500
    except httpx.TransportError:
        return False


def run_profile(profile: str) -> list[str]:
    port = free_port()
    env = {**os.environ, "ELABFTW_MCP_TOOL_PROFILE": profile,
           "ELABFTW_API_KEY": "probe-key", "ELABFTW_BASE_URL": "https://example.invalid",
           "ELABFTW_MCP_AUDIT_LOG": os.devnull}
    proc = subprocess.Popen(
        [sys.executable, "-m", "elabftw_mcp", "--transport", "streamable-http",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT), env={**env, "PYTHONPATH": str(ROOT / "src")},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        for _ in range(100):
            if server_ready(port):
                break
            time.sleep(0.2)
        else:
            raise RuntimeError(f"{profile}: server did not become ready")
        return list_tools_via_http(port)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    from elabftw_mcp import profiles

    print("\n-- tools/list over real HTTP --")
    for profile in profiles.PROFILE_NAMES:
        offered = run_profile(profile)
        expected = set(profiles.tools_for_profile(profile))
        check(f"{profile}: exposes {len(expected)} tools",
              set(offered) == expected,
              f"got {len(offered)}"
              + (f", missing {sorted(expected - set(offered))}" if expected - set(offered) else "")
              + (f", extra {sorted(set(offered) - expected)}" if set(offered) - expected else ""))

    minimal = set(run_profile("readonly-minimal"))
    writes = {n for n in minimal
              if n.startswith(("create_", "update_", "add_", "delete_", "toggle_",
                               "bulk_", "ensure_", "apply_", "upload_"))}
    check("readonly-minimal exposes no write tool", not writes, ", ".join(sorted(writes)))

    hybrid = set(run_profile("hybrid"))
    check("hybrid still exposes the writes", "create_experiment" in hybrid)
    check("minimal is a strict subset of hybrid", minimal < hybrid,
          f"{len(minimal)} < {len(hybrid)}")

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n=== {passed}/{len(RESULTS)} checks passed ===")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
