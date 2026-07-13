"""``build_view(bundle_dirs) -> dict`` — THE core/client boundary.

This is the join SCHEMA.md §3.0 describes: skeleton.json (facts) + annotations.json
(judgments) + pr.diff (text) + notes.jsonl (folded events) -> the sample-schema window
document ``{window, prs:[...]}``, denormalized, with every SEMANTIC field UI-SPEC §2.1
enumerates already computed.

Three defects are fixed here, on the core side:

* **(a) the dead graph** — the core emits node/edge GEOMETRY (``cx``/``cy``/``r``,
  ``x1..y2``, ``w``/``h``). The agent authors *structure* (``group``, ``rels``); layout is
  core's (SCHEMA.md §3.2: an agent-supplied ``nx``/``ny`` is AD-330). The client draws SVG.
* **(b) the unaligned split view** — ``hunk.rows[]`` is the ROW-PAIRED projection from
  ``align.split_rows``; ``hunk.unified[]`` is the independent unified projection. The
  client pairs nothing.
* **(c) the identity-less impact** — every impact carries a DOCUMENT-UNIQUE ``impact_id``
  (``i1..iN``), on both ``hunk.impacts[]`` and the flattened ``impacts[]``, so
  ``onShowImpact(id)`` can finally take an argument.

**NO COLORS.** UI-SPEC §2.3 is the rule: the core emits kinds, numbers, ids, refs, text,
counts and geometry; the client emits color, size and spacing. If a field would be a CSS
value, it does not belong here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import notes as notes_mod
from .align import split_rows, unified_rows
from .diff import FileDiff, Hunk, parse_diff
from .ids import format_note_key, format_ref, parse_ref

__all__ = [
    "build_view",
    "build_pr_view",
    "GRAPH_W",
    "GRAPH_H",
    "R_CHANGED",
    "R_OTHER",
    "LABEL_DY",
    "SHAPE_KEYS",
    "FLAG_SEVERITY",
]

# UI-SPEC §1 "Graph palettes" (L491, L497, L499): the canvas and the radii are GEOMETRY,
# which the core owns; the fills that sit next to them in the source are colors and stay
# in the client.
GRAPH_W = 288
GRAPH_H = 214
R_CHANGED = 9
R_OTHER = 7
LABEL_DY = 12  # label baseline is cy + r + 12

SHAPE_KEYS = ("src", "tests", "docs", "bench")

# topFlag ordering (PR-Review.dc.html:336) — semantic, so it lives in the core.
FLAG_SEVERITY = {"risk": 0, "over": 1, "under": 2, "ok": 3}

# Deterministic layout bands: the group decides the axis, the members share it.
# `changed` sits in the middle, its dependents to the right, its dependencies to the
# left, tests below, docs above. No layout engine, no force simulation (UI-SPEC §3.1).
_BANDS: dict[str, tuple[str, float]] = {
    "changed": ("col", 0.50),
    "downstream": ("col", 0.86),
    "uses": ("col", 0.14),
    "tests": ("row", 0.86),
    "docs": ("row", 0.14),
}
_SPREAD_LO, _SPREAD_HI = 0.20, 0.80


# --------------------------------------------------------------------------- #
# loading
# --------------------------------------------------------------------------- #


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_annotations(bundle_dir: Path) -> dict:
    p = bundle_dir / "annotations.json"
    if not p.exists():
        return {}
    try:
        doc = _read_json(p)
    except json.JSONDecodeError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _load_intent(bundle_dir: Path) -> str:
    p = bundle_dir / "intent.md"
    if not p.exists():
        return ""
    # VERBATIM — the tool never summarizes the PR body (SCHEMA.md §2.1, UI-SPEC R8).
    return p.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# small semantic derivations (percentages, ordering, counts — never colors)
# --------------------------------------------------------------------------- #


def _shape_segments(shape: dict) -> list[dict]:
    """``[{key, pct}]`` — zeros dropped, order fixed src,tests,docs,bench (L339-341).

    The client maps ``key`` to a swatch color; the core never names one.
    """
    out = []
    for k in SHAPE_KEYS:
        pct = shape.get(k) or 0
        if pct:
            out.append({"key": k, "pct": int(pct), "title": f"{k} {int(pct)}%"})
    return out


def _top_flag_kind(flags: list[dict]) -> str | None:
    if not flags:
        return None
    kinds = [f.get("kind", "ok") for f in flags]
    return min(kinds, key=lambda k: FLAG_SEVERITY.get(k, FLAG_SEVERITY["ok"]))


def _layout(nodes: list[dict]) -> list[dict]:
    """nx/ny -> cx/cy. Fix (a): the core does the geometry, the client draws it."""
    by_group: dict[str, list[dict]] = {}
    for nd in nodes:
        by_group.setdefault(nd.get("group") or "uses", []).append(nd)

    placed: list[dict] = []
    for group, members in by_group.items():
        axis, fixed = _BANDS.get(group, _BANDS["uses"])
        k = len(members)
        for i, nd in enumerate(members):
            # Evenly spaced along the band; a lone node sits at its center.
            t = 0.5 if k == 1 else _SPREAD_LO + (_SPREAD_HI - _SPREAD_LO) * i / (k - 1)
            nx, ny = (fixed, t) if axis == "col" else (t, fixed)
            r = R_CHANGED if group == "changed" else R_OTHER
            cx = round(nx * GRAPH_W, 2)
            cy = round(ny * GRAPH_H, 2)
            placed.append(
                {
                    "id": nd.get("id"),
                    "label": nd.get("label") or nd.get("id"),
                    "group": group,
                    "path": nd.get("path"),
                    "nx": round(nx, 4),
                    "ny": round(ny, 4),
                    "cx": cx,
                    "cy": cy,
                    "r": r,
                    "label_y": round(cy + r + LABEL_DY, 2),
                }
            )

    # Emit in the author's order, not the grouping order.
    index = {n["id"]: n for n in placed}
    return [index[nd["id"]] for nd in nodes if nd.get("id") in index]


def _graph(graph: dict) -> dict:
    nodes_in = [n for n in (graph.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    nodes = _layout(nodes_in)
    by_id = {n["id"]: n for n in nodes}

    edges: list[dict] = []
    rels: list[dict] = []
    for rel in graph.get("rels") or []:
        if not isinstance(rel, dict):
            continue
        a, b = by_id.get(rel.get("from")), by_id.get(rel.get("to"))
        if not a or not b:
            continue  # a rel to an unknown node is AD-33x's problem, not the view's
        dashed = bool(rel.get("dashed"))
        label = rel.get("label") or ""
        edges.append(
            {
                "from": a["id"],
                "to": b["id"],
                "x1": a["cx"],
                "y1": a["cy"],
                "x2": b["cx"],
                "y2": b["cy"],
                "dashed": dashed,
                "label": label,
            }
        )
        # The textual list (L505) — ids resolved to labels. `dashed` is carried here too,
        # which the source dropped (UI-SPEC X-2).
        rels.append(
            {
                "from": a["id"],
                "to": b["id"],
                "from_label": a["label"],
                "to_label": b["label"],
                "label": label,
                "dashed": dashed,
            }
        )

    return {"w": GRAPH_W, "h": GRAPH_H, "nodes": nodes, "edges": edges, "rels": rels}


# --------------------------------------------------------------------------- #
# notes
# --------------------------------------------------------------------------- #


def _fold_notes(bundle_dir: Path, pr_id: str, sha_by_anchor: dict[str, dict[str, str | None]]):
    """Fold notes.jsonl into ``{note_key: [note...]}`` plus the newest-first thread.

    Never reads the log by hand: a concurrent reader can see the final record
    half-materialized while the serve shim appends (SCHEMA.md §4.1) — ``notes.read_events``
    is the only thing that knows to drop an append in flight.
    """
    by_key: dict[str, list[dict]] = {}
    thread: list[dict] = []

    for seq, note in enumerate(notes_mod.fold(bundle_dir)):
        try:
            ref = parse_ref(note.ref)
        except Exception:
            continue  # AD-201 is `ad validate`'s to report; the view does not crash on it
        if ref.pr_id != pr_id:
            continue

        key = format_note_key(ref.pr_id, ref.path, ref.hunk_id)
        current = sha_by_anchor.get(ref.path or "", {}).get(ref.hunk_id or "")
        stale = bool(note.body_sha and current and note.body_sha != current)

        item = {
            "id": note.id,
            "note_key": key,
            "ref": note.ref,
            "scope": ref.level.upper(),  # PR | FILE | HUNK
            "text": note.text,
            "author": note.author,
            "ts": note.created_at,
            "created_at": note.created_at,
            "status": note.status,
            "acted_at": note.acted_at,
            "acted_note": note.acted_note,
            "body_sha": note.body_sha,
            "stale": stale,
        }
        bucket = by_key.setdefault(key, [])
        item = dict(item, index=len(bucket))
        bucket.append(item)

        target = (
            f"{ref.repo}#{ref.number}"
            if ref.level == "pr"
            else ref.path.rsplit("/", 1)[-1]
            if ref.level == "file"
            else ref.hunk_id
        )
        thread.append(dict(item, target=target, seq=seq))

    # Newest first (L517). `ts` may be skewed or tied, so the log's line order breaks the
    # tie — never the reverse: line order is the only ordering the log guarantees (§4.3).
    thread.sort(key=lambda t: (t["ts"], t["seq"]), reverse=True)
    for t in thread:
        t.pop("seq", None)
    return by_key, thread


# --------------------------------------------------------------------------- #
# the per-PR view
# --------------------------------------------------------------------------- #


def _hunk_view(
    pr_id: str,
    path: str,
    basename: str,
    hunk: Hunk,
    ann: dict,
    skel_sha: str | None,
    impact_ids: list[str],
    notes_by_key: dict[str, list[dict]],
) -> dict:
    ref_full = format_ref(pr_id, path, hunk.id)
    ref_short = f"{basename}#{hunk.id}"
    note_key = format_note_key(pr_id, path, hunk.id)
    hunk_notes = notes_by_key.get(note_key, [])

    impacts = []
    for imp, iid in zip(ann.get("impacts") or [], impact_ids):
        impacts.append(
            {
                "impact_id": iid,
                "target": imp.get("target"),
                "note": imp.get("note"),
            }
        )

    return {
        "id": hunk.id,
        "header": hunk.header,  # the @@ line VERBATIM — display only, never hashed
        "o": hunk.o,
        "n": hunk.n,
        "old_start": hunk.o,
        "new_start": hunk.n,
        "o_lines": hunk.o_lines,
        "n_lines": hunk.n_lines,
        "additions": hunk.additions,
        "deletions": hunk.deletions,
        "note": ann.get("note"),
        "impacts": impacts,
        "ref": ref_full,
        "ref_full": ref_full,
        "ref_short": ref_short,
        "note_key": note_key,
        "notes": hunk_notes,
        "note_count": len(hunk_notes),
        # BOTH projections, computed independently. Never rebuild one from the other:
        # flattening the split rows interleaves a change block into a diff that never
        # existed (tests/test_align.py).
        "unified": unified_rows(hunk),
        "rows": split_rows(hunk),  # UI-SPEC §2.1 name — the row-paired split projection
        "body_sha": hunk.body_sha,
        # The witness, not a color: the skeleton was minted against a different diff.
        "stale": bool(skel_sha and skel_sha != hunk.body_sha),
    }


def build_pr_view(bundle_dir: Path | str) -> dict:
    """One bundle -> one ``prs[]`` entry."""
    bundle_dir = Path(bundle_dir)
    skeleton = _read_json(bundle_dir / "skeleton.json")
    bundle = _read_json(bundle_dir / "bundle.json") if (bundle_dir / "bundle.json").exists() else {}
    annotations = _load_annotations(bundle_dir)
    diff_text = (bundle_dir / "pr.diff").read_text(encoding="utf-8")

    pr_id = skeleton["pr_id"]
    files: list[FileDiff] = parse_diff(diff_text)
    by_path: dict[str, FileDiff] = {f.path: f for f in files}

    # skeleton hunk identities, for the staleness comparison against pr.diff
    skel_sha: dict[str, dict[str, str | None]] = {
        f.get("path"): {h.get("id"): h.get("body_sha") for h in (f.get("hunks") or [])}
        for f in (skeleton.get("files") or [])
    }

    notes_by_key, thread = _fold_notes(bundle_dir, pr_id, skel_sha)

    ann_files = {
        f.get("path"): f
        for f in (annotations.get("files") or [])
        if isinstance(f, dict) and isinstance(f.get("path"), str)
    }

    # Fix (c): impact ids are minted in DOCUMENT order and are unique across the whole
    # document. `<hunk_id>:<index>` was rejected — hunk ids are only unique per file, so
    # index.py#h3:0 and test_batch_us009.py#h3:0 collide on exactly the identifier
    # onShowImpact must disambiguate (SCHEMA.md §3.1).
    taken: set[str] = set()
    counter = 0

    def _mint() -> str:
        nonlocal counter
        while True:
            counter += 1
            iid = f"i{counter}"
            if iid not in taken:
                taken.add(iid)
                return iid

    files_out: list[dict] = []
    flat_impacts: list[dict] = []

    for sf in skeleton.get("files") or []:
        path = sf["path"]
        basename = path.rsplit("/", 1)[-1]
        fd = by_path.get(path)
        af = ann_files.get(path, {})
        ann_hunks = {
            h.get("id"): h
            for h in (af.get("hunks") or [])
            if isinstance(h, dict) and isinstance(h.get("id"), str)
        }

        file_note_key = format_note_key(pr_id, path)
        file_notes = notes_by_key.get(file_note_key, [])

        hunks_out: list[dict] = []
        for h in (fd.hunks if fd else []):
            hann = ann_hunks.get(h.id, {})
            ids = []
            for imp in hann.get("impacts") or []:
                authored = imp.get("id") if isinstance(imp, dict) else None
                if isinstance(authored, str) and authored and authored not in taken:
                    taken.add(authored)
                    ids.append(authored)
                else:
                    ids.append(_mint())
            hv = _hunk_view(
                pr_id,
                path,
                basename,
                h,
                hann,
                skel_sha.get(path, {}).get(h.id),
                ids,
                notes_by_key,
            )
            hunks_out.append(hv)
            for imp in hv["impacts"]:
                flat_impacts.append(
                    {
                        **imp,
                        "pr_id": pr_id,
                        "from_path": path,
                        "from_hunk_id": h.id,
                        "from_hunk_ref_full": hv["ref_full"],
                        "from_hunk_ref_short": hv["ref_short"],
                    }
                )

        files_out.append(
            {
                "path": path,
                "basename": basename,
                "old_path": sf.get("old_path"),
                "status": sf.get("status"),
                "additions": sf.get("additions", 0),
                "deletions": sf.get("deletions", 0),
                "summary": af.get("summary"),
                "ref": format_ref(pr_id, path),
                "note_key": file_note_key,
                "notes": file_notes,
                "note_count": len(file_notes),
                "hunks": hunks_out,
                "hunk_count": len(hunks_out),
                # Files with no hunks render as "diff collapsed" (schema:61, UI-SPEC R17).
                "no_hunks": not hunks_out,
            }
        )

    flags = [
        {"kind": f.get("kind", "ok"), "label": f.get("label"), "note": f.get("note")}
        for f in (annotations.get("flags") or [])
        if isinstance(f, dict)
    ]
    top = _top_flag_kind(flags)
    shape = skeleton.get("shape") or {}
    stats = skeleton.get("stats") or {}
    graph = _graph(annotations.get("graph") or {})

    pr_note_key = format_note_key(pr_id)
    all_notes = [n for bucket in notes_by_key.values() for n in bucket]

    return {
        "id": pr_id,
        "repo": skeleton.get("repo"),
        "number": skeleton.get("number"),
        "slug": bundle.get("slug"),
        "title": skeleton.get("title"),
        "author": skeleton.get("author"),
        "state": skeleton.get("state"),
        "url": bundle.get("url"),
        "summary": annotations.get("summary"),
        "intent": _load_intent(bundle_dir),  # PR body VERBATIM, newlines preserved
        "stats": {
            "additions": stats.get("additions", 0),
            "deletions": stats.get("deletions", 0),
            "files": stats.get("files", len(files_out)),
        },
        "shape": {k: int(shape.get(k) or 0) for k in SHAPE_KEYS},
        "shape_segments": _shape_segments(shape),
        "flags": flags,
        "has_flag": bool(flags),
        "top_flag_kind": top,
        "top_flag": next((f for f in flags if f.get("kind") == top), None),
        # "flagged" means ANY flag whose kind is not `ok` (L433) — a semantic predicate.
        "flagged": any(f.get("kind") != "ok" for f in flags),
        "files": files_out,
        "hunk_count": sum(f["hunk_count"] for f in files_out),
        "impacts": flat_impacts,  # flattened file -> hunk -> impact (L467-470)
        "impact_empty": not flat_impacts,
        "graph": graph,
        "note_key": pr_note_key,
        "notes": notes_by_key,
        "pr_notes": notes_by_key.get(pr_note_key, []),
        "thread": thread,
        "thread_empty": not thread,
        "note_count": len(all_notes),
        # UI-SPEC §2.1's name for the same count (pr.commentCount / tab.notesBadge input).
        "note_count_for_pr": len(all_notes),
        "open_note_count": sum(1 for n in all_notes if n["status"] == "open"),
        "stale_note_count": sum(1 for n in all_notes if n["stale"]),
        "skeleton_sha": skeleton.get("skeleton_sha"),
        "annotated": bool(annotations),
    }


def _window(bundles: list[dict]) -> str:
    days = sorted(
        (b["ingested_at"][:10] for b in bundles if isinstance(b.get("ingested_at"), str))
    )
    if not days:
        return "window · unscoped"
    return f"window · {days[0]} → {days[-1]}"


def build_view(bundle_dirs: list[Path | str]) -> dict:
    """The whole core/client boundary. One bundle renders as ``prs:[one]``.

    Emits the sample-schema window document plus every semantic field UI-SPEC §2.1 lists.
    Colors, sizes and label strings are the client's (§2.3) and are not here.
    """
    dirs = [Path(d) for d in bundle_dirs]
    prs = [build_pr_view(d) for d in dirs]
    receipts = []
    for d in dirs:
        p = d / "bundle.json"
        if p.exists():
            try:
                receipts.append(_read_json(p))
            except json.JSONDecodeError:
                pass

    return {
        "schema_version": 1,
        "window": _window(receipts),
        "generated_at": notes_mod.utc_now(),
        "pr_count": len(prs),
        "annotated_count": sum(1 for p in prs if p["note_count"]),
        "prs": prs,
    }
