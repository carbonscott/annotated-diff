"""Validation — the payback for the one weakness the architecture conceded.

The bundle has no write-time foreign keys. A database's
``FOREIGN KEY(hunk_id) REFERENCES hunk(id)`` makes an anchor to a file the PR does
not contain *structurally impossible*; plain files make it merely **detectable**.
So detection must be total, and it must be a gate.

This module implements every rule in SCHEMA.md §7 **with its exact error string** —
those strings are part of the contract, including the did-you-mean:

    ERROR AD-302: no such hunk h9 in src/psdata/index.py (has h1..h2) — did you mean h2?

Public surface
--------------
``validate(bundle_dir) -> list[str]``
    Every finding, ERROR- and WARN-prefixed, sorted by code. Exit-code semantics
    live in cli.py: exit 1 iff any line starts with ``ERROR`` (see `has_errors`),
    exit 2 iff `validate_detail(...).fatal` (the scan could not run).

``validate_anchor(bundle_dir, path, hunk_id) -> str | None``
    The note-save path calls this BEFORE appending. DESIGN.md#conceded-weakness
    forbids the note endpoint from being a dumb byte-sink: a note anchored to h9 of
    a 2-hunk file must be rejected with a did-you-mean, not persisted to render
    nowhere and be findable by nothing.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from annotated_diff import notes as notes_mod

__all__ = [
    "Finding",
    "Report",
    "validate",
    "validate_detail",
    "validate_anchor",
    "validate_ref",
    "has_errors",
    "coerce_view_pr_to_annotations",
    "load_skeleton",
    "skeleton_index",
    "stamp_body_sha",
    "REQUIRED_FILES",
    "FACT_FIELDS",
    "FORBIDDEN_DIFF_FIELDS",
]

# --------------------------------------------------------------------------- #
# the Ref parser lives in ids.py and NOWHERE else. Until it lands, a fallback
# implementing SCHEMA.md §5.3 verbatim keeps this module testable; the moment
# ids.py exists it is used instead (tests/test_schema.py asserts this).
# --------------------------------------------------------------------------- #

try:  # pragma: no cover - exercised both ways depending on build order
    from annotated_diff.ids import parse_ref as _ids_parse_ref  # type: ignore

    HAVE_IDS = True
except Exception:  # ImportError, or a half-built ids.py
    _ids_parse_ref = None  # type: ignore[assignment]
    HAVE_IDS = False


@dataclass(frozen=True)
class _FallbackRef:
    pr_id: str
    path: str | None = None
    hunk_id: str | None = None


_PR_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*-[1-9][0-9]*$")
_HUNK_ID_RE = re.compile(r"^h[1-9][0-9]*$")
_IMPACT_ID_RE = re.compile(r"^i[1-9][0-9]*$")
_SHA_RE = re.compile(r"^sha256:[0-9a-f]{16}$")
# SCHEMA.md §3.3 $defs/path — no leading '/', no '..' segment, no '#', no newline.
_PATH_RE = re.compile(r"^(?!/)(?!.*(^|/)\.\.(/|$))[^#\n]+$")
_NODE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def _fallback_parse_ref(s: str) -> _FallbackRef:
    """SCHEMA.md §5.3, verbatim. Deleted the day ids.py lands."""
    if not isinstance(s, str) or not s:
        raise ValueError("empty ref")
    if "\n" in s or s.startswith("/"):
        raise ValueError("bad ref")
    locator, _, hunk_id = s.rpartition("#")
    if not locator:  # no '#' in the string
        locator, hunk_id = s, ""
    if hunk_id and not _HUNK_ID_RE.match(hunk_id):
        raise ValueError("bad hunk id")
    pr_id, _, path = locator.partition("/")
    if not _PR_ID_RE.match(pr_id):
        raise ValueError("bad pr id")
    if path:
        if not _PATH_RE.match(path):
            raise ValueError("bad path")
    elif hunk_id:
        raise ValueError("hunk id without a path")
    return _FallbackRef(pr_id, path or None, hunk_id or None)


def parse_ref(s: str):
    """Parse a typed Ref. Delegates to ids.py when it exists."""
    if _ids_parse_ref is not None:
        return _ids_parse_ref(s)
    return _fallback_parse_ref(s)


def _ref_parts(ref: Any) -> tuple[str, str | None, str | None]:
    return (
        getattr(ref, "pr_id"),
        getattr(ref, "path", None) or None,
        getattr(ref, "hunk_id", None) or None,
    )


# --------------------------------------------------------------------------- #
# constants
# --------------------------------------------------------------------------- #

#: Files a bundle cannot be validated without (SCHEMA.md §1). `annotations.json`
#: and `notes.jsonl` are NOT required: an un-annotated bundle is a valid bundle
#: (the silent-no-op gate is `ad coverage --fail-under`, §7.5, not `ad validate`).
REQUIRED_FILES = ("bundle.json", "pr.json", "pr.diff", "intent.md", "skeleton.json")

#: AD-310 — facts owned by skeleton.json; the agent must never re-author them.
FACT_FIELDS = ("title", "intent", "stats", "state", "author", "head_sha")

#: AD-312 — diff text lives in pr.diff and NOWHERE else. Order is the report order.
FORBIDDEN_DIFF_FIELDS = ("body", "header", "o", "n", "lines", "diff", "patch")

FLAG_KINDS = ("ok", "under", "over", "risk")
NODE_GROUPS = ("changed", "downstream", "uses", "tests", "docs")
SHAPE_KEYS = ("src", "tests", "docs", "bench")

#: An optional ingest artifact: one head-tree path per line. AD-322 needs the repo
#: tree, which a self-contained, zero-network bundle does not otherwise carry; when
#: it is absent the check is skipped (it is a WARN, never a gate).
TREE_FILE = "tree.txt"

_MAX_PROSE = 2000


# --------------------------------------------------------------------------- #
# findings
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Finding:
    """One validation result. `message` is the contract string, prefix included."""

    code: str
    level: str  # "ERROR" | "WARN"
    message: str
    path: str | None = None
    hunk_id: str | None = None
    lineno: int | None = None
    did_you_mean: str | None = None
    seq: int = field(default=0, repr=False, compare=False)


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    #: True when the bundle could not be read at all — cli exits 2 (SCHEMA.md §7).
    fatal: bool = False
    stale_hunks: int = 0
    counts: dict = field(default_factory=dict)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "ERROR"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "WARN"]

    def messages(self) -> list[str]:
        return [f.message for f in self.findings]

    def summary_line(self) -> str:
        c = self.counts
        return (
            f"{c.get('pr_id', '?')} · {c.get('files', 0)} files · {c.get('hunks', 0)} hunks · "
            f"{c.get('flags', 0)} flags · {c.get('impacts', 0)} impacts · "
            f"{self.stale_hunks} stale hunks · {len(self.errors)} schema errors"
        )


class _Collector:
    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self._n = 0

    def add(self, code: str, level: str, message: str, **kw) -> Finding:
        self._n += 1
        f = Finding(code=code, level=level, message=f"{level} {code}: {message}", seq=self._n, **kw)
        self.findings.append(f)
        return f

    def error(self, code: str, message: str, **kw) -> Finding:
        return self.add(code, "ERROR", message, **kw)

    def warn(self, code: str, message: str, **kw) -> Finding:
        return self.add(code, "WARN", message, **kw)

    def sorted(self) -> list[Finding]:
        # Deterministic: by code, then by discovery order (SCHEMA.md §7.6's receipt
        # lists AD-301, AD-301, AD-311, AD-312 ×4, AD-321 — i.e. code order).
        return sorted(self.findings, key=lambda f: (f.code, f.seq))


def has_errors(messages: list[str]) -> bool:
    """cli.py's exit-1 predicate."""
    return any(m.startswith("ERROR") for m in messages)


# --------------------------------------------------------------------------- #
# did-you-mean
# --------------------------------------------------------------------------- #


def _nearest_path(bad: str, candidates: list[str]) -> str | None:
    if not candidates:
        return None
    hit = difflib.get_close_matches(bad, candidates, n=1, cutoff=0.6)
    if hit:
        return hit[0]
    # Always offer *something*: the contract's message form is a did-you-mean.
    return max(candidates, key=lambda c: difflib.SequenceMatcher(None, bad, c).ratio())


def _hunk_range(ids: list[str]) -> str:
    if not ids:
        return ""
    if len(ids) == 1:
        return ids[0]
    return f"{ids[0]}..{ids[-1]}"


def _nearest_hunk(bad: str, ids: list[str]) -> str | None:
    """Clamp to the file's actual h1..hN range (SCHEMA.md §7.3)."""
    if not ids:
        return None
    m = re.match(r"^h(\d+)$", str(bad))
    if not m:
        return ids[-1]
    want = int(m.group(1))
    nums = [int(i[1:]) for i in ids]
    clamped = min(max(want, min(nums)), max(nums))
    return f"h{clamped}"


def _no_such_file(pr_id: str, bad: str, candidates: list[str]) -> tuple[str, str | None]:
    near = _nearest_path(bad, candidates)
    if near is None:
        return f"no such file in {pr_id}", None
    return f"no such file in {pr_id} — did you mean {near}?", near


def _no_such_hunk(bad: str, path: str, ids: list[str]) -> tuple[str, str | None]:
    if not ids:
        return f"no such hunk {bad} in {path} (has no hunks)", None
    near = _nearest_hunk(bad, ids)
    return (
        f"no such hunk {bad} in {path} (has {_hunk_range(ids)}) — did you mean {near}?",
        near,
    )


# --------------------------------------------------------------------------- #
# skeleton access
# --------------------------------------------------------------------------- #


def load_skeleton(bundle_dir: Path | str) -> dict:
    return json.loads((Path(bundle_dir) / "skeleton.json").read_text(encoding="utf-8"))


def skeleton_index(skeleton: dict) -> dict[str, dict[str, str | None]]:
    """``{path: {hunk_id: body_sha}}``, insertion-ordered by diff order."""
    idx: dict[str, dict[str, str | None]] = {}
    for f in skeleton.get("files", []) or []:
        path = f.get("path")
        if not isinstance(path, str):
            continue
        idx[path] = {
            h.get("id"): h.get("body_sha")
            for h in (f.get("hunks") or [])
            if isinstance(h.get("id"), str)
        }
    return idx


def stamp_body_sha(bundle_dir: Path | str, path: str | None, hunk_id: str | None) -> str | None:
    """The staleness witness core stamps onto every hunk-level ``add`` event
    (SCHEMA.md §4.2). Null for PR- and file-level refs."""
    if not path or not hunk_id:
        return None
    idx = skeleton_index(load_skeleton(bundle_dir))
    return idx.get(path, {}).get(hunk_id)


# --------------------------------------------------------------------------- #
# the note-anchor gate (write path) — SCHEMA.md §7.4 / DESIGN.md#conceded-weakness
# --------------------------------------------------------------------------- #


def validate_anchor(
    bundle_dir: Path | str, path: str | None, hunk_id: str | None = None
) -> str | None:
    """Resolve ``(path, hunk)`` against skeleton.json. Returns the error message, or
    None when the anchor is good. Called BEFORE the note is appended — the note
    endpoint is not a dumb byte-sink."""
    if path is None:
        if hunk_id:
            return (
                f"ERROR AD-201: '#{hunk_id}' is not a valid ref "
                f"(expected <pr>/<path>[#hN])"
            )
        return None  # a PR-level anchor is always valid for an existing bundle

    if not _PATH_RE.match(path):
        return (
            f"ERROR AD-101: path '{path}' cannot be anchored "
            f"(contains '#', '..' or a leading '/')"
        )

    try:
        skeleton = load_skeleton(bundle_dir)
    except (OSError, json.JSONDecodeError) as exc:
        return f"ERROR AD-103: skeleton.json is not readable: {exc}"

    pr_id = skeleton.get("pr_id") or Path(bundle_dir).name
    idx = skeleton_index(skeleton)

    if path not in idx:
        msg, _ = _no_such_file(pr_id, path, list(idx))
        return f"ERROR AD-301: {msg}"

    if hunk_id is None:
        return None

    ids = list(idx[path])
    if hunk_id not in ids:
        msg, _ = _no_such_hunk(hunk_id, path, ids)
        return f"ERROR AD-302: {msg}"
    return None


def validate_ref(bundle_dir: Path | str, ref: str) -> str | None:
    """`validate_anchor`, entered from a Ref string (what the serve shim POSTs)."""
    try:
        parsed = parse_ref(ref)
    except Exception:
        return f"ERROR AD-201: '{ref}' is not a valid ref (expected <pr>/<path>[#hN])"
    pr_id, path, hunk_id = _ref_parts(parsed)
    bundle_pr_id = Path(bundle_dir).name
    if pr_id != bundle_pr_id:
        return f"ERROR AD-340: ref '{ref}' belongs to another PR"
    return validate_anchor(bundle_dir, path, hunk_id)


# --------------------------------------------------------------------------- #
# the wire document -> storage document projection (`ad validate --from`)
# --------------------------------------------------------------------------- #

_ANNOTATION_ROOT_KEYS = ("summary", "shape", "flags", "files", "graph")
_ANNOTATION_FILE_KEYS = ("path", "summary", "hunks")


def _strip_doc_comments(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_doc_comments(v)
            for k, v in obj.items()
            if not (k.startswith("_") or k.startswith("$"))
        }
    if isinstance(obj, list):
        return [_strip_doc_comments(v) for v in obj]
    return obj


def coerce_view_pr_to_annotations(doc: dict, pr_id: str, skeleton_sha: str | None = None) -> dict:
    """Project a *wire* document (`{window, prs:[…]}`, the sample schema) onto the
    *storage* shape that annotations.json uses.

    SCHEMA.md §3.0: "Storage is normalized; the view is denormalized; the schema is
    the view." The wire doc legitimately carries the envelope facts core owns
    (`title`, `intent`, `stats`, `state`, `author`) and the layout core computes
    (`nx`/`ny`), so those are dropped rather than reported. What survives the
    projection is exactly what the AGENT authors — and hunk objects are carried
    **verbatim**, which is why a transcribed `body`/`header`/`o`/`n` still trips
    AD-312 (SCHEMA.md §7.6's receipt).
    """
    doc = _strip_doc_comments(doc)
    prs = doc.get("prs")
    if not isinstance(prs, list):
        raise ValueError("not a window document: 'prs' is missing")
    match = next((p for p in prs if isinstance(p, dict) and p.get("id") == pr_id), None)
    if match is None:
        match = next((p for p in prs if isinstance(p, dict)), None)
    if match is None:
        raise ValueError("window document carries no PR")

    out: dict[str, Any] = {
        "schema_version": 1,
        "pr_id": match.get("id", pr_id),
    }
    if skeleton_sha:
        out["skeleton_sha"] = skeleton_sha
    if "generated_at" in doc:
        out["generated_at"] = doc["generated_at"]

    for key in _ANNOTATION_ROOT_KEYS:
        if key in match:
            out[key] = match[key]

    if isinstance(out.get("files"), list):
        out["files"] = [
            {k: v for k, v in f.items() if k in _ANNOTATION_FILE_KEYS}
            if isinstance(f, dict)
            else f
            for f in out["files"]
        ]

    graph = out.get("graph")
    if isinstance(graph, dict) and isinstance(graph.get("nodes"), list):
        graph["nodes"] = [
            {k: v for k, v in n.items() if k not in ("nx", "ny")} if isinstance(n, dict) else n
            for n in graph["nodes"]
        ]
    return out


# --------------------------------------------------------------------------- #
# computed facts — never trusted from the agent
# --------------------------------------------------------------------------- #


def _computed_shape(bundle_dir: Path, skeleton: dict) -> tuple[dict | None, str]:
    """(shape, source). Prefers a fresh computation from pr.diff via diff.py; falls
    back to skeleton.json's `shape`, which core computed at ingest."""
    try:
        from annotated_diff import diff as diff_mod  # type: ignore

        text = (Path(bundle_dir) / "pr.diff").read_text(encoding="utf-8", errors="replace")
        files = diff_mod.parse_diff(text)
        shape = diff_mod.compute_shape(files)
        if isinstance(shape, dict) and all(k in shape for k in SHAPE_KEYS):
            return {k: int(shape[k]) for k in SHAPE_KEYS}, "pr.diff"
    except Exception:
        pass
    sk = skeleton.get("shape")
    if isinstance(sk, dict) and all(k in sk for k in SHAPE_KEYS):
        return {k: int(sk[k]) for k in SHAPE_KEYS}, "skeleton.json"
    return None, "unavailable"


def _skeleton_sha_from_diff(bundle_dir: Path) -> str | None:
    """SCHEMA.md §2.3 — recompute the identity digest from pr.diff (AD-104)."""
    try:
        from annotated_diff import diff as diff_mod  # type: ignore

        text = (Path(bundle_dir) / "pr.diff").read_text(encoding="utf-8", errors="replace")
        files = diff_mod.parse_diff(text)
        canon = json.dumps(
            [
                {
                    "path": f.path,
                    "hunks": [
                        {"id": h.id, "o": h.o, "n": h.n, "body_sha": h.body_sha}
                        for h in f.hunks
                    ],
                }
                for f in files
            ],
            sort_keys=True,
            separators=(",", ":"),
        )
        return "sha256:" + hashlib.sha256(canon.encode()).hexdigest()[:16]
    except Exception:
        return None


def _fmt_shape(shape: dict) -> str:
    return "{" + ",".join(f"{k}:{shape.get(k, 0)}" for k in SHAPE_KEYS) + "}"


def _short_sha(s: str) -> str:
    return s[len("sha256:") :] if isinstance(s, str) and s.startswith("sha256:") else str(s)


# --------------------------------------------------------------------------- #
# AD-203: the §3.3 JSON Schema, hand-rolled so the pointers and messages are ours
# --------------------------------------------------------------------------- #


def _prose(c: _Collector, ptr: str, value: Any, what: str = "string") -> None:
    if not isinstance(value, str):
        c.error("AD-203", f"annotations.json {ptr}: expected a {what}")
    elif not value:
        c.error("AD-203", f"annotations.json {ptr}: must not be empty")
    elif len(value) > _MAX_PROSE:
        c.error(
            "AD-203",
            f"annotations.json {ptr}: is {len(value)} characters (maximum {_MAX_PROSE})",
        )


def _check_document_schema(c: _Collector, doc: dict) -> None:
    """SCHEMA.md §3.3. More specific rules win: a forbidden diff field is AD-312,
    not 'additionalProperties'; a missing impact id is AD-321; nx/ny is AD-330; a
    re-authored fact is AD-310. Those are reported by their own rule and suppressed
    here, so a document trips each defect exactly once."""
    allowed_root = {
        "schema_version",
        "pr_id",
        "skeleton_sha",
        "generated_at",
        "generator",
        "summary",
        "shape",
        "flags",
        "files",
        "graph",
    }
    for key in doc:
        if key in allowed_root or key in FACT_FIELDS:  # FACT_FIELDS -> AD-310
            continue
        c.error("AD-203", f"annotations.json /{key}: unexpected property")

    for req in ("schema_version", "pr_id", "skeleton_sha", "summary", "files"):
        if req not in doc:
            c.error("AD-203", f"annotations.json /: required property '{req}' is missing")

    if "schema_version" in doc and doc["schema_version"] != 1:
        c.error("AD-203", "annotations.json /schema_version: must be 1")
    if "pr_id" in doc and not _PR_ID_RE.match(str(doc["pr_id"])):
        c.error(
            "AD-203",
            f"annotations.json /pr_id: '{doc['pr_id']}' does not match ^[a-z0-9][a-z0-9._-]*-[0-9]+$",
        )
    if "skeleton_sha" in doc and not _SHA_RE.match(str(doc["skeleton_sha"])):
        c.error(
            "AD-203",
            f"annotations.json /skeleton_sha: '{doc['skeleton_sha']}' does not match ^sha256:[0-9a-f]{{16}}$",
        )
    if "summary" in doc:
        _prose(c, "/summary", doc["summary"])

    shape = doc.get("shape")
    if shape is not None:
        if not isinstance(shape, dict):
            c.error("AD-203", "annotations.json /shape: expected an object")
        else:
            for k in SHAPE_KEYS:
                if k not in shape:
                    c.error("AD-203", f"annotations.json /shape: required property '{k}' is missing")
            for k, v in shape.items():
                if k not in SHAPE_KEYS:
                    c.error("AD-203", f"annotations.json /shape/{k}: unexpected property")
                elif not isinstance(v, int) or isinstance(v, bool) or not (0 <= v <= 100):
                    c.error("AD-203", f"annotations.json /shape/{k}: expected an integer 0..100")

    flags = doc.get("flags")
    if flags is not None:
        if not isinstance(flags, list):
            c.error("AD-203", "annotations.json /flags: expected an array")
        else:
            if len(flags) > 6:
                c.error("AD-203", f"annotations.json /flags: {len(flags)} items (maximum 6)")
            for i, fl in enumerate(flags):
                ptr = f"/flags/{i}"
                if not isinstance(fl, dict):
                    c.error("AD-203", f"annotations.json {ptr}: expected an object")
                    continue
                for k in fl:
                    if k not in ("kind", "label", "note"):
                        c.error("AD-203", f"annotations.json {ptr}/{k}: unexpected property")
                if fl.get("kind") not in FLAG_KINDS:
                    c.error(
                        "AD-203",
                        f"annotations.json {ptr}/kind: '{fl.get('kind')}' is not one of "
                        f"{', '.join(FLAG_KINDS)}",
                    )
                label = fl.get("label")
                if not isinstance(label, str) or not (1 <= len(label) <= 40):
                    c.error("AD-203", f"annotations.json {ptr}/label: expected a string of 1..40 characters")
                if "note" in fl:
                    _prose(c, f"{ptr}/note", fl["note"])

    files = doc.get("files")
    if files is not None:
        if not isinstance(files, list):
            c.error("AD-203", "annotations.json /files: expected an array")
        elif not files:
            c.error("AD-203", "annotations.json /files: expected at least one file")
        else:
            for i, f in enumerate(files):
                _check_file_schema(c, f, f"/files/{i}")

    graph = doc.get("graph")
    if graph is not None:
        _check_graph_schema(c, graph)


def _check_file_schema(c: _Collector, f: Any, ptr: str) -> None:
    if not isinstance(f, dict):
        c.error("AD-203", f"annotations.json {ptr}: expected an object")
        return
    for k in f:
        if k not in ("path", "summary", "hunks"):
            c.error("AD-203", f"annotations.json {ptr}/{k}: unexpected property")
    for req in ("path", "summary"):
        if req not in f:
            c.error("AD-203", f"annotations.json {ptr}: required property '{req}' is missing")
    path = f.get("path")
    if path is not None and (not isinstance(path, str) or not _PATH_RE.match(path)):
        c.error(
            "AD-203",
            f"annotations.json {ptr}/path: '{path}' is not a repo-relative POSIX path "
            f"(no leading '/', no '..' segment, no '#')",
        )
    if "summary" in f:
        _prose(c, f"{ptr}/summary", f["summary"])

    hunks = f.get("hunks")
    if hunks is None:
        return
    if not isinstance(hunks, list):
        c.error("AD-203", f"annotations.json {ptr}/hunks: expected an array")
        return
    for j, h in enumerate(hunks):
        hptr = f"{ptr}/hunks/{j}"
        if not isinstance(h, dict):
            c.error("AD-203", f"annotations.json {hptr}: expected an object")
            continue
        for k in h:
            if k in FORBIDDEN_DIFF_FIELDS:  # -> AD-312
                continue
            if k not in ("id", "note", "impacts"):
                c.error("AD-203", f"annotations.json {hptr}/{k}: unexpected property")
        for req in ("id", "note"):
            if req not in h:
                c.error("AD-203", f"annotations.json {hptr}: required property '{req}' is missing")
        hid = h.get("id")
        if hid is not None and not _HUNK_ID_RE.match(str(hid)):
            c.error("AD-203", f"annotations.json {hptr}/id: '{hid}' is not a hunk id (expected h1, h2, …)")
        if "note" in h:
            _prose(c, f"{hptr}/note", h["note"])

        impacts = h.get("impacts")
        if impacts is None:
            continue
        if not isinstance(impacts, list):
            c.error("AD-203", f"annotations.json {hptr}/impacts: expected an array")
            continue
        for k_, imp in enumerate(impacts):
            iptr = f"{hptr}/impacts/{k_}"
            if not isinstance(imp, dict):
                c.error("AD-203", f"annotations.json {iptr}: expected an object")
                continue
            for k in imp:
                if k not in ("id", "target", "note"):
                    c.error("AD-203", f"annotations.json {iptr}/{k}: unexpected property")
            for req in ("target", "note"):  # 'id' is AD-321's business
                if req not in imp:
                    c.error("AD-203", f"annotations.json {iptr}: required property '{req}' is missing")
            target = imp.get("target")
            if target is not None and (not isinstance(target, str) or not target):
                c.error("AD-203", f"annotations.json {iptr}/target: expected a non-empty string")
            if "note" in imp:
                _prose(c, f"{iptr}/note", imp["note"])


def _check_graph_schema(c: _Collector, graph: Any) -> None:
    if not isinstance(graph, dict):
        c.error("AD-203", "annotations.json /graph: expected an object")
        return
    for k in graph:
        if k not in ("nodes", "rels"):
            c.error("AD-203", f"annotations.json /graph/{k}: unexpected property")
    for req in ("nodes", "rels"):
        if req not in graph:
            c.error("AD-203", f"annotations.json /graph: required property '{req}' is missing")

    nodes = graph.get("nodes")
    if isinstance(nodes, list):
        for i, nd in enumerate(nodes):
            ptr = f"/graph/nodes/{i}"
            if not isinstance(nd, dict):
                c.error("AD-203", f"annotations.json {ptr}: expected an object")
                continue
            for k in nd:
                if k in ("nx", "ny"):  # -> AD-330
                    continue
                if k not in ("id", "label", "group", "path"):
                    c.error("AD-203", f"annotations.json {ptr}/{k}: unexpected property")
            for req in ("id", "label", "group"):
                if req not in nd:
                    c.error("AD-203", f"annotations.json {ptr}: required property '{req}' is missing")
            if nd.get("id") is not None and not _NODE_ID_RE.match(str(nd["id"])):
                c.error("AD-203", f"annotations.json {ptr}/id: '{nd['id']}' does not match ^[a-zA-Z0-9_-]+$")
            label = nd.get("label")
            if label is not None and (not isinstance(label, str) or not (1 <= len(label) <= 40)):
                c.error("AD-203", f"annotations.json {ptr}/label: expected a string of 1..40 characters")
            if nd.get("group") is not None and nd["group"] not in NODE_GROUPS:
                c.error(
                    "AD-203",
                    f"annotations.json {ptr}/group: '{nd['group']}' is not one of {', '.join(NODE_GROUPS)}",
                )
    elif nodes is not None:
        c.error("AD-203", "annotations.json /graph/nodes: expected an array")

    rels = graph.get("rels")
    if isinstance(rels, list):
        for i, rl in enumerate(rels):
            ptr = f"/graph/rels/{i}"
            if not isinstance(rl, dict):
                c.error("AD-203", f"annotations.json {ptr}: expected an object")
                continue
            for k in rl:
                if k not in ("from", "to", "label", "dashed"):
                    c.error("AD-203", f"annotations.json {ptr}/{k}: unexpected property")
            for req in ("from", "to", "label"):
                if req not in rl:
                    c.error("AD-203", f"annotations.json {ptr}: required property '{req}' is missing")
            if "dashed" in rl and not isinstance(rl["dashed"], bool):
                c.error("AD-203", f"annotations.json {ptr}/dashed: expected a boolean")
    elif rels is not None:
        c.error("AD-203", "annotations.json /graph/rels: expected an array")


# --------------------------------------------------------------------------- #
# AD-3xx: referential integrity — the foreign keys the filesystem does not enforce
# --------------------------------------------------------------------------- #


def _looks_like_path(target: str) -> bool:
    if " " in target or not target:
        return False
    return "/" in target or bool(re.match(r"^[\w.\-]+\.[A-Za-z0-9]+$", target))


def _check_annotations(
    c: _Collector,
    doc: dict,
    *,
    pr_id: str,
    skeleton: dict,
    idx: dict[str, dict[str, str | None]],
    computed_shape: dict | None,
    head_tree: set[str] | None,
    head_sha: str,
    counts: dict,
) -> None:
    # ---- AD-206 -----------------------------------------------------------
    declared = doc.get("pr_id")
    if isinstance(declared, str) and declared != pr_id:
        c.error(
            "AD-206",
            f"annotations.json declares pr_id '{declared}' but this bundle is '{pr_id}'",
        )

    # ---- AD-203 -----------------------------------------------------------
    _check_document_schema(c, doc)

    # ---- AD-310: facts are not re-authored --------------------------------
    for fieldname in FACT_FIELDS:
        if fieldname in doc:
            c.error(
                "AD-310",
                f"annotations.json must not carry '{fieldname}' — it is a fact, owned by skeleton.json",
            )

    # ---- AD-311: shape is COMPUTED ----------------------------------------
    authored = doc.get("shape")
    if isinstance(authored, dict) and computed_shape is not None:
        norm = {k: authored.get(k) for k in SHAPE_KEYS}
        if norm != computed_shape:
            c.error(
                "AD-311",
                f"shape disagrees with the computed value — authored {_fmt_shape(authored)}, "
                f"computed {_fmt_shape(computed_shape)}. shape is COMPUTED; remove it.",
            )

    # ---- AD-401: which ingest was the agent looking at? -------------------
    sk_sha = skeleton.get("skeleton_sha")
    doc_sha = doc.get("skeleton_sha")
    if isinstance(doc_sha, str) and isinstance(sk_sha, str) and doc_sha != sk_sha:
        c.warn(
            "AD-401",
            f"annotations were authored against skeleton sha256:{_short_sha(doc_sha)} "
            f"but the bundle is now sha256:{_short_sha(sk_sha)} — re-run 'ad annotate'",
        )

    # ---- files / hunks / impacts ------------------------------------------
    seen_paths: set[str] = set()
    impact_ids: dict[str, int] = {}

    files = doc.get("files")
    counts["annotated_files"] = 0
    counts["annotated_hunks"] = 0
    counts["impacts"] = 0
    counts["flags"] = len(doc.get("flags") or []) if isinstance(doc.get("flags"), list) else 0

    if not isinstance(files, list):
        return

    for f in files:
        if not isinstance(f, dict):
            continue
        path = f.get("path")
        if not isinstance(path, str):
            continue
        counts["annotated_files"] += 1

        # AD-303
        if path in seen_paths:
            c.error("AD-303", f"{path} is annotated twice", path=path)
        seen_paths.add(path)

        path_ok = bool(_PATH_RE.match(path))
        # AD-301 (a hostile path is AD-203's business; there is nothing to mean)
        if path_ok and path not in idx:
            msg, near = _no_such_file(pr_id, path, list(idx))
            c.error("AD-301", msg, path=path, did_you_mean=near)

        hunks = f.get("hunks")
        if not isinstance(hunks, list):
            continue
        seen_hunks: set[str] = set()
        for h in hunks:
            if not isinstance(h, dict):
                continue
            hid = h.get("id")
            counts["annotated_hunks"] += 1

            # AD-312 — checked even when the path is bogus: transcribing diff text
            # is a violation regardless of where it was transcribed to.
            for forbidden in FORBIDDEN_DIFF_FIELDS:
                if forbidden in h:
                    c.error(
                        "AD-312",
                        f"{path}#{hid} carries '{forbidden}' — diff text lives in pr.diff "
                        f"and must never be transcribed into annotations.json",
                        path=path,
                        hunk_id=hid if isinstance(hid, str) else None,
                    )

            if isinstance(hid, str):
                # AD-304
                if hid in seen_hunks:
                    c.error("AD-304", f"{path}#{hid} is annotated twice", path=path, hunk_id=hid)
                seen_hunks.add(hid)

                # AD-302 — only meaningful when the file itself resolves
                if path_ok and path in idx and hid not in idx[path]:
                    msg, near = _no_such_hunk(hid, path, list(idx[path]))
                    c.error("AD-302", msg, path=path, hunk_id=hid, did_you_mean=near)

            impacts = h.get("impacts")
            if not isinstance(impacts, list):
                continue
            for imp in impacts:
                if not isinstance(imp, dict):
                    continue
                counts["impacts"] += 1
                iid = imp.get("id")
                # AD-321
                if iid is None:
                    c.error("AD-321", "impact has no id — onShowImpact cannot disambiguate it",
                            path=path, hunk_id=hid if isinstance(hid, str) else None)
                elif not isinstance(iid, str) or not _IMPACT_ID_RE.match(iid):
                    c.error("AD-321", f"'{iid}' is not a valid impact id (expected i1, i2, …)",
                            path=path, hunk_id=hid if isinstance(hid, str) else None)
                else:
                    # AD-320
                    if iid in impact_ids:
                        c.error(
                            "AD-320",
                            f"impact id '{iid}' is used twice — onShowImpact cannot disambiguate it",
                            path=path,
                        )
                    else:
                        impact_ids[iid] = 1

                # AD-322 (WARN, and only when we have a head tree to check against)
                target = imp.get("target")
                if (
                    head_tree is not None
                    and isinstance(target, str)
                    and _looks_like_path(target)
                    and target not in head_tree
                ):
                    c.warn(
                        "AD-322",
                        f"impact target '{target}' is not a file in this repo at {head_sha[:7]}",
                        path=path,
                    )

    # ---- graph -------------------------------------------------------------
    graph = doc.get("graph")
    if not isinstance(graph, dict):
        return
    nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
    node_ids: set[str] = set()
    for nd in nodes:
        if not isinstance(nd, dict):
            continue
        nid = nd.get("id")
        if isinstance(nid, str):
            node_ids.add(nid)
        # AD-330
        if "nx" in nd or "ny" in nd:
            c.error(
                "AD-330",
                f"graph node '{nid}' carries layout coords — nx/ny are COMPUTED by core; "
                f"author 'group' instead",
            )
        # AD-331
        npath = nd.get("path")
        if isinstance(npath, str) and npath not in idx:
            c.error(
                "AD-331",
                f"graph node '{nid}' points at '{npath}', which this PR does not touch",
                path=npath,
            )
    rels = graph.get("rels") if isinstance(graph.get("rels"), list) else []
    for rl in rels:
        if not isinstance(rl, dict):
            continue
        src, dst = rl.get("from"), rl.get("to")
        for endpoint in (src, dst):
            if isinstance(endpoint, str) and endpoint not in node_ids:
                c.error("AD-332", f"rel '{src}' → '{dst}': no node with id '{endpoint}'")


# --------------------------------------------------------------------------- #
# notes.jsonl
# --------------------------------------------------------------------------- #


def _check_notes(
    c: _Collector,
    bundle_dir: Path,
    *,
    pr_id: str,
    idx: dict[str, dict[str, str | None]],
) -> int:
    events = notes_mod.read_events(bundle_dir)

    for ev in events:
        if ev.event is None:
            c.error(
                "AD-204",
                f"notes.jsonl line {ev.lineno} is not valid JSON — the log is append-only "
                f"and must never be rewritten",
                lineno=ev.lineno,
            )
            continue
        e = ev.event
        op = e.get("op")
        if op not in notes_mod.OPS:
            c.error(
                "AD-205",
                f"notes.jsonl line {ev.lineno}: unknown op '{op}' (expected add, delete or resolve)",
                lineno=ev.lineno,
            )
            continue

        if op == "resolve" and e.get("action") not in notes_mod.ACTIONS:
            c.error(
                "AD-504",
                f"notes.jsonl line {ev.lineno}: action '{e.get('action')}' is not one of "
                f"acted, dismissed",
                lineno=ev.lineno,
            )

        if op != "add":
            continue

        ref = e.get("ref")
        if not isinstance(ref, str):
            c.error(
                "AD-201",
                f"notes.jsonl line {ev.lineno}: '{ref}' is not a valid ref "
                f"(expected <pr>/<path>[#hN])",
                lineno=ev.lineno,
            )
            continue
        try:
            parsed = parse_ref(ref)
        except Exception:
            c.error(
                "AD-201",
                f"notes.jsonl line {ev.lineno}: '{ref}' is not a valid ref "
                f"(expected <pr>/<path>[#hN])",
                lineno=ev.lineno,
            )
            continue

        ref_pr, ref_path, ref_hunk = _ref_parts(parsed)
        if ref_pr != pr_id:
            c.error(
                "AD-340",
                f"notes.jsonl line {ev.lineno}: ref '{ref}' belongs to another PR",
                lineno=ev.lineno,
            )
            continue
        if ref_path is None:
            continue
        if ref_path not in idx:
            msg, near = _no_such_file(pr_id, ref_path, list(idx))
            c.error(
                "AD-341",
                f"notes.jsonl line {ev.lineno}: {msg}",
                lineno=ev.lineno,
                path=ref_path,
                did_you_mean=near,
            )
            continue
        if ref_hunk is not None and ref_hunk not in idx[ref_path]:
            # §7.3 (AD-342, ERROR) and §7.4 (AD-402, WARN) describe the same condition
            # — a note whose hunk is not in the skeleton — and disagree on severity.
            # `body_sha` tells them apart, which is what it is FOR (§4.2: "stamped by
            # core at append time … the staleness witness"):
            #   stamped  -> the anchor RESOLVED when the note was written, and the hunk
            #               has since drifted away.  That is real data about real code
            #               that really changed: AD-402, WARN, never a gate.
            #   unstamped-> core never resolved this anchor, so the write-path gate was
            #               bypassed: the note was hallucinated. AD-342, ERROR.
            if not e.get("body_sha"):
                msg, near = _no_such_hunk(ref_hunk, ref_path, list(idx[ref_path]))
                c.error(
                    "AD-342",
                    f"notes.jsonl line {ev.lineno}: {msg}",
                    lineno=ev.lineno,
                    path=ref_path,
                    hunk_id=ref_hunk,
                    did_you_mean=near,
                )

    # ---- fold-time integrity: AD-501 (gate) and AD-503 --------------------
    folded, diags = notes_mod.fold_events(events)
    for d in diags:
        if d.code == "AD-503":
            c.error(
                "AD-503",
                f"notes.jsonl line {d.lineno}: note id '{d.note_id}' was already created "
                f"on line {d.detail}",
                lineno=d.lineno,
            )
        elif d.code == "AD-502":
            # A dangling resolve/delete is an ERROR at the gate (AD-501). The fold
            # itself only WARNs (AD-502) and skips the line — that is the read path,
            # and it is `fold_with_diagnostics` that surfaces it there.
            op = "resolve"
            for ev in events:
                if ev.lineno == d.lineno and ev.event:
                    op = ev.event.get("op", "resolve")
            c.error(
                "AD-501",
                f"notes.jsonl line {d.lineno}: {op} targets unknown note '{d.note_id}'",
                lineno=d.lineno,
            )

    # ---- staleness: AD-402 / AD-403 (WARN — real data about code that changed) --
    stale = 0
    for note in folded:
        try:
            parsed = parse_ref(note.ref)
        except Exception:
            continue
        ref_pr, ref_path, ref_hunk = _ref_parts(parsed)
        if ref_pr != pr_id or ref_path is None or ref_hunk is None:
            continue
        hunks = idx.get(ref_path)
        if hunks is None:
            continue
        if not note.body_sha:
            # No witness => core never resolved this anchor => it is not STALE, it is
            # hallucinated, and AD-342 has already said so. Calling it stale as well
            # would double-report it and inflate the `N stale hunks` count that gates
            # `--for-agent` pre-joining.
            continue
        if ref_hunk not in hunks:
            c.warn(
                "AD-402",
                f"note {note.id} anchors to {ref_path}#{ref_hunk}, which no longer exists "
                f"(file now has {_hunk_range(list(hunks))}) — STALE",
                path=ref_path,
                hunk_id=ref_hunk,
            )
            stale += 1
        elif note.body_sha and hunks[ref_hunk] and note.body_sha != hunks[ref_hunk]:
            c.warn(
                "AD-403",
                f"note {note.id} anchors to {ref_path}#{ref_hunk}, whose content changed "
                f"since the note was written — STALE",
                path=ref_path,
                hunk_id=ref_hunk,
            )
            stale += 1
    return stale


# --------------------------------------------------------------------------- #
# the entry points
# --------------------------------------------------------------------------- #


def validate_detail(bundle_dir: Path | str, *, from_doc: Path | str | None = None) -> Report:
    """The full §7 scan. `from_doc` validates an out-of-tree document *as if* it
    were the bundle's annotations.json — this is `ad annotate apply --from` and
    `ad validate --from`, the all-or-nothing gate."""
    bundle_dir = Path(bundle_dir)
    c = _Collector()
    report = Report()
    pr_id = bundle_dir.name
    counts: dict = {"pr_id": pr_id}
    report.counts = counts

    if not bundle_dir.is_dir():
        c.error("AD-103", f"{bundle_dir} is not readable: no such bundle directory")
        report.findings = c.sorted()
        report.fatal = True
        return report

    # ---- AD-102 ------------------------------------------------------------
    for name in REQUIRED_FILES:
        if not (bundle_dir / name).exists():
            c.error("AD-102", f"bundle {pr_id} is missing {name}")

    # ---- AD-103 ------------------------------------------------------------
    def _load_json(name: str) -> dict | None:
        p = bundle_dir / name
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            reason = exc.msg if isinstance(exc, json.JSONDecodeError) else str(exc)
            c.error("AD-103", f"{name} is not readable: {reason}")
            return None

    bundle_json = _load_json("bundle.json")
    pr_json = _load_json("pr.json")
    skeleton = _load_json("skeleton.json")

    diff_text: str | None = None
    if (bundle_dir / "pr.diff").exists():
        try:
            diff_text = (bundle_dir / "pr.diff").read_text(encoding="utf-8")
        except OSError as exc:
            c.error("AD-103", f"pr.diff is not readable: {exc}")

    if skeleton is None:
        # Nothing downstream can be checked without the worksheet: this is the
        # "stopped the scan" class — cli exits 2.
        report.findings = c.sorted()
        report.fatal = True
        return report

    idx = skeleton_index(skeleton)
    counts["files"] = len(idx)
    counts["hunks"] = sum(len(h) for h in idx.values())
    head_sha = str(skeleton.get("head_sha") or (bundle_json or {}).get("head_sha") or "")

    # ---- AD-105 ------------------------------------------------------------
    if bundle_json is not None:
        declared = bundle_json.get("pr_id")
        if declared != pr_id:
            c.error(
                "AD-105",
                f"bundle.json declares pr_id '{declared}' but the directory is '{pr_id}'",
            )

    # ---- AD-106: intent is VERBATIM ---------------------------------------
    intent_p = bundle_dir / "intent.md"
    if pr_json is not None and intent_p.exists():
        try:
            intent = intent_p.read_text(encoding="utf-8")
        except OSError as exc:
            c.error("AD-103", f"intent.md is not readable: {exc}")
        else:
            body = pr_json.get("body")
            if isinstance(body, str) and intent.rstrip("\n") != body.rstrip("\n"):
                c.error(
                    "AD-106",
                    "intent.md does not match the PR body — intent is VERBATIM and must "
                    "never be summarized; run 'ad ingest --refresh'",
                )

    # ---- AD-101: every path in the diff is anchorable ----------------------
    for path in idx:
        if not _PATH_RE.match(path):
            c.error(
                "AD-101",
                f"path '{path}' cannot be anchored (contains '#', '..' or a leading '/')",
                path=path,
            )

    # ---- AD-104: is the worksheet current? ---------------------------------
    if diff_text is not None:
        recomputed = _skeleton_sha_from_diff(bundle_dir)
        if recomputed is not None and skeleton.get("skeleton_sha") != recomputed:
            c.error(
                "AD-104",
                "skeleton.json is stale — pr.diff changed since it was minted; "
                "run 'ad ingest --refresh'",
            )

    computed_shape, _shape_src = _computed_shape(bundle_dir, skeleton)

    head_tree: set[str] | None = None
    tree_p = bundle_dir / TREE_FILE
    if tree_p.exists():
        head_tree = {
            line.strip() for line in tree_p.read_text(encoding="utf-8").splitlines() if line.strip()
        }

    # ---- annotations -------------------------------------------------------
    doc: dict | None = None
    if from_doc is not None:
        p = Path(from_doc)
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            reason = exc.msg if isinstance(exc, json.JSONDecodeError) else str(exc)
            lineno = getattr(exc, "lineno", 1)
            c.error("AD-202", f"annotations.json is not valid JSON: {reason} (line {lineno})")
            raw = None
        if isinstance(raw, dict):
            if "prs" in raw:  # the wire shape (annotation-schema.sample.json)
                doc = coerce_view_pr_to_annotations(
                    raw, pr_id, skeleton_sha=skeleton.get("skeleton_sha")
                )
            else:
                doc = raw
        elif raw is not None:
            c.error("AD-202", "annotations.json is not valid JSON: top-level value is not an object (line 1)")
    else:
        p = bundle_dir / "annotations.json"
        if p.exists():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                c.error("AD-202", f"annotations.json is not valid JSON: {exc.msg} (line {exc.lineno})")
                raw = None
            except OSError as exc:
                c.error("AD-103", f"annotations.json is not readable: {exc}")
                raw = None
            if isinstance(raw, dict):
                doc = raw
            elif raw is not None:
                c.error(
                    "AD-202",
                    "annotations.json is not valid JSON: top-level value is not an object (line 1)",
                )

    if doc is not None:
        _check_annotations(
            c,
            doc,
            pr_id=pr_id,
            skeleton=skeleton,
            idx=idx,
            computed_shape=computed_shape,
            head_tree=head_tree,
            head_sha=head_sha,
            counts=counts,
        )

    # ---- notes -------------------------------------------------------------
    report.stale_hunks = _check_notes(c, bundle_dir, pr_id=pr_id, idx=idx)

    report.findings = c.sorted()
    return report


def validate(bundle_dir: Path | str, *, from_doc: Path | str | None = None) -> list[str]:
    """Every finding as a contract string, ERROR- and WARN-prefixed, sorted by code.

    `ad validate` exits 1 when any line starts with ``ERROR`` (`has_errors`), 2 when
    the scan could not run (`validate_detail(...).fatal`), 0 otherwise. Warnings
    alone never fail: a stale note is real data about real code that really changed.
    """
    return validate_detail(bundle_dir, from_doc=from_doc).messages()
