"""Ingestion — the port that freezes ONE PR into a self-contained bundle.

Two adapters, one core:

    gh.py         the authoritative adapter. Shells out to ``gh`` at BUILD TIME (like
                  ``git fetch``) and freezes the PR to disk.
    portfolio.py  a read-only offline adapter over the pr-review portfolio directory.
                  It exists to PROVE this port is clean: the same core must mint the
                  same skeleton from either source.

Everything below the adapters is shared and pure. :func:`mint_skeleton` is the ONLY
place ``skeleton.json`` is built, so the two adapters cannot drift apart — and the fact
that they don't is the thing ``tests/test_ingest.py`` measures.

**The running app makes zero network calls.** Nothing in this package imports an HTTP
client; ``gh.py`` reaches GitHub through a ``gh`` subprocess and nothing else.
``tests/test_ingest.py::test_ingest_package_imports_no_http_client`` enforces that
mechanically.

Hard rules obeyed here (SCHEMA.md §1):

- Every whole-file write is ``tmp`` + ``fsync`` + ``os.replace`` — POSIX-atomic, so a
  concurrent reader never sees a half-written file.
- Ingest writes exactly five files: ``bundle.json``, ``pr.json``, ``pr.diff``,
  ``intent.md``, ``skeleton.json`` — plus ``tree.txt`` when the adapter can supply the
  repo's head tree (it is what AD-322 checks an ``impact.target`` against; absent, that
  check is skipped). It NEVER writes ``annotations.json`` (the agent's judgments) and
  NEVER writes ``notes.jsonl`` (the reviewer's irreplaceable words). ``--refresh``
  re-mints them and leaves those two exactly as they are (SCHEMA.md §6.3).
- ``intent.md`` is the PR body. Never summarized, never reflowed.
- ``stats`` and ``shape`` are COMPUTED from ``pr.diff`` by :mod:`annotated_diff.diff`.
  They are never read back from GitHub's own counters and never authored by an agent.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path

from annotated_diff import diff as diff_mod
from annotated_diff.ids import format_ref

__all__ = [
    "PRMeta",
    "IngestError",
    "BundleExistsError",
    "SKELETON_VERSION",
    "BUNDLE_VERSION",
    "INGEST_FILES",
    "OPTIONAL_INGEST_FILES",
    "slugify",
    "normalize_state",
    "make_pr_id",
    "mint_skeleton",
    "write_bundle",
    "atomic_write_bytes",
    "atomic_write_text",
    "atomic_write_json",
]

SKELETON_VERSION = 1
BUNDLE_VERSION = 1

#: The five files ingest owns. `annotations.json` and `notes.jsonl` are NOT here, and
#: that omission is load-bearing: re-ingesting must never touch the two files that
#: cannot be regenerated from GitHub (SCHEMA.md §1, §6.3).
INGEST_FILES = ("bundle.json", "pr.json", "pr.diff", "intent.md", "skeleton.json")

#: Written only when the adapter can supply it. `tree.txt` is the repo's head tree, one
#: blob path per line — the only thing AD-322 (an `impact.target` naming a file the repo
#: does not contain) has to check against, since a zero-network bundle carries no other
#: copy of it. Its absence downgrades AD-322 to a skip, never to a failure.
OPTIONAL_INGEST_FILES = ("tree.txt",)

#: SCHEMA.md §5.1 — the pr_id is the first segment of every Ref, so it must satisfy the
#: Ref grammar or nothing in the bundle can be anchored.
_PR_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*-[1-9][0-9]*$")

_SLUG_MAX = 40


class IngestError(RuntimeError):
    """Ingestion could not produce a bundle."""


class BundleExistsError(IngestError):
    """The bundle already exists and ``refresh`` was not requested."""


# --------------------------------------------------------------------------- #
# Atomic whole-file writes (SCHEMA.md §1)
# --------------------------------------------------------------------------- #


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically: tmp + fsync + ``os.replace``.

    The serve shim is a ``ThreadingHTTPServer``; two handlers rebuilding a derived file
    concurrently would otherwise truncate each other and serve a blank page. ``os.replace``
    is POSIX-atomic within a filesystem, so a reader sees either the old file or the new
    one — never a torn one. The tmp file is created in the SAME directory, because
    ``os.replace`` across filesystems is not atomic (and not even permitted).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def atomic_write_text(path: Path, text: str) -> None:
    """Atomic write of UTF-8 text with NO newline translation.

    ``newline=''`` semantics on purpose: ``intent.md`` is the PR body byte-for-byte, and a
    body containing CRLF must reach disk as CRLF or AD-106 (intent.md == pr.json.body)
    would fail against the payload we just froze next to it.
    """
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, doc: dict) -> None:
    """Atomic write of a pretty-printed JSON document, newline-terminated.

    ``ensure_ascii=False`` so a non-ASCII path or title stays legible in the file a human
    is expected to ``git diff``.
    """
    atomic_write_text(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- #
# Provenance
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class PRMeta:
    """Everything about a PR that is NOT the diff.

    The four fields an offline source genuinely cannot know — ``author``, ``head_sha``,
    ``base_sha``, ``merge_commit`` — are nullable. ``portfolio.py`` leaves them ``None``
    rather than inventing them; a fabricated head SHA would silently defeat the one
    mechanism (§6.3) that detects a force-push.
    """

    pr_id: str
    repo: str  # short name: "psdata"
    owner: str  # "carbonscott"
    number: int
    url: str
    title: str
    slug: str
    state: str  # open | closed | merged
    author: str | None = None
    head_sha: str | None = None
    base_sha: str | None = None
    merge_commit: str | None = None
    diff_source: str = "pr"  # SCHEMA.md §1.1: "pr" | "merge-first-parent"
    gh_version: str | None = None

    @property
    def nwo(self) -> str:
        """``owner/repo`` — the form ``gh --repo`` wants."""
        return f"{self.owner}/{self.repo}"

    def with_provenance(self, prov: dict | None) -> PRMeta:
        """Fill in the fields an offline adapter cannot discover.

        This is how ``portfolio.py`` can mint a *complete* bundle when the caller already
        knows the SHAs (e.g. from a previous ``gh`` ingest). Only the four unknowable
        fields may be supplied; everything else is derived from the source and cannot be
        overridden, so provenance can never quietly rewrite a fact.
        """
        if not prov:
            return self
        allowed = {"author", "head_sha", "base_sha", "merge_commit"}
        unknown = set(prov) - allowed
        if unknown:
            raise IngestError(
                f"provenance may only supply {sorted(allowed)}; got {sorted(unknown)}"
            )
        return replace(self, **{k: v for k, v in prov.items() if v is not None})


def normalize_state(state: str | None) -> str:
    """GitHub's ``MERGED`` -> SCHEMA.md §2.1's ``merged``."""
    s = (state or "").strip().lower()
    return s if s in ("open", "closed", "merged") else "open"


def make_pr_id(repo: str, number: int) -> str:
    """``psdata`` + ``23`` -> ``psdata-23`` — the bundle id and the first Ref segment.

    Lowercased, because SCHEMA.md §5.1's ``repo`` production is lowercase and a Ref that
    does not parse cannot anchor a note. Validated here rather than at first use, so a
    repo we cannot anchor fails at ingest instead of at the reviewer's first note.
    """
    pr_id = f"{repo.strip().lower()}-{int(number)}"
    if not _PR_ID_RE.match(pr_id):
        raise IngestError(
            f"cannot form a bundle id from repo={repo!r} number={number!r}: "
            f"'{pr_id}' is not a valid pr_id (expected e.g. 'psdata-23')"
        )
    return pr_id


def slugify(title: str, max_len: int = _SLUG_MAX) -> str:
    """A stable, URL-safe slug derived from the PR title.

    The sample view document carries ``prs[].slug`` and the left rail's search predicate
    matches over ``title + summary + slug`` (UI-SPEC R2). It is a pure function of the
    title, so BOTH adapters compute the same one and ``bundle.json`` cannot disagree with
    itself across a re-ingest. Truncation lands on a word boundary; it does not try to
    reproduce the portfolio's directory naming, which is a different (and lossy) scheme.
    """
    norm = unicodedata.normalize("NFKD", title or "")
    norm = norm.encode("ascii", "ignore").decode("ascii").lower()
    words = [w for w in re.split(r"[^a-z0-9]+", norm) if w]
    out: list[str] = []
    for w in words:
        candidate = "-".join([*out, w])
        if out and len(candidate) > max_len:
            break
        out.append(w)
        if len("-".join(out)) >= max_len:
            break
    return "-".join(out)[:max_len].strip("-")


# --------------------------------------------------------------------------- #
# The worksheet — SCHEMA.md §2
# --------------------------------------------------------------------------- #


def mint_skeleton(meta: PRMeta, diff_text: str) -> dict:
    """Mint ``skeleton.json`` — the worksheet handed TO the agent.

    THE one place a skeleton is built. Both adapters call it, which is what makes
    "same core, same skeleton, either source" a checkable claim rather than a hope.

    Its whole job is to hand the agent stable ids so it never counts hunks in its head:
    every file, every ``h1..hN``, the ``@@`` header, ``o``/``n``, the ``body_sha``, the
    pre-formatted Ref, and the byte span of the body inside ``pr.diff``. The agent must
    never have to guess a hunk id, and it must never have to build a Ref string.

    Every number here is COMPUTED from the diff. Nothing is trusted from GitHub's
    counters and nothing may be authored by an agent (DESIGN.md, "computed facts are
    never trusted"; SCHEMA.md §2.4 / AD-311).
    """
    files = diff_mod.parse_diff(diff_text)

    files_out = []
    for f in files:
        hunks_out = []
        for h in f.hunks:
            hunks_out.append(
                {
                    "id": h.id,
                    # Pre-formatted so the agent never string-builds an anchor (§2.1).
                    "ref": format_ref(meta.pr_id, f.path, h.id),
                    # VERBATIM, incl. its xfuncname label. Display only. NEVER hashed (§6.2).
                    "header": h.header,
                    "o": h.o,
                    "o_lines": h.o_lines,
                    "n": h.n,
                    "n_lines": h.n_lines,
                    "additions": h.additions,
                    "deletions": h.deletions,
                    "body_sha": h.body_sha,
                    # Byte span of the body inside pr.diff: build_view slices the text out
                    # rather than duplicating one line of diff into another file (§2.1).
                    "body_offset": h.body_offset,
                    "body_len": h.body_len,
                }
            )
        files_out.append(
            {
                "path": f.path,
                "old_path": f.old_path,
                "status": f.status,
                "additions": f.additions,
                "deletions": f.deletions,
                "hunk_count": len(f.hunks),
                "hunks": hunks_out,
            }
        )

    n_hunks = sum(len(f.hunks) for f in files)
    return {
        "schema_version": SKELETON_VERSION,
        "pr_id": meta.pr_id,
        "repo": meta.repo,
        "owner": meta.owner,
        "number": meta.number,
        "title": meta.title,
        # A POINTER, not a copy: the body is verbatim in intent.md and is never inlined
        # here, so there is no second copy to drift (§2.1).
        "intent_file": "intent.md",
        "state": meta.state,
        "author": meta.author,
        "head_sha": meta.head_sha,
        "base_sha": meta.base_sha,
        "stats": diff_mod.compute_stats(files),
        "shape": diff_mod.compute_shape(files),
        "skeleton_sha": diff_mod.skeleton_sha(files),
        "files": files_out,
        # The coverage contract, restated as a checklist so `ad coverage --fail-under 100`
        # and the agent read the same numbers (§2.5).
        "annotation_slots": {
            "summary": 1,
            "flags": "1..6",
            "file_summaries": len(files),
            "hunk_notes": n_hunks,
            "impacts": "0..N",
            "graph_nodes": f">={len(files)}",
        },
    }


def mint_bundle_json(meta: PRMeta, skeleton: dict, ingested_at: str) -> dict:
    """``bundle.json`` — the ingest receipt (SCHEMA.md §1.1).

    Freezes *what was fetched and how*, so staleness (§6) is a comparison against a known
    point. ``skeleton_sha`` is duplicated from the skeleton on purpose: it is the anchor a
    re-ingest compares against, and AD-104 checks the two agree.
    """
    return {
        "schema_version": BUNDLE_VERSION,
        "pr_id": meta.pr_id,
        "repo": meta.repo,
        "owner": meta.owner,
        "number": meta.number,
        "slug": meta.slug,
        "url": meta.url,
        "ingested_at": ingested_at,
        # Recorded, NEVER hashed into hunk identity: the two sources emit different @@
        # labels for identical bodies (§6.2).
        "diff_source": meta.diff_source,
        "base_sha": meta.base_sha,
        "head_sha": meta.head_sha,
        "merge_commit": meta.merge_commit,
        "gh_version": meta.gh_version,
        "skeleton_sha": skeleton["skeleton_sha"],
    }


def _intent_bytes(body: str) -> str:
    """The PR body, VERBATIM — never summarized, never reflowed.

    The one concession: a single trailing newline is added when the body lacks one, so the
    file is POSIX-clean. That is not a reflow, and it is not a summary — and AD-106, the
    check that guards this very invariant, compares ``intent.rstrip("\\n")`` to
    ``body.rstrip("\\n")``, which is the contract itself declaring the trailing newline
    non-semantic. Nothing else is touched: not CRLF, not trailing spaces, not the leading
    blank line an author may have typed.
    """
    return body if body.endswith("\n") else body + "\n"


def write_bundle(
    out_dir: Path,
    meta: PRMeta,
    *,
    diff_bytes: bytes,
    pr_json_bytes: bytes,
    body: str,
    ingested_at: str,
    refresh: bool = False,
    tree_paths: list[str] | None = None,
) -> Path:
    """Freeze one PR into ``out_dir/<pr_id>/`` and return the bundle directory.

    Writes :data:`INGEST_FILES`, plus :data:`OPTIONAL_INGEST_FILES` when the adapter
    supplied the material for them. It does not create, touch, truncate or read
    ``annotations.json`` or ``notes.jsonl`` — those are the two files in the system that
    cannot be regenerated from GitHub, and a re-ingest must leave them exactly as they
    are (SCHEMA.md §6.3). Re-ingesting a bundle mid-review is therefore safe.
    """
    out_dir = Path(out_dir)
    bundle_dir = out_dir / meta.pr_id

    if bundle_dir.exists() and not refresh:
        raise BundleExistsError(
            f"bundle {bundle_dir} already exists — pass refresh=True "
            f"(`ad ingest --refresh`) to re-mint it"
        )

    diff_text = diff_bytes.decode("utf-8")
    skeleton = mint_skeleton(meta, diff_text)
    bundle = mint_bundle_json(meta, skeleton, ingested_at)

    bundle_dir.mkdir(parents=True, exist_ok=True)

    # pr.diff and pr.json are frozen BYTE-EXACT: they are the evidence every other file in
    # the bundle is derived from, and `ad validate` re-derives the skeleton from these
    # bytes (AD-104). Decode-then-re-encode would quietly normalize them.
    atomic_write_bytes(bundle_dir / "pr.diff", diff_bytes)
    atomic_write_bytes(bundle_dir / "pr.json", pr_json_bytes)
    atomic_write_text(bundle_dir / "intent.md", _intent_bytes(body))
    atomic_write_json(bundle_dir / "skeleton.json", skeleton)
    atomic_write_json(bundle_dir / "bundle.json", bundle)

    # tree.txt — OPTIONAL. One head-tree path per line. AD-322 (impact.target names a
    # file that does not exist in the repo) cannot fire without it, and a zero-network
    # bundle carries no other copy of the repo tree. Best-effort at ingest; when the
    # adapter cannot supply it the check is simply skipped.
    if tree_paths:
        atomic_write_text(bundle_dir / "tree.txt", "\n".join(tree_paths) + "\n")

    return bundle_dir
