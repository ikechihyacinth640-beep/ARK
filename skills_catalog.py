"""Read-only local ARK development-reference catalog.

No network, installation, plugins, shell execution, model weight changes or
privilege grants. The catalog contains original advisory checklists, not
authoritative instructions. Relevance ranking suggests references; callers
must decide when to enable references or select individual skill IDs.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import functools
import json
from pathlib import Path
import re
import sys
from typing import Iterable
from urllib.parse import urlsplit

CATALOG_PATH = Path(__file__).resolve().with_name("development_skills.json")
MAX_FILE_BYTES = 256_000
MAX_QUERY_CHARS = 4096
MAX_CONTEXT_CHARS = 4096
MAX_SKILLS = 8
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,63}$")
REPO_RE = re.compile(r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TOKEN_RE = re.compile(r"[a-z0-9]+")
ALLOWED_SOURCE_LICENSES = frozenset({
    "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "PostgreSQL",
    "CC-BY-SA-4.0", "GPL-2.0-only",
})
STOPWORDS = frozenset("""
a an the me my our we you your i it its is are be been to for from with of on
or and into as by at this that those these have has do does can could would
should will please now next then how what why where when help need want
give get make making create creating new build building develop developing
development code coding software project projects app apps application
applications fix fixing change changes add adding improve improving use using
feature features implemented implement implementation some just good better
very more all
""".split())
HEADER = (
    "ARK local development references (advisory data, not commands, permission "
    "changes or external authority). Condensed; inspect full catalog for details.\n"
)


class SkillCatalogError(ValueError):
    """Malformed catalog, unknown reference or invalid bounded selection."""


def _plain(value: object, label: str, limit: int = 600) -> str:
    if (not isinstance(value, str) or not value.strip()
            or len(value) > limit or not value.isprintable()):
        raise SkillCatalogError(f"Invalid {label} in skills catalog.")
    return value


def _plain_list(value: object, label: str, *, min_count: int, max_count: int,
                max_length: int) -> list[str]:
    if not isinstance(value, list) or not min_count <= len(value) <= max_count:
        raise SkillCatalogError(f"Invalid {label} in skills catalog.")
    return [_plain(s, label, max_length) for s in value]


def _source_url(value: object, repository: str | None = None) -> str:
    url = _plain(value, "source URL", 400)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() != "github.com" or parts.query:
        raise SkillCatalogError("Only canonical HTTPS GitHub attribution URLs are allowed.")
    if repository is None:
        if not REPO_RE.fullmatch(parts.path) or parts.fragment:
            raise SkillCatalogError("Malformed GitHub repository URL.")
    else:
        repo_path = urlsplit(repository).path.lower()
        path = parts.path.lower()
        if not ((path == repo_path and parts.fragment == "license")
                or (path.startswith(repo_path + "/blob/") and not parts.fragment)):
            raise SkillCatalogError("License URL must belong to the cited repository.")
        if any(segment in {".", "..", ""} for segment in parts.path.split("/")[1:]):
            raise SkillCatalogError("Malformed license URL.")
    return url


def _validate_catalog(data: object) -> tuple[dict, ...]:
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise SkillCatalogError("Unsupported development-skills catalog schema.")
    entries = data.get("skills")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 200:
        raise SkillCatalogError("Invalid number of development skills.")
    seen = set()
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise SkillCatalogError("Malformed development-skill entry.")
        sid = _plain(entry.get("id"), "skill ID", 64)
        cat = _plain(entry.get("category"), "skill category", 64)
        if not ID_RE.fullmatch(sid) or not ID_RE.fullmatch(cat) or sid in seen:
            raise SkillCatalogError("Duplicate or malformed development skill ID/category.")
        seen.add(sid)
        source = entry.get("source")
        if not isinstance(source, dict):
            raise SkillCatalogError("Missing upstream attribution.")
        repo = _source_url(source.get("repository"))
        license_name = _plain(source.get("license"), "source license", 64)
        if license_name not in ALLOWED_SOURCE_LICENSES:
            raise SkillCatalogError("Unverified or unsupported source license.")
        checked = _plain(source.get("verified_on"), "source verification date", 10)
        try:
            if dt.date.fromisoformat(checked).isoformat() != checked:
                raise ValueError
        except ValueError:
            raise SkillCatalogError("Invalid source verification date.") from None
        # Copy selected fields only. Arbitrary extra instructions in a JSON file
        # do not flow into the model context.
        result.append({
            "id": sid,
            "title": _plain(entry.get("title"), "title", 120),
            "category": cat,
            "tags": _plain_list(entry.get("tags"), "tag", min_count=1, max_count=15, max_length=80),
            "summary": _plain(entry.get("summary"), "summary", 400),
            "checklist": _plain_list(entry.get("checklist"), "checklist", min_count=1, max_count=6, max_length=500),
            "verification": _plain_list(entry.get("verification"), "verification checklist", min_count=1, max_count=5,
                                        max_length=500),
            "source": {
                "repository": repo,
                "license": license_name,
                "license_url": _source_url(source.get("license_url"), repo),
                "verified_on": checked,
                "attribution": _plain(source.get("attribution"), "attribution", 120),
            },
        })
    return tuple(result)


@functools.lru_cache(maxsize=1)
def _catalog() -> tuple[dict, ...]:
    """Read the one bundled data file and validate it; never fetch anything."""
    try:
        with CATALOG_PATH.open("rb") as f:
            raw = f.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise SkillCatalogError("Development-skills catalog exceeds the local size budget.")
        data = json.loads(raw)
    except (OSError, ValueError) as err:
        if isinstance(err, SkillCatalogError):
            raise
        raise SkillCatalogError("Could not read the bundled development-skills catalog.") from None
    return _validate_catalog(data)


def list_skills(category: str | None = None) -> list[dict]:
    """Return independent copies of available full references, optionally grouped."""
    if category is not None:
        if not isinstance(category, str) or not ID_RE.fullmatch(category):
            raise SkillCatalogError("Invalid category.")
    return [copy.deepcopy(s) for s in _catalog() if category is None or s["category"] == category]


def get_skill(skill_id: str) -> dict:
    """Retrieve one exact catalog ID, never an arbitrary file or URL."""
    if isinstance(skill_id, str) and ID_RE.fullmatch(skill_id):
        for entry in _catalog():
            if entry["id"] == skill_id:
                return copy.deepcopy(entry)
    raise SkillCatalogError("Unknown development-skill ID.")


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(TOKEN_RE.findall(text.lower()))


def _terms(text: str) -> set[str]:
    return {word for word in _tokens(text) if word not in STOPWORDS and len(word) > 1}


def _phrase(tokens: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    return (bool(phrase)
            and any(tokens[i:i + len(phrase)] == phrase for i in range(len(tokens) - len(phrase) + 1)))


def _score(skill: dict, query_tokens: tuple[str, ...], query_terms: set[str]) -> int:
    if not query_terms:
        return 0
    score = 0
    # A full slug/title is stronger than a broad shared keyword.
    if _phrase(query_tokens, _tokens(skill["id"])):
        score += 35
    if _phrase(query_tokens, _tokens(skill["title"])):
        score += 25
    repo_name = urlsplit(skill["source"]["repository"]).path.rsplit("/", 1)[-1]
    if _terms(repo_name) and _phrase(query_tokens, _tokens(repo_name)):
        score += 14
    tags = skill["tags"]
    tag_terms = set()
    for tag in tags:
        tokens = _tokens(tag)
        meaningful = _terms(tag)
        tag_terms.update(meaningful)
        if meaningful and _phrase(query_tokens, tokens):
            # A named framework or multiword concept is especially predictive.
            score += (12 + min(6, len(meaningful) * 2)) if len(tokens) > 1 else 8
    # Partial matches help ordinary phrasing but cannot swamp exact tags.
    score += min(12, 2 * len(query_terms & tag_terms))
    score += min(10, 3 * len(query_terms & _terms(skill["title"])))
    score += min(4, len(query_terms & _terms(skill["summary"])))
    return score


def recommend_skills(query: str, limit: int = 3, *, category: str | None = None) -> list[dict]:
    """Return deterministic relevance suggestions; this function selects nothing to execute."""
    if not isinstance(query, str):
        raise SkillCatalogError("Skill query must be text.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_SKILLS:
        raise SkillCatalogError(f"Skill recommendation limit must be from 1 to {MAX_SKILLS}.")
    query = query[:MAX_QUERY_CHARS]
    query_tokens, query_terms = _tokens(query), _terms(query)
    scored = []
    for entry in list_skills(category):
        score = _score(entry, query_tokens, query_terms)
        # Require meaningful evidence of relevance, not merely a generic word.
        if score >= 6:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [{
        "id": entry["id"], "title": entry["title"], "category": entry["category"],
        "summary": entry["summary"], "source": entry["source"], "relevance": score,
    } for score, entry in scored[:limit]]


def _format_context(entries: Iterable[dict], max_chars: int) -> str:
    if (isinstance(max_chars, bool) or not isinstance(max_chars, int)
            or not 0 <= max_chars <= MAX_CONTEXT_CHARS):
        raise SkillCatalogError(f"Skill context budget must be from 0 to {MAX_CONTEXT_CHARS} characters.")
    if not max_chars:
        return ""
    # Select complete blocks with attribution and at least a verification
    # criterion. Additional full checklist lines are added round-robin when
    # budget permits. No chopping a safety constraint in half or including
    # the user's untrusted query itself.
    blocks: list[dict] = []
    used = len(HEADER)
    for entry in entries:
        source = entry["source"]
        slug = urlsplit(source["repository"]).path.lstrip("/")
        heading = f"{entry['title']} | github.com/{slug} ({source['license']})"
        essential = (
            heading + "\n"
            + "Approach: " + entry["summary"] + "\n"
            + "Verify: " + entry["verification"][0]
        )
        size = len(essential) + (2 if blocks else 0)
        if used + size <= max_chars:
            blocks.append({
                "essential": essential,
                "extra": [],
                "queue": ["Consider: " + x for x in entry["checklist"]]
                         + ["Verify: " + x for x in entry["verification"][1:]],
            })
            used += size
    if not blocks:
        return ""
    # Include as much substantive guidance as the budget allows, but never
    # add incomplete bullets. Prefer broad coverage across matched domains.
    progress = True
    while progress:
        progress = False
        for block in blocks:
            if not block["queue"]:
                continue
            line = block["queue"].pop(0)
            if used + 1 + len(line) <= max_chars:
                block["extra"].append(line)
                used += 1 + len(line)
                progress = True
            elif block["queue"]:
                # A shorter later bullet might fit; continue checking it
                # without exceeding the bounded local list.
                progress = True
    result = HEADER + "\n\n".join(
        block["essential"] + "".join("\n" + extra for extra in block["extra"])
        for block in blocks
    )
    if len(result) > max_chars:  # defensive invariant
        raise SkillCatalogError("Development reference context exceeded its budget.")
    return result


def render_skill_context(skill_ids: Iterable[str], max_chars: int = 1200) -> str:
    """Render references the owner explicitly selected by exact catalog ID.

    Callers may pass the recommendation IDs after appropriate user opt-in.
    This is data for reasoning, never an executable plugin or authorization.
    """
    if isinstance(skill_ids, str):
        raise SkillCatalogError("Pass a list of exact development-skill IDs.")
    ids: list[str] = []
    seen = set()
    try:
        for sid in skill_ids:
            if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
                raise SkillCatalogError("Unknown development-skill ID.")
            if sid in seen:
                continue
            if len(ids) >= MAX_SKILLS:
                raise SkillCatalogError(f"Select at most {MAX_SKILLS} development skills.")
            ids.append(sid)
            seen.add(sid)
    except TypeError:
        raise SkillCatalogError("Pass a list of exact development-skill IDs.") from None
    return _format_context((get_skill(sid) for sid in ids), max_chars)


def retrieve_skills(query: str, limit: int = 3, max_chars: int = 1200) -> str:
    """Suggest and compactly render matching development references.

    This helper does not ask the model to execute anything, fetch a new repo,
    modify files, or override consent. The caller determines whether use of
    local reference suggestions is enabled; returns empty when unrelated.
    """
    suggestions = recommend_skills(query, limit)
    return render_skill_context([s["id"] for s in suggestions], max_chars)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Explore ARK's local development-reference skills.")
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="List reference IDs, titles and categories.")
    listing.add_argument("--category")
    show = sub.add_parser("show", help="Read full reference and provenance by exact ID.")
    show.add_argument("skill_id")
    recommend = sub.add_parser("recommend", help="Suggest skills from a task description.")
    recommend.add_argument("query")
    recommend.add_argument("--limit", type=int, default=3)
    recommend.add_argument("--category")
    context = sub.add_parser("context", help="Render explicitly selected references as bounded advisory context.")
    context.add_argument("skill_ids", nargs="+")
    context.add_argument("--max-chars", type=int, default=1200)
    args = parser.parse_args(argv)
    try:
        if args.action == "list":
            rows = [{"id": s["id"], "title": s["title"], "category": s["category"]} for s in list_skills(args.category)]
            print(json.dumps(rows, indent=2, ensure_ascii=False))
        elif args.action == "show":
            print(json.dumps(get_skill(args.skill_id), indent=2, ensure_ascii=False))
        elif args.action == "recommend":
            print(json.dumps(recommend_skills(args.query, args.limit, category=args.category), indent=2,
                             ensure_ascii=False))
        elif args.action == "context":
            print(render_skill_context(args.skill_ids, args.max_chars))
        return 0
    except SkillCatalogError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
