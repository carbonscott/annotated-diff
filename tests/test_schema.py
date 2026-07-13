"""`ad validate` — SCHEMA.md §7, rule by rule, error string by error string.

The centrepiece is `test_the_sample_data_receipt`: the design component's own mock
(`reference/annotation-schema.sample.json`) commits exactly the bug the filesystem
architecture is vulnerable to — it annotates two files PR #23 does not contain, gets
the shape backwards, transcribes diff text, and ships an impact with no id. An
architecture whose reference data carries the bug it concedes MUST catch it. This is
the receipt.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from annotated_diff import schema
from annotated_diff.schema import has_errors, validate, validate_anchor, validate_detail

try:
    from _bundle import (
        build_bundle,
        clean_annotations,
        skeleton_doc,
        write_annotations,
    )
except ImportError:  # tests/ has become a package
    from tests._bundle import (  # type: ignore
        build_bundle,
        clean_annotations,
        skeleton_doc,
        write_annotations,
    )

SAMPLE = Path(__file__).resolve().parents[1] / "reference" / "annotation-schema.sample.json"


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    return build_bundle(tmp_path)


def errors(msgs: list[str]) -> list[str]:
    return [m for m in msgs if m.startswith("ERROR")]


def warns(msgs: list[str]) -> list[str]:
    return [m for m in msgs if m.startswith("WARN")]


def codes(msgs: list[str]) -> list[str]:
    return [m.split(":", 1)[0].split(" ", 1)[1] for m in msgs]


# --------------------------------------------------------------------------- #
# ground truth
# --------------------------------------------------------------------------- #


def test_fixture_skeleton_sha_is_the_measured_one() -> None:
    """The fixture is SCHEMA.md §2.2 verbatim, and §2.3's canon over it still hashes
    to the measured `sha256:1e1f8b30026fa830`. If this fails, the fixture drifted from
    the ground truth and every other assertion in this file is worthless."""
    sk = skeleton_doc()
    canon = json.dumps(
        [
            {
                "path": f["path"],
                "hunks": [
                    {"id": h["id"], "o": h["o"], "n": h["n"], "body_sha": h["body_sha"]}
                    for h in f["hunks"]
                ],
            }
            for f in sk["files"]
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    assert "sha256:" + hashlib.sha256(canon.encode()).hexdigest()[:16] == "sha256:1e1f8b30026fa830"
    assert sk["skeleton_sha"] == "sha256:1e1f8b30026fa830"
    assert sum(len(f["hunks"]) for f in sk["files"]) == 9  # 9 hunks in 4 files
    assert sk["shape"] == {"src": 19, "tests": 81, "docs": 0, "bench": 0}


def test_a_clean_bundle_with_no_annotations_is_clean(bundle: Path) -> None:
    msgs = validate(bundle)
    assert msgs == [], msgs
    assert not has_errors(msgs)


def test_a_clean_annotated_bundle_is_clean(bundle: Path) -> None:
    write_annotations(bundle, clean_annotations())
    msgs = validate(bundle)
    assert msgs == [], msgs


# --------------------------------------------------------------------------- #
# THE RECEIPT — SCHEMA.md §7.6, run against the mock that ships with the project
# --------------------------------------------------------------------------- #


def test_the_sample_data_receipt(bundle: Path) -> None:
    """`ad validate psdata-23 --from reference/annotation-schema.sample.json`

    SCHEMA.md §7.6 promises 8 errors, exit 1: two hallucinated files (with a
    did-you-mean), an inverted shape, four transcribed diff fields, and an
    unidentifiable impact. Every string below is the contract, byte for byte."""
    msgs = validate(bundle, from_doc=SAMPLE)
    errs = errors(msgs)

    assert errs == [
        "ERROR AD-301: no such file in psdata-23 — did you mean src/psdata/index.py?",
        "ERROR AD-301: no such file in psdata-23 — did you mean src/psdata/index.py?",
        "ERROR AD-311: shape disagrees with the computed value — authored "
        "{src:78,tests:22,docs:0,bench:0}, computed {src:19,tests:81,docs:0,bench:0}. "
        "shape is COMPUTED; remove it.",
        "ERROR AD-312: src/psdata/reader.py#h1 carries 'body' — diff text lives in pr.diff "
        "and must never be transcribed into annotations.json",
        "ERROR AD-312: src/psdata/reader.py#h1 carries 'header' — diff text lives in pr.diff "
        "and must never be transcribed into annotations.json",
        "ERROR AD-312: src/psdata/reader.py#h1 carries 'o' — diff text lives in pr.diff "
        "and must never be transcribed into annotations.json",
        "ERROR AD-312: src/psdata/reader.py#h1 carries 'n' — diff text lives in pr.diff "
        "and must never be transcribed into annotations.json",
        "ERROR AD-321: impact has no id — onShowImpact cannot disambiguate it",
    ]
    assert len(errs) == 8
    assert has_errors(msgs)  # -> exit 1


def test_receipt_catches_the_hallucinated_files(bundle: Path) -> None:
    """`src/psdata/reader.py` and `src/psdata/const.py` — NEITHER exists in PR #23.
    This is the anchor that reaches disk, renders nowhere, and is findable by nothing."""
    report = validate_detail(bundle, from_doc=SAMPLE)
    found = {f.path: f.did_you_mean for f in report.findings if f.code == "AD-301"}
    assert found == {
        "src/psdata/reader.py": "src/psdata/index.py",
        "src/psdata/const.py": "src/psdata/index.py",
    }


def test_receipt_catches_the_inverted_shape(bundle: Path) -> None:
    """The sample claims src 78 / tests 22. PR #23 is tests 81 / src 19 — one test file
    alone is +349. `shape` is COMPUTED; an agent-supplied one that disagrees is a hard
    error, not a warning and not a silent overwrite."""
    (ad311,) = [f for f in validate_detail(bundle, from_doc=SAMPLE).findings if f.code == "AD-311"]
    assert "authored {src:78,tests:22,docs:0,bench:0}" in ad311.message
    assert "computed {src:19,tests:81,docs:0,bench:0}" in ad311.message
    assert ad311.level == "ERROR"


def test_receipt_catches_the_idless_impact(bundle: Path) -> None:
    """`onShowImpact` (PR-Review.dc.html:559) is a no-arg stub because there is no id
    to pass. The sample's impact has none."""
    ad321 = [f for f in validate_detail(bundle, from_doc=SAMPLE).findings if f.code == "AD-321"]
    assert len(ad321) == 1
    assert ad321[0].message.endswith("impact has no id — onShowImpact cannot disambiguate it")


def test_receipt_catches_the_transcribed_diff_text(bundle: Path) -> None:
    ad312 = [f for f in validate_detail(bundle, from_doc=SAMPLE).findings if f.code == "AD-312"]
    assert [f.message.split("carries '")[1].split("'")[0] for f in ad312] == ["body", "header", "o", "n"]


# --------------------------------------------------------------------------- #
# §7.3 referential integrity — the foreign keys the filesystem does not enforce
# --------------------------------------------------------------------------- #


def test_ad_302_no_such_hunk_with_did_you_mean(bundle: Path) -> None:
    doc = clean_annotations()
    doc["files"][1]["hunks"].append({"id": "h9", "note": "a hunk that does not exist"})
    write_annotations(bundle, doc)
    msgs = validate(bundle)
    assert (
        "ERROR AD-302: no such hunk h9 in src/psdata/index.py (has h1..h2) — did you mean h2?"
        in msgs
    )


def test_ad_303_and_ad_304_duplicates(bundle: Path) -> None:
    doc = clean_annotations()
    doc["files"].append({"path": "src/psdata/index.py", "summary": "again", "hunks": []})
    doc["files"][1]["hunks"].append({"id": "h2", "note": "again"})
    msgs = validate(bundle, from_doc=write_annotations(bundle, doc))
    assert "ERROR AD-303: src/psdata/index.py is annotated twice" in msgs
    assert "ERROR AD-304: src/psdata/index.py#h2 is annotated twice" in msgs


def test_ad_310_facts_are_not_re_authored(bundle: Path) -> None:
    doc = clean_annotations()
    doc["title"] = "fix(perf-01): ..."
    doc["stats"] = {"additions": 521, "deletions": 27, "files": 4}
    write_annotations(bundle, doc)
    msgs = validate(bundle)
    assert (
        "ERROR AD-310: annotations.json must not carry 'title' — it is a fact, owned by "
        "skeleton.json" in msgs
    )
    assert (
        "ERROR AD-310: annotations.json must not carry 'stats' — it is a fact, owned by "
        "skeleton.json" in msgs
    )


def test_ad_311_accepts_a_shape_that_agrees(bundle: Path) -> None:
    doc = clean_annotations()
    doc["shape"] = {"src": 19, "tests": 81, "docs": 0, "bench": 0}
    write_annotations(bundle, doc)
    assert "AD-311" not in codes(validate(bundle))


def test_ad_312_on_a_real_annotation(bundle: Path) -> None:
    doc = clean_annotations()
    doc["files"][1]["hunks"][1]["body"] = "     def read_events(...):\n-    out = []\n"
    write_annotations(bundle, doc)
    assert (
        "ERROR AD-312: src/psdata/index.py#h2 carries 'body' — diff text lives in pr.diff "
        "and must never be transcribed into annotations.json" in validate(bundle)
    )


def test_ad_320_duplicate_impact_id(bundle: Path) -> None:
    doc = clean_annotations()
    doc["files"][3]["hunks"][0]["impacts"] = [
        {"id": "i1", "target": "src/psdata/index.py", "note": "covers the new path"}
    ]
    write_annotations(bundle, doc)
    assert (
        "ERROR AD-320: impact id 'i1' is used twice — onShowImpact cannot disambiguate it"
        in validate(bundle)
    )


def test_ad_321_malformed_impact_id(bundle: Path) -> None:
    doc = clean_annotations()
    doc["files"][1]["hunks"][1]["impacts"][0]["id"] = "h3:0"  # the rejected format (§8.3)
    write_annotations(bundle, doc)
    assert "ERROR AD-321: 'h3:0' is not a valid impact id (expected i1, i2, …)" in validate(bundle)


def test_ad_322_impact_target_not_in_the_head_tree(bundle: Path) -> None:
    """AD-322 needs a head-tree listing, which a zero-network bundle only has if ingest
    froze one (`tree.txt`). With it, an off-tree target is a WARN — never a gate."""
    (bundle / schema.TREE_FILE).write_text(
        "run_tests.sh\nsrc/psdata/index.py\ntests/test_batch_us009.py\n", encoding="utf-8"
    )
    doc = clean_annotations()
    doc["files"][1]["hunks"][1]["impacts"][0]["target"] = "pscalib/loader.py"
    write_annotations(bundle, doc)
    msgs = validate(bundle)
    assert (
        "WARN AD-322: impact target 'pscalib/loader.py' is not a file in this repo at 7fa833c"
        in msgs
    )
    assert not has_errors(msgs)  # a warning never fails the build


def test_ad_322_is_skipped_without_a_tree_and_prose_targets_are_allowed(bundle: Path) -> None:
    doc = clean_annotations()
    doc["files"][1]["hunks"][1]["impacts"][0]["target"] = "PnccdCamera + 3 subclasses"
    write_annotations(bundle, doc)
    assert "AD-322" not in codes(validate(bundle))


def test_ad_330_graph_nodes_carry_no_layout_coords(bundle: Path) -> None:
    doc = clean_annotations()
    doc["graph"]["nodes"][0]["nx"] = 0.5
    doc["graph"]["nodes"][0]["ny"] = 0.46
    write_annotations(bundle, doc)
    assert (
        "ERROR AD-330: graph node 'index' carries layout coords — nx/ny are COMPUTED by "
        "core; author 'group' instead" in validate(bundle)
    )


def test_ad_331_graph_node_points_at_an_untouched_file(bundle: Path) -> None:
    doc = clean_annotations()
    doc["graph"]["nodes"][0]["path"] = "src/psdata/reader.py"
    write_annotations(bundle, doc)
    assert (
        "ERROR AD-331: graph node 'index' points at 'src/psdata/reader.py', which this PR "
        "does not touch" in validate(bundle)
    )


def test_ad_332_dangling_rel(bundle: Path) -> None:
    doc = clean_annotations()
    doc["graph"]["rels"].append({"from": "batch", "to": "ghost", "label": "imagines"})
    write_annotations(bundle, doc)
    assert "ERROR AD-332: rel 'batch' → 'ghost': no node with id 'ghost'" in validate(bundle)


# --------------------------------------------------------------------------- #
# §7.1 / §7.2 — bundle integrity and well-formedness
# --------------------------------------------------------------------------- #


def test_ad_102_missing_file(bundle: Path) -> None:
    (bundle / "intent.md").unlink()
    assert "ERROR AD-102: bundle psdata-23 is missing intent.md" in validate(bundle)


def test_ad_103_unreadable_skeleton_is_fatal(bundle: Path) -> None:
    (bundle / "skeleton.json").write_text("{not json", encoding="utf-8")
    report = validate_detail(bundle)
    assert report.fatal, "an unreadable worksheet stops the scan -> exit 2"
    assert any(m.startswith("ERROR AD-103: skeleton.json is not readable:") for m in report.messages())


def test_ad_105_pr_id_mismatch(bundle: Path) -> None:
    b = json.loads((bundle / "bundle.json").read_text())
    b["pr_id"] = "psdata-24"
    (bundle / "bundle.json").write_text(json.dumps(b), encoding="utf-8")
    assert (
        "ERROR AD-105: bundle.json declares pr_id 'psdata-24' but the directory is 'psdata-23'"
        in validate(bundle)
    )


def test_ad_106_intent_must_be_verbatim(bundle: Path) -> None:
    (bundle / "intent.md").write_text("A summary of the PR body.\n", encoding="utf-8")
    assert (
        "ERROR AD-106: intent.md does not match the PR body — intent is VERBATIM and must "
        "never be summarized; run 'ad ingest --refresh'" in validate(bundle)
    )


def test_ad_101_unanchorable_path_in_the_skeleton(tmp_path: Path) -> None:
    bundle = build_bundle(tmp_path)
    sk = json.loads((bundle / "skeleton.json").read_text())
    sk["files"][0]["path"] = "../../../etc/passwd"
    (bundle / "skeleton.json").write_text(json.dumps(sk), encoding="utf-8")
    assert (
        "ERROR AD-101: path '../../../etc/passwd' cannot be anchored (contains '#', '..' or "
        "a leading '/')" in validate(bundle)
    )


def test_ad_202_invalid_json(bundle: Path) -> None:
    (bundle / "annotations.json").write_text('{"summary": "x",,}', encoding="utf-8")
    msgs = validate(bundle)
    assert any(m.startswith("ERROR AD-202: annotations.json is not valid JSON:") for m in msgs)
    assert "(line 1)" in [m for m in msgs if m.startswith("ERROR AD-202")][0]


def test_ad_203_schema_violations(bundle: Path) -> None:
    doc = clean_annotations()
    doc["flags"][0]["kind"] = "spicy"
    doc["files"][0]["colour"] = "blue"
    del doc["skeleton_sha"]
    write_annotations(bundle, doc)
    msgs = codes(validate(bundle))
    assert msgs.count("AD-203") >= 3


def test_ad_206_pr_id_mismatch(bundle: Path) -> None:
    doc = clean_annotations()
    doc["pr_id"] = "psdata-24"
    write_annotations(bundle, doc)
    assert (
        "ERROR AD-206: annotations.json declares pr_id 'psdata-24' but this bundle is "
        "'psdata-23'" in validate(bundle)
    )


def test_path_traversal_and_hash_in_annotated_paths_are_rejected(bundle: Path) -> None:
    for hostile in ("../../etc/passwd", "/etc/passwd", "src/psdata/index.py#h2"):
        doc = clean_annotations()
        doc["files"][0]["path"] = hostile
        write_annotations(bundle, doc)
        msgs = validate(bundle)
        assert any(
            m.startswith("ERROR AD-203") and hostile in m and "repo-relative POSIX path" in m
            for m in msgs
        ), (hostile, msgs)


# --------------------------------------------------------------------------- #
# §7.4 — notes: anchors, the write-path gate, staleness
# --------------------------------------------------------------------------- #


def _write_notes(bundle: Path, *lines: str) -> None:
    (bundle / "notes.jsonl").write_text("".join(l + "\n" for l in lines), encoding="utf-8")


def _add(note_id: str, ref: str, body_sha: str | None = None, text: str = "q") -> str:
    return json.dumps(
        {
            "v": 1,
            "op": "add",
            "id": f"evt_{note_id}",
            "ts": "2026-07-12T09:20:11Z",
            "actor": "reviewer",
            "note_id": note_id,
            "ref": ref,
            "body_sha": body_sha,
            "text": text,
        }
    )


def test_ad_204_and_ad_205_bad_lines(bundle: Path) -> None:
    _write_notes(
        bundle,
        _add("n-000001", "psdata-23/src/psdata/index.py#h2"),
        "{not json",
        json.dumps({"v": 1, "op": "amend", "id": "e", "ts": "t", "actor": "agent", "note_id": "n-000001"}),
    )
    msgs = validate(bundle)
    assert (
        "ERROR AD-204: notes.jsonl line 2 is not valid JSON — the log is append-only and "
        "must never be rewritten" in msgs
    )
    assert (
        "ERROR AD-205: notes.jsonl line 3: unknown op 'amend' (expected add, delete or resolve)"
        in msgs
    )


def test_ad_340_341_342_note_anchors(bundle: Path) -> None:
    _write_notes(
        bundle,
        _add("n-000001", "pscalib-7/src/pscalib/loader.py#h1"),
        _add("n-000002", "psdata-23/src/psdata/reader.py"),
        _add("n-000003", "psdata-23/src/psdata/index.py#h9"),
    )
    msgs = validate(bundle)
    assert (
        "ERROR AD-340: notes.jsonl line 1: ref 'pscalib-7/src/pscalib/loader.py#h1' belongs "
        "to another PR" in msgs
    )
    assert (
        "ERROR AD-341: notes.jsonl line 2: no such file in psdata-23 — did you mean "
        "src/psdata/index.py?" in msgs
    )
    assert (
        "ERROR AD-342: notes.jsonl line 3: no such hunk h9 in src/psdata/index.py (has "
        "h1..h2) — did you mean h2?" in msgs
    )


def test_ad_401_annotations_written_against_another_ingest(bundle: Path) -> None:
    doc = clean_annotations()
    doc["skeleton_sha"] = "sha256:0000000000000000"
    write_annotations(bundle, doc)
    msgs = validate(bundle)
    assert (
        "WARN AD-401: annotations were authored against skeleton sha256:0000000000000000 but "
        "the bundle is now sha256:1e1f8b30026fa830 — re-run 'ad annotate'" in msgs
    )


def test_ad_402_and_ad_403_staleness_are_warnings_not_errors(bundle: Path) -> None:
    """A force-push that renumbers h2 -> h3 silently re-anchors a positional note to
    DIFFERENT code. The body_sha comparison is the only thing that catches it. And a
    stale note is real data about real code that really changed: it is surfaced, never
    deleted, never silently re-anchored, and it never blocks a build."""
    _write_notes(
        bundle,
        # h2 exists, but its content changed since the note was written
        _add("n-000001", "psdata-23/src/psdata/index.py#h2", body_sha="sha256:deadbeefdeadbeef"),
        # h3 no longer exists at all
        _add("n-000002", "psdata-23/src/psdata/index.py#h3", body_sha="sha256:deadbeefdeadbeef"),
        # and one that is fresh
        _add("n-000003", "psdata-23/src/psdata/index.py#h1", body_sha="sha256:45bff103b8e0c8a4"),
    )
    report = validate_detail(bundle)
    msgs = report.messages()
    assert (
        "WARN AD-403: note n-000001 anchors to src/psdata/index.py#h2, whose content changed "
        "since the note was written — STALE" in msgs
    )
    assert (
        "WARN AD-402: note n-000002 anchors to src/psdata/index.py#h3, which no longer exists "
        "(file now has h1..h2) — STALE" in msgs
    )
    assert report.stale_hunks == 2
    assert not has_errors(msgs), "staleness must never fail the build"
    assert "2 stale hunks" in report.summary_line()


def test_body_sha_is_what_separates_a_stale_note_from_a_hallucinated_one(bundle: Path) -> None:
    """§7.3 (AD-342, ERROR) and §7.4 (AD-402, WARN) describe the SAME condition — a note
    whose hunk is not in the skeleton — and disagree on severity. `body_sha` tells them
    apart, which is what it is for:

      stamped   -> core resolved this anchor when the note was written; the hunk drifted
                   away afterwards. Real data about real code that changed: WARN.
      unstamped -> core never resolved it, so the write-path gate was bypassed and the
                   anchor is hallucinated: ERROR.
    """
    _write_notes(
        bundle,
        _add("n-drifted", "psdata-23/src/psdata/index.py#h3", body_sha="sha256:45bff103b8e0c8a4"),
        _add("n-hallucinated", "psdata-23/src/psdata/index.py#h3", body_sha=None),
    )
    report = validate_detail(bundle)
    assert [f.code for f in report.findings if f.code.startswith("AD-4")] == ["AD-402"]
    assert [f.code for f in report.findings if f.code == "AD-342"] == ["AD-342"]
    (ad342,) = [f for f in report.findings if f.code == "AD-342"]
    assert ad342.lineno == 2 and ad342.did_you_mean == "h2"
    assert report.stale_hunks == 1


def test_ad_501_dangling_resolve_is_a_gate_error(bundle: Path) -> None:
    _write_notes(
        bundle,
        json.dumps(
            {
                "v": 1,
                "op": "resolve",
                "id": "e1",
                "ts": "t",
                "actor": "agent",
                "note_id": "n-ghost",
                "action": "acted",
                "text": "done",
            }
        ),
    )
    assert (
        "ERROR AD-501: notes.jsonl line 1: resolve targets unknown note 'n-ghost'"
        in validate(bundle)
    )


def test_ad_503_duplicate_note_id(bundle: Path) -> None:
    _write_notes(
        bundle,
        _add("n-7f3a91", "psdata-23/src/psdata/index.py#h2"),
        _add("n-7f3a91", "psdata-23/src/psdata/index.py#h1"),
    )
    assert (
        "ERROR AD-503: notes.jsonl line 2: note id 'n-7f3a91' was already created on line 1"
        in validate(bundle)
    )


def test_ad_504_bad_action(bundle: Path) -> None:
    _write_notes(
        bundle,
        _add("n-000001", "psdata-23"),
        json.dumps(
            {
                "v": 1,
                "op": "resolve",
                "id": "e1",
                "ts": "t",
                "actor": "agent",
                "note_id": "n-000001",
                "action": "answered",
                "text": "?",
            }
        ),
    )
    assert (
        "ERROR AD-504: notes.jsonl line 2: action 'answered' is not one of acted, dismissed"
        in validate(bundle)
    )


# --------------------------------------------------------------------------- #
# the write-path gate: validate_anchor — the note endpoint is NOT a byte-sink
# --------------------------------------------------------------------------- #


def test_validate_anchor_accepts_the_real_anchors(bundle: Path) -> None:
    assert validate_anchor(bundle, None) is None  # PR-level
    assert validate_anchor(bundle, "src/psdata/index.py") is None  # file-level
    assert validate_anchor(bundle, "src/psdata/index.py", "h2") is None  # hunk-level
    assert validate_anchor(bundle, "tests/test_batch_us009.py", "h5") is None


def test_validate_anchor_rejects_a_hallucinated_hunk_with_a_did_you_mean(bundle: Path) -> None:
    """DESIGN.md#conceded-weakness: 'the note endpoint is not a dumb byte-sink. It
    resolves (pr, path, hunk) before appending, and rejects with a did-you-mean.'"""
    assert validate_anchor(bundle, "src/psdata/index.py", "h9") == (
        "ERROR AD-302: no such hunk h9 in src/psdata/index.py (has h1..h2) — did you mean h2?"
    )


def test_validate_anchor_rejects_a_hallucinated_file_with_a_did_you_mean(bundle: Path) -> None:
    assert validate_anchor(bundle, "src/psdata/reader.py") == (
        "ERROR AD-301: no such file in psdata-23 — did you mean src/psdata/index.py?"
    )


def test_validate_anchor_rejects_path_traversal(bundle: Path) -> None:
    for hostile in ("../../../etc/passwd", "/etc/passwd", "a/../../b", "src/x#h1"):
        msg = validate_anchor(bundle, hostile)
        assert msg is not None and msg.startswith("ERROR AD-101"), hostile


def test_validate_ref_rejects_another_prs_ref_and_a_malformed_one(bundle: Path) -> None:
    assert schema.validate_ref(bundle, "psdata-23/src/psdata/index.py#h2") is None
    assert schema.validate_ref(bundle, "pscalib-7/src/x.py") == (
        "ERROR AD-340: ref 'pscalib-7/src/x.py' belongs to another PR"
    )
    assert schema.validate_ref(bundle, "not a ref").startswith("ERROR AD-201")


def test_stamp_body_sha_is_the_staleness_witness(bundle: Path) -> None:
    """The human never types this: core copies it off the skeleton at append time."""
    assert schema.stamp_body_sha(bundle, "src/psdata/index.py", "h2") == "sha256:ade8e6b6f28dfc47"
    assert schema.stamp_body_sha(bundle, "tests/test_perf01_coalesced_reads.py", "h1") == (
        "sha256:75bcbfc6f804dcf2"
    )
    assert schema.stamp_body_sha(bundle, "src/psdata/index.py", None) is None  # file-level
    assert schema.stamp_body_sha(bundle, None, None) is None  # PR-level


# --------------------------------------------------------------------------- #
# cross-module contracts (these modules are owned by other builders)
# --------------------------------------------------------------------------- #


def test_the_ref_parser_lives_in_ids_py_when_ids_py_exists() -> None:
    """schema.py must never grow a second Ref parser. The fallback in schema.py is a
    stopgap for build order only; the moment ids.py lands, it is what runs."""
    try:
        from annotated_diff import ids
    except ImportError:
        pytest.skip("ids.py not built yet — schema.py is using its §5.3 fallback")
    assert schema.parse_ref("psdata-23/src/psdata/index.py#h2") == ids.parse_ref(
        "psdata-23/src/psdata/index.py#h2"
    )
    assert schema.HAVE_IDS


def test_computed_shape_comes_from_the_real_diff(bundle: Path) -> None:
    """`shape` is computed from pr.diff, never trusted from the agent (§2.4)."""
    try:
        from annotated_diff import diff as diff_mod  # noqa: F401
    except ImportError:
        pytest.skip("diff.py not built yet — schema.py falls back to skeleton.json's shape")
    shape, source = schema._computed_shape(bundle, skeleton_doc())
    assert source == "pr.diff", "the computed shape must come from the diff, not the worksheet"
    assert shape == {"src": 19, "tests": 81, "docs": 0, "bench": 0}


def test_the_skeleton_minted_from_pr_diff_reproduces_the_measured_sha(bundle: Path) -> None:
    """Cross-module receipt: diff.py, parsing the real 627-line pr.diff, reproduces the
    identity digest SCHEMA.md measured — so all 9 body_shas match, and AD-104 does not
    fire on a bundle that is actually current."""
    try:
        from annotated_diff import diff as diff_mod  # noqa: F401
    except ImportError:
        pytest.skip("diff.py not built yet")
    assert schema._skeleton_sha_from_diff(bundle) == "sha256:1e1f8b30026fa830"
    assert "AD-104" not in codes(validate(bundle))


def test_ad_104_detects_a_skeleton_that_no_longer_matches_pr_diff(bundle: Path) -> None:
    """A force-push lands new bytes in pr.diff; the worksheet the agent is holding is
    now describing a diff that no longer exists."""
    try:
        from annotated_diff import diff as diff_mod  # noqa: F401
    except ImportError:
        pytest.skip("diff.py not built yet — AD-104 cannot recompute the skeleton")
    text = (bundle / "pr.diff").read_text(encoding="utf-8")
    cut = text.rindex("diff --git")  # drop the last file: the PR was force-pushed
    (bundle / "pr.diff").write_text(text[:cut], encoding="utf-8")
    assert (
        "ERROR AD-104: skeleton.json is stale — pr.diff changed since it was minted; run "
        "'ad ingest --refresh'" in validate(bundle)
    )
