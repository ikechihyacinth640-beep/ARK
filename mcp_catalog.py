"""ARK's curated, non-executable MCP directory. No credential discovery or remote calls."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_CATALOG = _ROOT / "mcp_platforms.json"
LOCAL_TOOL_ALLOWLIST = ("web_search", "market_quote", "ark_capabilities", "development_skills", "calculate_expression")

def list_platforms(category: str | None = None) -> list[dict]:
    """Return verified documentation metadata, never inferred connection status."""
    data = json.loads(_CATALOG.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("platforms"), list):
        raise ValueError("Invalid catalog schema")
    entries = data["platforms"]
    if any(p.get("status") not in {"candidate_not_connected", "reference_only"} for p in entries):
        raise ValueError("Third-party connection claims are not permitted in this catalog")
    return [p for p in entries if category is None or p["category"] == category]


def get_platform(platform_id: str) -> dict:
    for item in list_platforms():
        if item["id"] == platform_id:
            return item
    raise KeyError("Unknown catalog platform")


def catalog_counts() -> dict:
    """Counts by actual evidence type; not a count of connected accounts."""
    entries = list_platforms()
    refs = {"api_reference", "gateway_reference", "sdk"}
    return {
        "total_entries": len(entries),
        "mcp_candidates": sum(p["kind"] not in refs for p in entries),
        "api_references": sum(p["kind"] == "api_reference" for p in entries),
        "gateway_references": sum(p["kind"] == "gateway_reference" for p in entries),
        "sdk_references": sum(p["kind"] == "sdk" for p in entries),
    }


def local_status() -> dict:
    """Check only the project's known server file, without executing it."""
    present = (_ROOT / "ark_mcp.py").is_file()
    return {
        "server": "ARK Research",
        "status": "local_server_source_present" if present else "local_server_source_missing",
        "transport": "stdio",
        "reviewed_tool_allowlist": list(LOCAL_TOOL_ALLOWLIST),
        "running": "not_checked",
        "third_party_connections": 0,
        "catalog_counts": catalog_counts(),
        "note": "Source presence is not an active connection or live capability test. Tools may have dependencies and separate provider requirements.",
    }


def mcp_context(max_chars: int = 1000) -> str:
    """Bounded context for the model, treating candidates as unavailable."""
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or not 0 <= max_chars <= 4000:
        raise ValueError("max_chars must be an integer from 0 to 4000")
    status = local_status()
    counts = catalog_counts()
    context = (
        "MCP inventory (not a live connection): ARK's own local stdio server source "
        + ("is present" if status["status"] == "local_server_source_present" else "is missing")
        + ". Its reviewed allowlist is " + ", ".join(LOCAL_TOOL_ALLOWLIST)
        + f". Third-party platform connections: 0; {counts['mcp_candidates']} documented MCP candidates, {counts['api_references']} API-only references, {counts['gateway_references']} gateway reference and {counts['sdk_references']} SDK reference. None installed or authenticated by this catalog."
        + " Examples: GitHub, Google Workspace, Slack, Notion, Figma, Supabase, Vercel, Azure, AWS, Canva, Zoom, HubSpot, Unity and X. Social API-only references include LinkedIn, Facebook, Instagram, TikTok, YouTube, Reddit, Discord and Telegram; no adapter implemented."
        + " Never imply account access, import credentials, install arbitrary tools or send messages. Owner authorization and least-privilege setup are required."
    )
    if len(context) <= max_chars:
        return context
    if max_chars < 120:
        return ""
    # Preserve the critical availability warning when truncating.
    intro = "MCP: 0 configured third-party connections; catalog candidates are not connected. "
    return (intro + context)[:max_chars]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list")
    listing.add_argument("--category")
    detail = sub.add_parser("show")
    detail.add_argument("id")
    sub.add_parser("status")
    ctx = sub.add_parser("context")
    ctx.add_argument("--max-chars", type=int, default=1000)
    args = parser.parse_args()
    try:
        if args.action == "context":
            print(mcp_context(args.max_chars))
            return
        payload = list_platforms(args.category) if args.action == "list" else get_platform(args.id) if args.action == "show" else local_status()
        print(json.dumps(payload, indent=2))
    except (ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
