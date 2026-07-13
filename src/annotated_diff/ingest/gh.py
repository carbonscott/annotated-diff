"""The ``gh`` adapter — authoritative ingestion.

    ad ingest --repo carbonscott/psdata --pr 23

shells out to ``gh`` at BUILD TIME and freezes one PR into a self-contained bundle. This
is the same distinction the guardrail draws between ``git fetch`` and ``git log``:
**ingest touches the network; the running app never does.**

There is no HTTP client anywhere in this module — no ``requests``, no ``httpx``, no
``urllib.request``. GitHub is reached through a ``gh`` subprocess and nothing else, which
is what keeps the runtime venv free of a network stack it is forbidden to use.
(``tests/test_ingest.py::test_ingest_package_imports_no_http_client``.)

Why four ``gh`` calls and not one
---------------------------------
``gh pr view --json`` has no ``baseRefOid`` field — its field list stops at
``baseRefName``, the branch *name*. But ``bundle.json.base_sha`` is required (SCHEMA.md
§1.1) and PR #23's real base is ``e6372b1e58…``, which only the REST payload carries. So:

    gh --version                               provenance (local, no network)
    gh pr view  <n> --repo <r> --json …        the PR payload -> pr.json, VERBATIM
    gh pr diff  <n> --repo <r>                 the diff       -> pr.diff, BYTE-EXACT
    gh api repos/<o>/<r>/pulls/<n> --jq …      base.sha, which `gh pr view` cannot give

All four are ``gh``, all four are subprocesses, all four are build-time. Nothing here
runs while the app is serving.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from annotated_diff.ingest import (
    IngestError,
    PRMeta,
    make_pr_id,
    normalize_state,
    slugify,
    write_bundle,
)

__all__ = ["GhError", "GH_VIEW_FIELDS", "ingest", "split_nwo"]


class GhError(IngestError):
    """A ``gh`` invocation failed. Carries the command and gh's own stderr."""

    def __init__(self, args: list[str], returncode: int, stderr: str) -> None:
        self.args_ = args
        self.returncode = returncode
        self.stderr = stderr.strip()
        super().__init__(
            f"`{' '.join(args)}` failed (exit {returncode})"
            + (f": {self.stderr}" if self.stderr else "")
        )


#: The `gh pr view --json` field set frozen into `pr.json`. Every field the skeleton, the
#: bundle receipt or the view model needs, and nothing that would require a second call.
GH_VIEW_FIELDS = (
    "number",
    "title",
    "author",
    "state",
    "url",
    "body",
    "headRefOid",
    "headRefName",
    "baseRefName",
    "mergeCommit",
    "additions",
    "deletions",
    "changedFiles",
    "files",
    "isDraft",
    "createdAt",
    "updatedAt",
    "mergedAt",
)


def split_nwo(repo: str) -> tuple[str, str]:
    """``carbonscott/psdata`` -> ``("carbonscott", "psdata")``.

    A bare name is rejected rather than guessed: ``gh --repo`` needs the owner when it is
    not standing in a checkout, and silently resolving it from the cwd would make the same
    command mean different things in different directories.
    """
    parts = repo.strip().strip("/").split("/")
    if len(parts) != 2 or not all(parts):
        raise IngestError(
            f"repo must be '<owner>/<name>' (e.g. 'carbonscott/psdata'), got {repo!r}"
        )
    return parts[0], parts[1]


def _run(args: list[str]) -> bytes:
    """Run ``gh`` and return its stdout as RAW BYTES.

    Bytes, not text, and deliberately: ``pr.diff`` must be frozen byte-exact, and Python's
    text mode would run universal-newline translation over it — silently rewriting a CRLF
    in someone's source file and changing the ``body_sha`` of a hunk that never changed.
    """
    try:
        proc = subprocess.run(args, capture_output=True, check=False)  # noqa: S603
    except FileNotFoundError as exc:
        raise GhError(args, 127, "gh: command not found — install the GitHub CLI") from exc
    if proc.returncode != 0:
        raise GhError(args, proc.returncode, proc.stderr.decode("utf-8", "replace"))
    return proc.stdout


def _gh_version() -> str | None:
    """``gh version 2.x`` — local, no network. Best-effort: never fails an ingest."""
    try:
        out = _run(["gh", "--version"]).decode("utf-8", "replace")
    except GhError:
        return None
    first = out.strip().splitlines()[0] if out.strip() else ""
    return first or None


def _base_sha(owner: str, repo: str, number: int) -> str | None:
    """The PR's base commit — the one fact ``gh pr view`` cannot supply.

    Best-effort: a bundle with a null ``base_sha`` is still fully reviewable (nothing in
    the view model or the staleness check reads it; ``head_sha`` is the anchor). Refusing
    to ingest over it would be a worse failure than recording that we do not know.
    """
    try:
        out = _run(
            ["gh", "api", f"repos/{owner}/{repo}/pulls/{number}", "--jq", ".base.sha"]
        )
    except GhError:
        return None
    sha = out.decode("utf-8", "replace").strip()
    return sha or None


def _head_tree(owner: str, repo: str, head_sha: str | None) -> list[str] | None:
    """Every blob path in the repo at the PR's head commit — what AD-322 checks an
    ``impact.target`` against.

    Best-effort, exactly like :func:`_base_sha`: without it AD-322 is skipped (it is a
    WARN, never a gate), so a tree we cannot fetch must not fail an otherwise-good
    ingest.
    """
    if not head_sha:
        return None
    try:
        out = _run(
            [
                "gh", "api",
                f"repos/{owner}/{repo}/git/trees/{head_sha}?recursive=1",
                "--jq", '.tree[] | select(.type=="blob") | .path',
            ]
        )
    except GhError:
        return None
    paths = [ln for ln in out.decode("utf-8", "replace").splitlines() if ln.strip()]
    return paths or None


def ingest(repo: str, number: int, out_dir: Path, *, refresh: bool = False) -> Path:
    """Freeze ``<repo>#<number>`` into ``out_dir/<pr_id>/`` and return the bundle dir.

    ``repo`` is ``owner/name``. The bundle id is ``<name>-<number>`` (``psdata-23``) —
    the directory name, and the first segment of every Ref in it.

    Writes ``bundle.json``, ``pr.json``, ``pr.diff``, ``intent.md`` and ``skeleton.json``.
    Never writes ``annotations.json`` or ``notes.jsonl``, so ``refresh=True`` on a bundle
    that is mid-review re-mints the facts and leaves the judgments and the reviewer's
    notes untouched (SCHEMA.md §6.3).
    """
    owner, name = split_nwo(repo)
    number = int(number)

    pr_json_bytes = _run(
        [
            "gh", "pr", "view", str(number),
            "--repo", f"{owner}/{name}",
            "--json", ",".join(GH_VIEW_FIELDS),
        ]
    )
    try:
        payload = json.loads(pr_json_bytes.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise GhError(["gh", "pr", "view"], 0, f"gh returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise GhError(["gh", "pr", "view"], 0, "gh returned a non-object payload")

    diff_bytes = _run(["gh", "pr", "diff", str(number), "--repo", f"{owner}/{name}"])

    author = payload.get("author") or {}
    merge = payload.get("mergeCommit") or {}
    body = payload.get("body")
    if not isinstance(body, str):
        # An empty PR body is legal on GitHub. An intent-less bundle is a real (and
        # reviewable) state — the review then has no primary axis, which is itself a
        # finding. Do not invent prose to fill it.
        body = ""

    title = str(payload.get("title") or "")
    meta = PRMeta(
        pr_id=make_pr_id(name, number),
        repo=name.lower(),
        owner=owner,
        number=number,
        url=str(payload.get("url") or f"https://github.com/{owner}/{name}/pull/{number}"),
        title=title,
        slug=slugify(title),
        state=normalize_state(payload.get("state")),
        author=(author.get("login") if isinstance(author, dict) else None) or None,
        head_sha=payload.get("headRefOid") or None,
        base_sha=_base_sha(owner, name, number),
        merge_commit=(merge.get("oid") if isinstance(merge, dict) else None) or None,
        diff_source="pr",  # `gh pr diff` renders the PR diff, not a first-parent merge diff
        gh_version=_gh_version(),
    )

    return write_bundle(
        out_dir,
        meta,
        diff_bytes=diff_bytes,
        pr_json_bytes=pr_json_bytes,
        body=body,
        ingested_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        refresh=refresh,
        tree_paths=_head_tree(owner, name, meta.head_sha),
    )
