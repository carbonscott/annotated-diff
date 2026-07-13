"""The portfolio adapter — read-only, offline, and the proof that the ingest port is clean.

The pr-review portfolio (``/home/exedev/projects/min-lcls2/pr-review-2026-07-12/``) was
**rejected as the input unit** (DESIGN.md decision (a)): its payload is ``old/`` + ``new/``
whole-file snapshots for a vimdiff walk, it has no hunk identity and no head SHA, its
metadata is prose, and its unit is a 59-PR window across 6 repos.

It survives as this adapter, and the adapter is not a hedge — it is the *receipt* on the
claim that ingestion is a port. The same core must mint the same skeleton from either
source, so we hold the two side by side and measure the difference. There is exactly one,
and it is the one SCHEMA.md §6.2 predicted:

    9/9 body_sha identical · 9/9 (o,n) identical · skeleton_sha identical
    5/9 @@ headers differ — purely in git's trailing xfuncname label

which is precisely why ``body_sha`` hashes the body and the ``o``/``n`` start lines and
never the ``@@`` header. Hashing the header would mark 5 of 9 hunks falsely STALE merely
by switching adapter — the staleness detector firing on its own ingest path.
(``tests/test_ingest.py::test_gh_and_portfolio_skeletons_differ_only_in_headers``.)

**The portfolio is READ-ONLY by guardrail.** This module opens it for reading and never
for writing, and :func:`ingest` refuses outright to place a bundle inside it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from annotated_diff import diff as diff_mod
from annotated_diff.ingest import (
    IngestError,
    PRMeta,
    make_pr_id,
    normalize_state,
    slugify,
    write_bundle,
)

__all__ = ["PortfolioError", "PortfolioPR", "read_portfolio", "ingest"]


class PortfolioError(IngestError):
    """A portfolio PR directory could not be read as a PR."""


# `# PR #23 — fix(perf-01): actually coalesce the batch read (…)`
_TITLE_RE = re.compile(r"^#\s+PR\s+#(?P<number>\d+)\s*[—\-–:]\s*(?P<title>.+?)\s*$", re.M)
# `- **Repo:** carbonscott/psdata   **State:** MERGED   **Date:** 2026-07-11`
_REPO_RE = re.compile(r"\*\*Repo:\*\*\s*(?P<owner>[^/\s]+)/(?P<repo>[^\s*]+)")
_STATE_RE = re.compile(r"\*\*State:\*\*\s*(?P<state>[A-Za-z]+)")
_URL_RE = re.compile(r"\*\*URL:\*\*\s*(?P<url>\S+)")
# `- **Size:** +521/-27 across 4 file(s)`
_SIZE_RE = re.compile(r"\*\*Size:\*\*\s*\+(?P<add>\d+)/-(?P<del>\d+)\s+across\s+(?P<files>\d+)")
# The heading that opens the verbatim body. Everything after it, to EOF, IS the body.
_INTENT_RE = re.compile(r"^#{1,6}\s+Intent\b.*$", re.M)
# `| M | `run_tests.sh` | +1/-0 | tests |`
_FILE_ROW_RE = re.compile(
    r"^\|\s*(?P<st>[A-Z])\s*\|\s*`(?P<path>[^`]+)`\s*\|\s*\+(?P<add>\d+)/-(?P<del>\d+)\s*\|", re.M
)

_STATUS_BY_LETTER = {"A": "added", "M": "modified", "D": "removed", "R": "renamed"}


@dataclass(frozen=True, slots=True)
class PortfolioPR:
    """What a portfolio PR directory can actually tell us.

    Note what is absent: ``author``, ``head_sha``, ``base_sha``, ``merge_commit``. The
    portfolio records none of them — which is exactly DESIGN.md's objection #2 to using it
    as the input ("no hunk identity, no head SHA"), reproduced here as four ``None``s
    instead of four inventions.
    """

    pr_dir: Path
    owner: str
    repo: str
    number: int
    title: str
    state: str
    url: str
    intent: str
    diff_text: str
    declared_stats: dict  # {additions, deletions, files} as the README ADVERTISES them
    declared_files: list[dict]  # the README's file table — cross-check only, never trusted


def _extract_intent(readme: str) -> str:
    """Everything after the ``## Intent`` heading, to EOF — the PR body, verbatim.

    Deliberately NOT "up to the next ``##``": the body carries its own ``##`` headings
    (PR #23's opens with ``## PERF-01`` and runs through ``## Fix`` and ``## Proof``), so
    a section-scanner would silently truncate the intent at its first internal heading and
    hand the reviewer a fragment of the one document the tool promises never to summarize.
    The portfolio generator emits Intent last, and the body runs to the end of the file.

    Measured: for PR #23 this returns the GitHub PR body byte-for-byte — all 2665
    characters of it.
    """
    m = _INTENT_RE.search(readme)
    if m is None:
        raise PortfolioError(
            "README.md has no '## Intent' section — intent is the primary review axis "
            "and this adapter will not fabricate one"
        )
    # Drop the blank line the generator puts between the heading and the body; keep every
    # byte of the body itself.
    return readme[m.end() :].lstrip("\n").rstrip("\n")


def read_portfolio(pr_dir: Path) -> PortfolioPR:
    """Read one portfolio PR directory. Opens files for READING only."""
    pr_dir = Path(pr_dir)
    readme_p = pr_dir / "README.md"
    diff_p = pr_dir / "pr.diff"
    for p in (readme_p, diff_p):
        if not p.is_file():
            raise PortfolioError(f"{pr_dir} is not a portfolio PR directory: missing {p.name}")

    readme = readme_p.read_text(encoding="utf-8")
    diff_text = diff_p.read_text(encoding="utf-8")

    m_title = _TITLE_RE.search(readme)
    if m_title is None:
        raise PortfolioError(f"{readme_p} has no '# PR #<n> — <title>' heading")
    m_repo = _REPO_RE.search(readme)
    if m_repo is None:
        raise PortfolioError(f"{readme_p} has no '**Repo:** <owner>/<name>' line")

    m_state = _STATE_RE.search(readme)
    m_url = _URL_RE.search(readme)
    m_size = _SIZE_RE.search(readme)

    owner, repo = m_repo.group("owner"), m_repo.group("repo")
    number = int(m_title.group("number"))

    declared_stats = (
        {
            "additions": int(m_size.group("add")),
            "deletions": int(m_size.group("del")),
            "files": int(m_size.group("files")),
        }
        if m_size
        else {}
    )
    declared_files = [
        {
            "path": r.group("path"),
            "status": _STATUS_BY_LETTER.get(r.group("st"), "modified"),
            "additions": int(r.group("add")),
            "deletions": int(r.group("del")),
        }
        for r in _FILE_ROW_RE.finditer(readme)
    ]

    return PortfolioPR(
        pr_dir=pr_dir,
        owner=owner,
        repo=repo,
        number=number,
        title=m_title.group("title").strip(),
        state=normalize_state(m_state.group("state") if m_state else None),
        url=(m_url.group("url") if m_url else f"https://github.com/{owner}/{repo}/pull/{number}"),
        intent=_extract_intent(readme),
        diff_text=diff_text,
        declared_stats=declared_stats,
        declared_files=declared_files,
    )


def _synth_pr_json(pr: PortfolioPR, meta: PRMeta, files: list) -> dict:
    """A ``pr.json`` shaped like the ``gh pr view`` payload, from what the portfolio knows.

    ``pr.json`` is required (AD-102) and AD-106 checks ``intent.md`` is byte-equal to
    ``pr.json.body``, so the offline bundle must carry one. It is a RECONSTRUCTION, not a
    capture, and it says so: the fields the portfolio cannot know are ``null``, not
    plausible-looking guesses. ``files[]`` is regenerated from the diff we just parsed —
    never copied from the README's prose table, which is exactly the "its metadata is
    prose" trap.
    """
    return {
        "number": pr.number,
        "title": pr.title,
        "author": {"login": meta.author} if meta.author else None,
        "state": pr.state.upper(),
        "url": pr.url,
        "body": pr.intent,
        "headRefOid": meta.head_sha,
        "headRefName": None,
        "baseRefName": None,
        "mergeCommit": {"oid": meta.merge_commit} if meta.merge_commit else None,
        "additions": sum(f.additions for f in files),
        "deletions": sum(f.deletions for f in files),
        "changedFiles": len(files),
        "files": [
            {"path": f.path, "additions": f.additions, "deletions": f.deletions}
            for f in files
        ],
        "_source": "portfolio",  # this payload was reconstructed offline, not fetched
    }


def ingest(
    pr_dir: Path,
    out_dir: Path,
    *,
    provenance: dict | None = None,
    refresh: bool = False,
) -> Path:
    """Ingest one portfolio PR directory into a bundle. Returns the bundle dir.

    ``provenance`` may supply only the four facts the portfolio cannot know —
    ``author``, ``head_sha``, ``base_sha``, ``merge_commit``. Omit it and they are ``null``:
    an honest "we do not know" beats a fabricated head SHA, which would silently disarm the
    force-push detector (§6.3).

    **Never writes into the portfolio.** The guard below is not decoration: an ``out_dir``
    that lands inside the source tree would have this adapter mutating a directory the
    project declares read-only, and it would do it while looking like a successful ingest.
    """
    pr_dir = Path(pr_dir).resolve()
    out_resolved = Path(out_dir).resolve()
    if out_resolved == pr_dir or out_resolved.is_relative_to(pr_dir):
        raise PortfolioError(
            f"refusing to write into the portfolio: {out_resolved} is inside {pr_dir}. "
            f"The portfolio is READ-ONLY; bundles are written elsewhere."
        )

    pr = read_portfolio(pr_dir)
    files = diff_mod.parse_diff(pr.diff_text)

    meta = PRMeta(
        pr_id=make_pr_id(pr.repo, pr.number),
        repo=pr.repo.lower(),
        owner=pr.owner,
        number=pr.number,
        url=pr.url,
        title=pr.title,
        slug=slugify(pr.title),
        state=pr.state,
        # The portfolio knows none of these. It says so, rather than guessing.
        author=None,
        head_sha=None,
        base_sha=None,
        merge_commit=None,
        diff_source="pr",
        gh_version=None,  # no `gh` was involved: this adapter is fully offline
    ).with_provenance(provenance)

    pr_json = _synth_pr_json(pr, meta, files)
    pr_json_bytes = (json.dumps(pr_json, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    return write_bundle(
        Path(out_dir),
        meta,
        # The portfolio's pr.diff, re-encoded from the text we read. Byte-exact for any
        # UTF-8 input, which every diff in the portfolio is.
        diff_bytes=pr.diff_text.encode("utf-8"),
        pr_json_bytes=pr_json_bytes,
        body=pr.intent,
        ingested_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        refresh=refresh,
    )
