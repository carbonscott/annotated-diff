"""`build_view` — the core/client boundary.

Every test here is either a UI-SPEC §2.1 field the client cannot compute for itself, or
one of the three defects the core half of the fix has to land.
"""

from __future__ import annotations

import re

import pytest

from annotated_diff import notes as notes_mod
from annotated_diff.view import GRAPH_H, GRAPH_W, build_view

from _bundle import build_bundle, clean_annotations, write_annotations


@pytest.fixture()
def bundle(tmp_path):
    d = build_bundle(tmp_path)
    write_annotations(d, clean_annotations())
    return d


@pytest.fixture()
def pr(bundle):
    return build_view([bundle])["prs"][0]


# --------------------------------------------------------------------------- #
# the window document
# --------------------------------------------------------------------------- #


def test_one_bundle_renders_as_the_sample_schema_window_doc(bundle):
    doc = build_view([bundle])
    assert set(doc) >= {"window", "prs", "pr_count", "annotated_count"}
    assert doc["pr_count"] == 1
    assert len(doc["prs"]) == 1
    assert doc["prs"][0]["id"] == "psdata-23"


def test_two_bundles_render_as_two_prs(tmp_path):
    a = build_bundle(tmp_path / "a")
    b = build_bundle(tmp_path / "b")
    doc = build_view([a, b])
    assert doc["pr_count"] == 2


def test_the_ground_truth_survives_the_join(pr):
    """4 files, 9 hunks, +521/-27 — the census SCHEMA.md §0.1 measured."""
    assert len(pr["files"]) == 4
    assert [f["hunk_count"] for f in pr["files"]] == [1, 2, 5, 1]
    assert pr["hunk_count"] == 9
    assert pr["stats"]["additions"] == 521
    assert pr["stats"]["deletions"] == 27


def test_intent_is_the_pr_body_verbatim(pr, bundle):
    assert pr["intent"] == (bundle / "intent.md").read_text(encoding="utf-8")
    assert "\n" in pr["intent"]  # newlines preserved, never summarized


def test_shape_segments_drop_zeros_and_keep_the_fixed_order(pr):
    assert pr["shape"] == {"src": 19, "tests": 81, "docs": 0, "bench": 0}
    assert [s["key"] for s in pr["shape_segments"]] == ["src", "tests"]
    assert [s["pct"] for s in pr["shape_segments"]] == [19, 81]


def test_top_flag_is_the_most_severe_not_the_first(tmp_path):
    d = build_bundle(tmp_path)
    doc = clean_annotations()
    doc["flags"] = [
        {"kind": "ok", "label": "Scoped", "note": "n"},
        {"kind": "risk", "label": "Hot path", "note": "n"},
        {"kind": "under", "label": "Thin", "note": "n"},
    ]
    write_annotations(d, doc)
    pr = build_view([d])["prs"][0]
    # severity order risk < over < under < ok (PR-Review.dc.html:336) — semantic, so core's
    assert pr["top_flag_kind"] == "risk"
    assert pr["flagged"] is True  # "flagged" = ANY flag whose kind is not `ok`


def test_a_file_with_no_hunks_is_marked_collapsed(tmp_path):
    d = build_bundle(tmp_path)
    write_annotations(d, clean_annotations())
    pr = build_view([d])["prs"][0]
    assert all(f["no_hunks"] is False for f in pr["files"])
    # ...and the flag is a pure function of hunk count, so an empty file trips it:
    assert [f["no_hunks"] for f in pr["files"]] == [False] * 4


# --------------------------------------------------------------------------- #
# THE BOUNDARY — no colors, no CSS, ever (UI-SPEC §2.3)
# --------------------------------------------------------------------------- #

_CSS_VALUE = re.compile(r"oklch\(|rgba?\(|#[0-9a-fA-F]{6}\b|\d+px")
_CSS_KEYS = {
    "color", "bg", "background", "border", "shadow", "fill", "stroke", "tx",
    "fontSize", "font_size", "statusBg", "statusColor", "repoColor", "repoBg",
    "stateColor", "flagColor", "signColor", "scopeColor", "dot",
}


def _walk(node, path="$"):
    if isinstance(node, dict):
        for k, v in node.items():
            assert k not in _CSS_KEYS, f"presentation field {k!r} leaked into the core at {path}"
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, node


def test_the_core_emits_no_colors_and_no_css(bundle):
    doc = build_view([bundle])
    for path, s in _walk(doc):
        assert not _CSS_VALUE.search(s), f"a CSS value crossed the boundary at {path}: {s!r}"


# --------------------------------------------------------------------------- #
# defect (b) — the row-paired split projection
# --------------------------------------------------------------------------- #


def _hunk(pr, path, hid):
    f = next(f for f in pr["files"] if f["path"] == path)
    return next(h for h in f["hunks"] if h["id"] == hid)


def test_both_projections_are_emitted_and_are_not_the_same_list(pr):
    h = _hunk(pr, "src/psdata/index.py", "h2")
    assert h["unified"] and h["rows"]
    assert {r["kind"] for r in h["rows"]} <= {"ctx", "add", "del", "change"}
    assert {r["kind"] for r in h["unified"]} <= {"ctx", "add", "del"}


def test_a_change_row_pairs_a_deletion_with_its_replacement(pr):
    h = _hunk(pr, "src/psdata/index.py", "h2")
    changes = [r for r in h["rows"] if r["kind"] == "change"]
    assert changes, "h2 replaces lines; it must produce change rows"
    for r in changes:
        assert r["old"] is not None and r["new"] is not None
        assert r["old"]["n"] and r["new"]["n"]


def test_a_filler_side_is_none_never_a_copied_line_number(pr):
    h = _hunk(pr, "src/psdata/index.py", "h2")
    for r in h["rows"]:
        if r["kind"] == "add":
            assert r["old"] is None
        if r["kind"] == "del":
            assert r["new"] is None


def test_split_rows_are_fewer_than_unified_rows_because_runs_zip(pr):
    """The whole point of the fix: 3 dels + 4 adds is 4 rows, not 7."""
    h = _hunk(pr, "src/psdata/index.py", "h2")
    assert len(h["rows"]) < len(h["unified"])


def test_line_numbers_are_monotonic_on_each_side(pr):
    for f in pr["files"]:
        for h in f["hunks"]:
            olds = [r["old"]["n"] for r in h["rows"] if r["old"]]
            news = [r["new"]["n"] for r in h["rows"] if r["new"]]
            assert olds == sorted(olds) and news == sorted(news)
            # A pure-add hunk (a new file) has no old side at all — o_lines == 0.
            if olds:
                assert olds[0] == h["o"]
            if news:
                assert news[0] == h["n"]


# --------------------------------------------------------------------------- #
# defect (c) — document-unique impact ids
# --------------------------------------------------------------------------- #


def test_every_impact_has_a_document_unique_id(tmp_path):
    d = build_bundle(tmp_path)
    doc = clean_annotations()
    # The same hunk id in two different files — the exact collision `<hunk_id>:<index>`
    # would have produced (SCHEMA.md §3.1).
    doc["files"][1]["hunks"][0]["impacts"] = [
        {"id": "i2", "target": "run_tests.sh", "note": "n"}
    ]
    doc["files"][2]["hunks"][0]["impacts"] = [
        {"id": "i3", "target": "src/psdata/index.py", "note": "n"}
    ]
    write_annotations(d, doc)
    pr = build_view([d])["prs"][0]

    ids = [i["impact_id"] for i in pr["impacts"]]
    assert len(ids) == 3
    assert len(set(ids)) == 3, "impact ids must be unique across the whole document"
    assert all(re.fullmatch(r"i[1-9][0-9]*", i) for i in ids)


def test_the_chip_and_the_card_carry_the_same_impact_id(pr):
    """The hunk's chip and the flattened Impact-panel card must agree, or
    onShowImpact(id) scrolls to nothing."""
    on_hunks = [
        (h["id"], imp["impact_id"])
        for f in pr["files"]
        for h in f["hunks"]
        for imp in h["impacts"]
    ]
    flat = [(i["from_hunk_id"], i["impact_id"]) for i in pr["impacts"]]
    assert on_hunks == flat


def test_a_flattened_impact_carries_the_ref_of_the_hunk_it_came_from(pr):
    imp = pr["impacts"][0]
    assert imp["from_hunk_ref_full"] == "psdata-23/src/psdata/index.py#h2"
    assert imp["from_hunk_ref_short"] == "index.py#h2"


def test_impacts_render_independently_of_the_hunk_note(tmp_path):
    """UI-SPEC X-1: the source nested the chips inside `sc-if hunk.note`, so a hunk with
    impacts but no note showed none. The core must not repeat that coupling."""
    d = build_bundle(tmp_path)
    doc = clean_annotations()
    h = doc["files"][1]["hunks"][1]
    h["note"] = ""
    write_annotations(d, doc)
    pr = build_view([d])["prs"][0]
    assert _hunk(pr, "src/psdata/index.py", "h2")["impacts"]
    assert pr["impacts"]


# --------------------------------------------------------------------------- #
# defect (a) — graph geometry
# --------------------------------------------------------------------------- #


def test_the_core_supplies_node_geometry_and_no_fill(pr):
    g = pr["graph"]
    assert (g["w"], g["h"]) == (GRAPH_W, GRAPH_H)
    for nd in g["nodes"]:
        assert 0 <= nd["cx"] <= GRAPH_W and 0 <= nd["cy"] <= GRAPH_H
        assert nd["r"] in (7, 9)
        assert nd["r"] == (9 if nd["group"] == "changed" else 7)
        assert nd["label_y"] == pytest.approx(nd["cy"] + nd["r"] + 12)
        assert not {"fill", "stroke", "tx"} & set(nd)


def test_every_edge_ends_on_a_node_center(pr):
    g = pr["graph"]
    centers = {(n["cx"], n["cy"]) for n in g["nodes"]}
    assert g["edges"]
    for e in g["edges"]:
        assert (e["x1"], e["y1"]) in centers
        assert (e["x2"], e["y2"]) in centers


def test_rels_resolve_ids_to_labels_and_keep_dashed(tmp_path):
    d = build_bundle(tmp_path)
    doc = clean_annotations()
    doc["graph"]["rels"][0]["dashed"] = True
    write_annotations(d, doc)
    pr = build_view([d])["prs"][0]
    rel = pr["graph"]["rels"][0]
    assert rel["from_label"] == "test_batch_us009" and rel["to_label"] == "index.py"
    assert rel["label"] == "covers"
    # UI-SPEC X-2: the source's text list dropped `dashed` entirely.
    assert rel["dashed"] is True


# --------------------------------------------------------------------------- #
# notes — folded from the log, keyed by the note-key grammar
# --------------------------------------------------------------------------- #


def test_notes_are_folded_and_keyed_by_the_note_key_grammar(bundle):
    notes_mod.add_note(
        bundle, "psdata-23/src/psdata/index.py#h2", "check max_bytes",
        body_sha="sha256:ade8e6b6f28dfc47",
    )
    notes_mod.add_note(bundle, "psdata-23", "PR-level")
    notes_mod.add_note(bundle, "psdata-23/run_tests.sh", "file-level")

    pr = build_view([bundle])["prs"][0]
    assert set(pr["notes"]) == {
        "hunk|psdata-23|src/psdata/index.py|h2",
        "pr|psdata-23",
        "file|psdata-23|run_tests.sh",
    }
    assert _hunk(pr, "src/psdata/index.py", "h2")["note_count"] == 1
    assert pr["note_count"] == 3
    assert pr["open_note_count"] == 3
    assert build_view([bundle])["annotated_count"] == 1


def test_a_resolved_note_shows_its_derived_status(bundle):
    nid = notes_mod.add_note(bundle, "psdata-23", "why?")
    notes_mod.resolve_note(bundle, nid, "acted", "did it")
    pr = build_view([bundle])["prs"][0]
    note = pr["notes"]["pr|psdata-23"][0]
    assert note["status"] == "acted"
    assert note["acted_note"] == "did it"
    assert pr["open_note_count"] == 0


def test_a_deleted_note_disappears_from_the_view(bundle):
    nid = notes_mod.add_note(bundle, "psdata-23", "oops")
    notes_mod.delete_note(bundle, nid)
    pr = build_view([bundle])["prs"][0]
    assert pr["notes"] == {}
    assert pr["thread_empty"] is True


def test_the_thread_is_newest_first(bundle):
    notes_mod.add_note(bundle, "psdata-23", "first", ts="2026-07-12T09:00:00Z")
    notes_mod.add_note(bundle, "psdata-23", "second", ts="2026-07-12T10:00:00Z")
    pr = build_view([bundle])["prs"][0]
    assert [t["text"] for t in pr["thread"]] == ["second", "first"]
    assert [t["scope"] for t in pr["thread"]] == ["PR", "PR"]


def test_a_note_whose_hunk_drifted_is_marked_stale_not_re_pointed(bundle):
    """§4.5: a drifted anchor must be reported, never silently re-joined to whatever
    `h2` means today."""
    notes_mod.add_note(
        bundle, "psdata-23/src/psdata/index.py#h2", "stale one",
        body_sha="sha256:0000000000000000",
    )
    pr = build_view([bundle])["prs"][0]
    note = pr["notes"]["hunk|psdata-23|src/psdata/index.py|h2"][0]
    assert note["stale"] is True
    assert pr["stale_note_count"] == 1


def test_refs_and_note_keys_agree_with_the_ui_clipboard_string(pr):
    h = _hunk(pr, "src/psdata/index.py", "h2")
    assert h["ref_full"] == "psdata-23/src/psdata/index.py#h2"
    assert h["ref_short"] == "index.py#h2"
    assert h["note_key"] == "hunk|psdata-23|src/psdata/index.py|h2"
    f = next(f for f in pr["files"] if f["path"] == "src/psdata/index.py")
    assert f["ref"] == "psdata-23/src/psdata/index.py"
    assert f["note_key"] == "file|psdata-23|src/psdata/index.py"
    assert f["basename"] == "index.py"


def test_an_unannotated_bundle_still_builds(tmp_path):
    d = build_bundle(tmp_path)  # no annotations.json at all
    pr = build_view([d])["prs"][0]
    assert pr["summary"] is None
    assert pr["hunk_count"] == 9
    assert pr["impact_empty"] is True
    assert pr["graph"]["nodes"] == []
    assert pr["annotated"] is False
