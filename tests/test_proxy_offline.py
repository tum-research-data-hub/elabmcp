"""Offline checks for the hosted proxy's auth and registration guards.

    python tests/test_proxy_offline.py

Covers the token requirement on /mcp, the no-config-fallback rule, the read-only
default profile for hosted requests without a profile, the registration
behaviour (the form's `validated` flag never skips the key check; private base
URLs are refused), and the X-Forwarded-For hop used for rate limiting.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    RESULTS.append((name, bool(ok), note))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' — ' + note) if note else ''}")


def rpc_body(resp) -> dict | None:
    text = resp.text
    if "text/event-stream" in resp.headers.get("content-type", ""):
        for line in text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    try:
        return resp.json()
    except ValueError:
        return None


def main() -> int:
    os.environ["MCP_JWT_SECRET"] = "offline-test-secret"
    os.environ["ELABFTW_MCP_AUDIT_LOG"] = os.path.join(os.environ.get("TEMP", "/tmp"),
                                                      "elabftw-mcp-offline-audit.jsonl")
    from fastapi.testclient import TestClient

    from elabftw_mcp.client import credentials
    from elabftw_mcp.config import Config, set_config
    from elabftw_mcp.credentials import set_credentials
    from elabftw_mcp.errors import ElabFTWError
    from elabftw_mcp import policy
    from elabftw_mcp.proxy import app as proxy_app

    config = Config.load(str(ROOT / "config.example.yml"))
    # A configured default key is what used to leak into token-less requests.
    config.elabftw.base_url = "https://elabftw.example.test"
    config.elabftw.api_key = "operator-default-key"
    config.server.allow_private_base_urls = False
    app = proxy_app.create_app(config)
    set_config(config)

    headers = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}

    print("\n-- token required on /mcp --")
    with TestClient(app, base_url="http://localhost") as client:
        for method in ("initialize", "tools/list"):
            resp = client.post("/mcp", headers=headers,
                               json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {}})
            check(f"token-less {method} -> 401", resp.status_code == 401, f"got {resp.status_code}")
        resp = client.post("/mcp", headers=headers,
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        body = rpc_body(resp) or {}
        check("token-less tools/list exposes no catalogue",
              "tools" not in (body.get("result") or {}))
        resp = client.post("/mcp?token=bogus.token", headers=headers,
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        check("invalid token -> 401", resp.status_code == 401, f"got {resp.status_code}")
        resp = client.post("/mcp?token=", headers=headers,
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        check("empty token -> 401", resp.status_code == 401, f"got {resp.status_code}")

        print("\n-- a valid token still works and is scoped --")
        token = proxy_app.encode_token("https://elabftw.example.test", "user-key", "r",
                                       enabled_tools=["list_experiments"])
        resp = client.post(f"/mcp?token={token}", headers=headers,
                           json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        body = rpc_body(resp) or {}
        names = [t["name"] for t in ((body.get("result") or {}).get("tools") or [])]
        check("scoped token lists exactly its tools",
              resp.status_code == 200 and names == ["list_experiments"], str(names))

        # A token call must use the token's credentials, never the config's key.
        token_fast = proxy_app.encode_token("http://127.0.0.1:9", "user-key", "r",
                                           enabled_tools=["get_connection_info"])
        resp = client.post(f"/mcp?token={token_fast}", headers=headers,
                           json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                 "params": {"name": "get_connection_info", "arguments": {}}})
        text = resp.text
        check("token call uses the token's base URL, not the configured default",
              "No eLabFTW API key configured" not in text and "127.0.0.1:9" in text)

        print("\n-- hosted credentials have no fallback --")
        missing = []
        try:
            credentials()
        except ElabFTWError as exc:
            missing.append(str(exc))
        check("credentials() refuses without token values in hosted mode",
              bool(missing) and "no eLabFTW credentials" in missing[0])

        print("\n-- hosted profile default is read-only --")
        set_credentials("https://elabftw.example.test", "user-key", None, None)
        flags = policy.effective_flags()
        check("unset profile -> all write flags off, profile r",
              not any(flags.values()) and policy.current_profile() == "r",
              policy.current_profile())

        print("\n-- registration cannot skip the key check --")
        calls: list[str] = []

        async def rejecting(base_url, api_key, verify):
            calls.append(base_url)
            return 401, {}

        original = proxy_app._validate_key
        proxy_app._validate_key = rejecting
        try:
            resp = client.post("/register", data={
                "api_key": "junk", "base_url": "https://elabftw.example.test",
                "validated": "1", "profile": "f",
            })
            check("validated=1 with a rejected key -> 401 and no token",
                  resp.status_code == 401 and "token=" not in resp.text,
                  f"got {resp.status_code}")
            check("the key check ran despite validated=1",
                  calls == ["https://elabftw.example.test"], str(calls))
        finally:
            proxy_app._validate_key = original

        print("\n-- base URL guard --")
        resp = client.post("/register", data={
            "api_key": "junk", "base_url": "http://127.0.0.1:18443", "validated": "1",
        })
        check("loopback base URL refused by default",
              resp.status_code == 400 and "public internet address" in resp.text.lower(),
              str(resp.status_code))
        resp = client.post("/register", data={
            "api_key": "junk", "base_url": "file:///etc/passwd", "validated": "1",
        })
        check("non-http scheme refused", resp.status_code == 400, str(resp.status_code))

        config.server.allowed_base_urls = ["https://elabftw.example.test"]
        resp = client.post("/register", data={
            "api_key": "junk", "base_url": "https://other.example.test", "validated": "1",
        })
        check("base URL outside the allowlist refused",
              resp.status_code == 400 and "not enabled" in resp.text.lower(),
              str(resp.status_code))

        config.server.allowed_base_urls = []
        config.server.allow_private_base_urls = True
        config.elabftw.base_url = "http://127.0.0.1:18443"

        async def accepting(base_url, api_key, verify):
            return 200, {"user": {"userid": 7}, "can_write": 1}

        proxy_app._validate_key = accepting
        try:
            resp = client.post("/register", data={
                "api_key": "junk", "base_url": "http://127.0.0.1:18443",
                "validated": "1", "profile": "r", "tools": ["list_experiments"],
            })
            check("validated step 2 still issues a token after re-validating",
                  resp.status_code == 200 and "token=" in resp.text, str(resp.status_code))
        finally:
            proxy_app._validate_key = original

        print("\n-- sysadmin keys are refused at registration --")

        async def sysadmin_rejecting(base_url, api_key, verify):
            return 403, {"error": "sysadmin_key"}

        proxy_app._validate_key = sysadmin_rejecting
        try:
            resp = client.post("/register", data={
                "api_key": "sysadmin-key", "base_url": "https://elabftw.example.test",
                "validated": "1", "profile": "f",
            })
            check("sysadmin key -> 403 with a sysadmin message",
                  resp.status_code == 403 and "Sysadmin" in resp.text,
                  f"got {resp.status_code}")
        finally:
            proxy_app._validate_key = original

        import asyncio
        import http.server
        import threading

        class Stub(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                payload = ({"userid": 1, "is_sysadmin": 1}
                           if self.path.endswith("/users/me") else {"elabftw_version": "6.0"})
                body = json.dumps(payload).encode()
                self.send_response(200 if not self.path.endswith("/apikeys") else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            st, det = asyncio.run(original(
                f"http://127.0.0.1:{srv.server_address[1]}", "key", False))
            check("_validate_key rejects an is_sysadmin key",
                  st == 403 and det.get("error") == "sysadmin_key", f"{st} {det}")
        finally:
            srv.shutdown()

        print("\n-- rate-limit client address --")
        from starlette.requests import Request

        req = Request({"type": "http", "headers": [
            (b"x-forwarded-for", b"203.0.113.9, 198.51.100.4"),
        ], "client": ("10.0.0.1", 1234)})
        check("the proxy-written hop is used, not the client's leading entry",
              proxy_app.client_ip(req) == "198.51.100.4", proxy_app.client_ip(req))

    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    for name in failed:
        print(f"  FAILED: {name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
