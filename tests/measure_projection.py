"""Measure what the projection and the detail flags actually save (live instance)."""
import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str((ROOT / "src").resolve()))

from elabftw_mcp.config import Config, set_config
from elabftw_mcp.credentials import set_credentials

KEY = (ROOT.parents[1] / ".elab_key").read_text().strip()
BASE = "https://elntest.ub.tum.de"
cfg = Config.load()
cfg.elabftw.base_url, cfg.elabftw.api_key = BASE, KEY
cfg.ai.api_key = ""
set_config(cfg)
set_credentials(BASE, KEY, "f", None)

COUNT = {"n": 0}
from elabftw_mcp.client import Client  # noqa: E402

_orig = Client.request


async def counting(self, method, path, **kw):
    COUNT["n"] += 1
    return await _orig(self, method, path, **kw)


Client.request = counting


async def main() -> None:
    from elabftw_mcp.tools import read

    COUNT["n"] = 0
    all_flags = await read.get_experiment(
        id=5784, include_comments=True, include_uploads=True,
        include_links=True, include_steps=True, include_revisions=True)
    print("== get_experiment")
    print(f"  alle Flags      : {COUNT['n']} Requests, {len(all_flags):>7} Bytes")

    COUNT["n"] = 0
    lean = await read.get_experiment(id=5784)
    print(f"  ohne Flags (neu): {COUNT['n']} Request(s), {len(lean):>7} Bytes")
    print(f"  Ersparnis       : {100 * (1 - len(lean) / len(all_flags)):.0f}% Bytes, "
          f"{COUNT['n']} statt {6} Requests")

    print("\n== list_experiments, limit=25")
    COUNT["n"] = 0
    compact = await read.list_experiments(limit=25)
    n_c = len(compact)
    full = await read.list_experiments(limit=25, compact=False)
    picked = await read.list_experiments(limit=25, fields=["id", "title", "status_title"])
    print(f"  compact (default): {n_c:>7} Bytes, {COUNT['n']} Requests")
    print(f"  compact=false    : {len(full):>7} Bytes")
    print(f"  fields=[3 Felder]: {len(picked):>7} Bytes")
    print(f"  Ersparnis default: {100 * (1 - n_c / len(full)):.0f}%")
    rows = json.loads(compact)["results"]
    print(f"  Zeilen {len(rows)}, Felder je Zeile {len(rows[0]) if rows else 0}")


asyncio.run(main())
