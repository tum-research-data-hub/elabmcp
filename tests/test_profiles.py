"""Offline tests for tool profiles and result projection — no eLabFTW needed.

    python tests/test_profiles.py
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    RESULTS.append((name, ok, note))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{(' — ' + note) if note else ''}")


def main() -> int:
    from elabftw_mcp import profiles
    from elabftw_mcp.config import Config, Features, Server
    from elabftw_mcp.responses import build_list_response, normalize_fields, project_row

    print("\n-- profile definitions --")
    check("three profile names", profiles.PROFILE_NAMES ==
          ("readonly-minimal", "readonly-expanded", "hybrid"),
          ", ".join(profiles.PROFILE_NAMES))
    check("minimal has 16 tools", len(profiles.READONLY_MINIMAL) == 16,
          str(len(profiles.READONLY_MINIMAL)))
    check("expanded is the read set", profiles.READONLY_EXPANDED == profiles.READ_TOOLS,
          str(len(profiles.READONLY_EXPANDED)))
    check("hybrid is everything", set(profiles.HYBRID) == set(profiles.ALL_TOOLS),
          f"{len(profiles.HYBRID)} tools")
    check("minimal is a subset of expanded",
          set(profiles.READONLY_MINIMAL) <= set(profiles.READONLY_EXPANDED))
    check("expanded is a subset of hybrid",
          set(profiles.READONLY_EXPANDED) <= set(profiles.HYBRID))

    # No tool may be classified twice — the classes are what profiles are built from.
    every = profiles.READ_TOOLS + profiles.HYBRID_WRITE_TOOLS + profiles.FULL_WRITE_TOOLS
    check("tool classes are disjoint and complete", len(every) == len(set(every)),
          f"{len(every)} names, {len(set(every))} unique")

    print("\n-- profile resolution --")
    check("unset + write off -> readonly-expanded",
          profiles.normalize_profile(None, write_enabled=False) == "readonly-expanded")
    check("unset + write on -> hybrid",
          profiles.normalize_profile("", write_enabled=True) == "hybrid")
    check("explicit name wins over write mode",
          profiles.normalize_profile("readonly-minimal", write_enabled=True) == "readonly-minimal")
    check("case and whitespace tolerated",
          profiles.normalize_profile("  HYBRID  ", write_enabled=False) == "hybrid")
    try:
        profiles.normalize_profile("everything")
        check("unknown profile rejected", False)
    except profiles.ProfileError as exc:
        check("unknown profile rejected", "readonly-minimal" in str(exc), str(exc)[:60])

    print("\n-- a read-only profile overrides the feature flags --")
    cfg = Config(server=Server(tool_profile="readonly-minimal"), features=Features(write_enabled=True))
    profiles.apply_profile_to_features(cfg, "readonly-minimal")
    check("write_enabled forced off", cfg.features.write_enabled is False)
    check("ai_review forced off", cfg.features.ai_review is False)
    check("low_level_tools forced off", cfg.features.low_level_tools is False)

    cfg2 = Config(server=Server(tool_profile="readonly-expanded"), features=Features(write_enabled=True))
    profiles.apply_profile_to_features(cfg2, "readonly-expanded")
    check("expanded keeps write flags but disables writes", cfg2.features.write_enabled is False)
    check("expanded leaves the AI features alone", cfg2.features.ai_review is True)

    cfg3 = Config(server=Server(tool_profile="hybrid"), features=Features(write_enabled=True))
    profiles.apply_profile_to_features(cfg3, "hybrid")
    check("hybrid changes nothing", cfg3.features.write_enabled is True)

    print("\n-- field projection --")
    row = {"id": 7, "title": "T", "body": "big", "status": 1, "status_title": "Running",
           "canread": "team", "canwrite": "team", "canread_base": 20, "category_color": "#fff",
           "userid": 3, "fullname": "A B"}
    compact = project_row(row, None, compact=True)
    check("compact drops the body",
          "body" not in compact and compact["id"] == 7, ", ".join(sorted(compact)))
    check("compact drops derived and UI-only fields",
          not {"canread_base", "category_color"} & set(compact))
    check("compact keeps the caller's own permissions",
          {"canread", "canwrite"} <= set(compact))
    check("compact keeps identity fields", {"id", "title", "status_title"} <= set(compact))

    full = project_row(row, None, compact=False)
    check("compact=False returns the whole row", full == row)

    picked = project_row(row, ["id", "body"], compact=True)
    check("fields wins over compact", picked == {"id": 7, "body": "big"}, json.dumps(picked))

    unknown = project_row(row, ["nope"], compact=True)
    check("unknown fields degrade to the id", unknown == {"id": 7}, json.dumps(unknown))

    check("normalize_fields accepts a csv string",
          normalize_fields("id, title ,id") == ["id", "title"])
    check("normalize_fields of an empty list is None", normalize_fields([]) is None)
    try:
        normalize_fields(42)
        check("normalize_fields rejects a scalar", False)
    except ValueError:
        check("normalize_fields rejects a scalar", True)

    print("\n-- the list envelope carries the projection --")
    rows = [row, {**row, "id": 8}]
    env = build_list_response(rows, limit=25, offset=0, profile=(True, None))
    check("compact envelope keeps the count", env["paging"]["returned_count"] == 2)
    check("compact envelope projects rows", all("body" not in r for r in env["results"]))
    env_full = build_list_response(rows, limit=25, offset=0, profile=(False, None))
    check("compact=False envelope keeps rows whole", env_full["results"] == rows)
    env_fields = build_list_response(rows, limit=25, offset=0, profile=(True, ["id"]))
    check("fields envelope projects to the field", env_fields["results"] == [{"id": 7}, {"id": 8}])
    env_plain = build_list_response(rows, limit=25, offset=0)
    check("no profile argument keeps old behaviour", env_plain["results"] == rows)


    print("\n-- response shaping and the global cap --")
    from elabftw_mcp.responses import as_json, html_to_markdown, html_to_text, truncate_chars
    check("html_to_text strips tags and marks images",
          html_to_text("<p>Hello <b>world</b><img src=x></p>") == "Hello world [image]",
          repr(html_to_text("<p>Hello <b>world</b><img src=x></p>")))
    md = html_to_markdown("<h1>Title</h1><p><a href='https://x'>link</a> <b>bold</b></p>")
    check("html_to_markdown keeps structure",
          "# Title" in md and "[link](https://x)" in md and "**bold**" in md, repr(md))
    check("truncate_chars marks the cut",
          truncate_chars("abcdef", 3) == "abc… [truncated: 6 chars total]")
    from elabftw_mcp.config import Config, Server, set_config
    set_config(Config(server=Server(max_response_chars=2000)))
    big = as_json({"rows": [{"text": "x" * 400} for _ in range(20)]})
    try:
        big_obj = json.loads(big)
    except ValueError:
        big_obj = {}
    check("global output cap truncates with a marker",
          big_obj.get("truncated") is True and len(big) < 4000, f"{len(big)} chars")
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n=== {passed} PASS / {len(RESULTS) - passed} FAIL (of {len(RESULTS)} checks) ===")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
