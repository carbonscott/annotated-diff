"""Ingestion tests.

Offline by construction. `gh` is replaced on PATH by a fake that replays payloads RECORDED
FROM THE REAL `gh` (`tests/fixtures/psdata-23.pr-view.json`, `psdata-23.gh.diff`), so the
real subprocess path — argv construction, byte handling, exit codes — is exercised while
the suite makes zero network calls. Ingest touches the network; the test suite does not,
and neither does the running app.

The centerpiece is `test_gh_and_portfolio_skeletons_differ_only_in_headers`: the same core,
fed the same PR from the two adapters, must mint the same worksheet. It does, to the byte,
except for 5 `@@` labels — which is the measurement that justifies `body_sha` excluding the
header (SCHEMA.md §6.2).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip(
    "annotated_diff.diff",
    reason="ingest depends on diff.py (another builder owns it); a second diff parser "
    "would be a design violation, so we skip rather than duplicate one",
)

from annotated_diff.ingest import (  # noqa: E402
    BundleExistsError,
    INGEST_FILES,
    OPTIONAL_INGEST_FILES,
    IngestError,
    PRMeta,
    make_pr_id,
    mint_skeleton,
    slugify,
)
from annotated_diff.ingest import gh as gh_mod  # noqa: E402
from annotated_diff.ingest import portfolio as portfolio_mod  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
GH_DIFF = FIXTURES / "psdata-23.gh.diff"
PR_VIEW = FIXTURES / "psdata-23.pr-view.json"

#: The READ-ONLY portfolio. Read from; NEVER written to.
PORTFOLIO_PR = Path(
    "/home/exedev/projects/min-lcls2/pr-review-2026-07-12/psdata/"
    "PR-23-fix-perf-01-actually-coalesce-the"
)

BASE_SHA = "e6372b1e58eaf852d804498dbfdfbd4bd6ce4ec4"
HEAD_SHA = "7fa833c5b646c7cc961c8202d28a30671e5bee1e"
MERGE_COMMIT = "310d6861579ee9b144393469b82f8350a78ce1d2"
GH_VERSION = "gh version 2.63.2 (2024-11-20)"

#: `tree.txt` — the head-tree blob paths AD-322 checks an impact target against.
HEAD_TREE = [
    "run_tests.sh",
    "src/psdata/index.py",
    "src/psdata/stream.py",
    "tests/test_batch_us009.py",
    "tests/test_perf01_coalesced_reads.py",
]

#: SCHEMA.md §0.1 — the real hunk census, measured from the real diff.
CENSUS = [
    ("run_tests.sh", "modified", 1, 0, 1),
    ("src/psdata/index.py", "modified", 101, 5, 2),
    ("tests/test_batch_us009.py", "modified", 70, 22, 5),
    ("tests/test_perf01_coalesced_reads.py", "added", 349, 0, 1),
]

#: SCHEMA.md §6.2 — all 9 body_sha values, identical across BOTH ingest sources.
BODY_SHAS = [
    "sha256:960f8ab70c70b705",
    "sha256:45bff103b8e0c8a4",
    "sha256:ade8e6b6f28dfc47",
    "sha256:7c23a7619960297c",
    "sha256:72789d186561c416",
    "sha256:be642df01425367b",
    "sha256:415ba6d50bb6eb33",
    "sha256:d148cc7ccbb133e8",
    "sha256:75bcbfc6f804dcf2",
]

#: SCHEMA.md §2.3 — the measured identity digest of PR #23.
SKELETON_SHA = "sha256:1e1f8b30026fa830"

#: SCHEMA.md §6.2 — the 5 refs whose @@ label differs between the two renderers.
HEADER_DIVERGENCE = {
    "psdata-23/src/psdata/index.py#h1",
    "psdata-23/src/psdata/index.py#h2",
    "psdata-23/tests/test_batch_us009.py#h1",
    "psdata-23/tests/test_batch_us009.py#h4",
    "psdata-23/tests/test_batch_us009.py#h5",
}


# --------------------------------------------------------------------------- #
# a fake `gh` on PATH — replays recorded payloads, records the argv it was given
# --------------------------------------------------------------------------- #

_FAKE_GH = '''#!{python}
import json, pathlib, sys

LOG  = pathlib.Path({log!r})
DIFF = pathlib.Path({diff!r})
VIEW = pathlib.Path({view!r})

argv = sys.argv[1:]
with LOG.open("a") as fh:
    fh.write(json.dumps(argv) + "\\n")

out = sys.stdout.buffer
if argv[:1] == ["--version"]:
    out.write({ghver!r}.encode() + b"\\n")
elif argv[:2] == ["pr", "view"]:
    out.write(VIEW.read_bytes())
elif argv[:2] == ["pr", "diff"]:
    out.write(DIFF.read_bytes())
elif argv[:1] == ["api"] and "/git/trees/" in argv[1]:
    for line in {tree!r}:
        out.write(line.encode() + b"\\n")
elif argv[:1] == ["api"]:
    out.write({base!r}.encode() + b"\\n")
else:
    sys.stderr.write("fake gh: unsupported command %r\\n" % (argv,))
    sys.exit(2)
'''


@pytest.fixture()
def fake_gh(tmp_path, monkeypatch):
    """Put a fake `gh` first on PATH. Returns the argv log path."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "gh-argv.log"
    script = bindir / "gh"
    script.write_text(
        _FAKE_GH.format(
            python=sys.executable,
            log=str(log),
            diff=str(GH_DIFF),
            view=str(PR_VIEW),
            ghver=GH_VERSION,
            base=BASE_SHA,
            tree=HEAD_TREE,
        )
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    return log


def _gh_calls(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(ln) for ln in log.read_text().splitlines() if ln.strip()]


@pytest.fixture()
def gh_bundle(tmp_path, fake_gh) -> Path:
    # Its own out_dir: both adapters mint `psdata-23`, and write_bundle refuses to land two
    # bundles on the same directory without --refresh (which is the point of that guard).
    return gh_mod.ingest("carbonscott/psdata", 23, tmp_path / "from-gh")


needs_portfolio = pytest.mark.skipif(
    not PORTFOLIO_PR.is_dir(), reason="the pr-review portfolio is not present on this box"
)


@pytest.fixture()
def portfolio_bundle(tmp_path) -> Path:
    return portfolio_mod.ingest(PORTFOLIO_PR, tmp_path / "from-portfolio")


def _skeleton(bundle: Path) -> dict:
    return json.loads((bundle / "skeleton.json").read_text())


def _hunks(sk: dict) -> list[dict]:
    return [h for f in sk["files"] for h in f["hunks"]]


# --------------------------------------------------------------------------- #
# gh.py — the authoritative adapter
# --------------------------------------------------------------------------- #


def test_gh_ingest_freezes_the_five_files(gh_bundle):
    assert gh_bundle.name == "psdata-23"  # the bundle id IS the directory name (§1)
    for name in INGEST_FILES:
        assert (gh_bundle / name).is_file(), f"ingest did not write {name}"


def test_gh_ingest_writes_the_head_tree(gh_bundle):
    """tree.txt is what AD-322 checks an `impact.target` against.

    Without it the check has nothing to compare to and is skipped — so an agent naming
    `src/psdata/reader.py` (the very file the sample data hallucinates) would draw no
    warning at all. The bundle is zero-network at read time, so the tree has to be frozen
    at ingest or it does not exist.
    """
    tree = (gh_bundle / "tree.txt").read_text().splitlines()
    assert tree == HEAD_TREE
    assert "src/psdata/stream.py" in tree  # a real file the PR does NOT touch
    assert "src/psdata/reader.py" not in tree  # the sample's hallucination


def test_gh_ingest_shells_out_only_to_gh(gh_bundle, fake_gh):
    """No HTTP library, no clone, no git. Four `gh` subprocesses, all build-time."""
    calls = _gh_calls(fake_gh)
    kinds = [c[:2] for c in calls]
    assert ["pr", "view"] in kinds
    assert ["pr", "diff"] in kinds
    # `gh pr view --json` has no baseRefOid; base.sha only exists in the REST payload.
    assert any(c[:1] == ["api"] for c in calls)

    view = next(c for c in calls if c[:2] == ["pr", "view"])
    assert view[2] == "23"
    assert view[view.index("--repo") + 1] == "carbonscott/psdata"
    assert "body" in view[view.index("--json") + 1].split(",")


def test_gh_pr_diff_is_frozen_byte_exact(gh_bundle):
    """pr.diff is the evidence every other file is derived from. Not one byte of it moves."""
    assert (gh_bundle / "pr.diff").read_bytes() == GH_DIFF.read_bytes()


def test_gh_pr_json_is_the_payload_verbatim(gh_bundle):
    assert (gh_bundle / "pr.json").read_bytes() == PR_VIEW.read_bytes()


def test_intent_is_the_pr_body_verbatim(gh_bundle):
    """AD-106: intent.md must be byte-equal to pr.json.body. Never summarized, never reflowed."""
    body = json.loads((gh_bundle / "pr.json").read_text())["body"]
    intent = (gh_bundle / "intent.md").read_text()
    assert intent.rstrip("\n") == body.rstrip("\n")
    assert len(body) == 2665  # the real PR #23 body
    assert intent.startswith("## PERF-01")
    assert "`_COALESCE_MAX_GAP = 64 KiB`" in intent  # the backtick prose the CLI would corrupt


def test_bundle_json_is_the_ingest_receipt(gh_bundle):
    b = json.loads((gh_bundle / "bundle.json").read_text())
    assert b["schema_version"] == 1
    assert b["pr_id"] == "psdata-23"  # AD-105: matches the directory name
    assert (b["repo"], b["owner"], b["number"]) == ("psdata", "carbonscott", 23)
    assert b["url"] == "https://github.com/carbonscott/psdata/pull/23"
    assert b["head_sha"] == HEAD_SHA
    assert b["base_sha"] == BASE_SHA  # the fact `gh pr view` cannot supply
    assert b["merge_commit"] == MERGE_COMMIT
    assert b["diff_source"] == "pr"  # recorded, NEVER hashed into hunk identity (§6.2)
    assert b["gh_version"] == GH_VERSION
    assert b["skeleton_sha"] == SKELETON_SHA
    assert b["ingested_at"].endswith("Z")


def test_skeleton_reproduces_the_measured_census(gh_bundle):
    """SCHEMA.md §0.1/§2.2 — 9 hunks in 4 files, and the numbers are the real ones."""
    sk = _skeleton(gh_bundle)
    assert sk["schema_version"] == 1
    assert sk["pr_id"] == "psdata-23"
    assert sk["title"].startswith("fix(perf-01): actually coalesce the batch read")
    assert sk["state"] == "merged"
    assert sk["author"] == "carbonscott"
    assert sk["head_sha"] == HEAD_SHA
    assert sk["intent_file"] == "intent.md"  # a POINTER, not a copy

    assert [(f["path"], f["status"], f["additions"], f["deletions"], f["hunk_count"])
            for f in sk["files"]] == CENSUS

    # The arithmetic check that the hunk split is right: it reproduces GitHub's own counts.
    assert sk["stats"] == {"additions": 521, "deletions": 27, "files": 4}
    # The sample schema's {src: 78, tests: 22} is INVERTED. This is the real shape.
    assert sk["shape"] == {"src": 19, "tests": 81, "docs": 0, "bench": 0}
    assert sum(sk["shape"].values()) == 100
    assert sk["skeleton_sha"] == SKELETON_SHA


def test_skeleton_hands_the_agent_ids_it_never_has_to_guess(gh_bundle):
    sk = _skeleton(gh_bundle)
    hunks = _hunks(sk)
    assert len(hunks) == 9
    assert [h["body_sha"] for h in hunks] == BODY_SHAS

    for f in sk["files"]:
        # h1..hN, per-file, in diff order.
        assert [h["id"] for h in f["hunks"]] == [f"h{i}" for i in range(1, f["hunk_count"] + 1)]
        for h in f["hunks"]:
            # Pre-formatted: the agent never string-builds a Ref (§2.1).
            assert h["ref"] == f"psdata-23/{f['path']}#{h['id']}"
            assert h["header"].startswith("@@")
            assert h["body_len"] > 0

    # The Ref the UI's copyRef already puts on the clipboard, byte for byte (§5.2).
    idx = next(f for f in sk["files"] if f["path"] == "src/psdata/index.py")
    assert idx["hunks"][1]["ref"] == "psdata-23/src/psdata/index.py#h2"


def test_body_offset_slices_the_real_body_out_of_pr_diff(gh_bundle):
    """body_offset/body_len exist so no line of diff text is ever duplicated into another
    file. If they are wrong, build_view splices garbage into the view."""
    raw = (gh_bundle / "pr.diff").read_bytes()
    for h in _hunks(_skeleton(gh_bundle)):
        body = raw[h["body_offset"] : h["body_offset"] + h["body_len"]].decode("utf-8")
        lines = body.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        assert lines, "empty body slice"
        assert all(ln[:1] in (" ", "+", "-", "\\", "") for ln in lines)
        assert sum(1 for ln in lines if ln.startswith("+")) == h["additions"]
        assert sum(1 for ln in lines if ln.startswith("-")) == h["deletions"]
        assert not body.startswith("@@")  # the header is NOT part of the body


def test_annotation_slots_are_the_coverage_contract(gh_bundle):
    assert _skeleton(gh_bundle)["annotation_slots"] == {
        "summary": 1,
        "flags": "1..6",
        "file_summaries": 4,
        "hunk_notes": 9,
        "impacts": "0..N",
        "graph_nodes": ">=4",
    }


# --------------------------------------------------------------------------- #
# the bundle ingest produces must satisfy the validator that guards every write path
# --------------------------------------------------------------------------- #


def test_a_freshly_ingested_bundle_validates_clean(gh_bundle):
    """The bundle ingest mints must pass `ad validate` on the spot — with no annotations
    and no notes yet. This is the join with schema.py: AD-102 (every required file present),
    AD-104 (skeleton.json is current w.r.t. pr.diff — i.e. the skeleton_sha we wrote is the
    one the validator recomputes from the frozen bytes), AD-105 (bundle.json.pr_id == the
    directory name) and AD-106 (intent.md is byte-equal to pr.json.body)."""
    schema = pytest.importorskip("annotated_diff.schema")
    errors = [m for m in schema.validate(gh_bundle) if m.startswith("ERROR")]
    assert errors == []


@needs_portfolio
def test_the_offline_bundle_validates_clean_too(portfolio_bundle):
    """The port is only clean if the OFFLINE adapter's bundle is as valid as the online
    one — same required files, same AD-104 digest, same verbatim intent."""
    schema = pytest.importorskip("annotated_diff.schema")
    errors = [m for m in schema.validate(portfolio_bundle) if m.startswith("ERROR")]
    assert errors == []


# --------------------------------------------------------------------------- #
# the two files ingest must never touch
# --------------------------------------------------------------------------- #


def test_refresh_never_touches_annotations_or_notes(tmp_path, fake_gh):
    """SCHEMA.md §6.3: re-ingest re-mints the FACTS and leaves the JUDGMENTS and the
    reviewer's words exactly as they are. notes.jsonl is the one irreplaceable file in the
    system; an ingest that truncated it would destroy the only datum the tool exists to
    carry back."""
    bundle = gh_mod.ingest("carbonscott/psdata", 23, tmp_path / "bundles")

    annotations = bundle / "annotations.json"
    notes = bundle / "notes.jsonl"
    annotations.write_text('{"summary": "the agent was here"}\n')
    notes.write_text('{"v":1,"op":"add","note_id":"n-7f3a91","text":"irreplaceable"}\n')
    before = (annotations.read_bytes(), notes.read_bytes())

    again = gh_mod.ingest("carbonscott/psdata", 23, tmp_path / "bundles", refresh=True)

    assert again == bundle
    assert (annotations.read_bytes(), notes.read_bytes()) == before
    assert json.loads((bundle / "skeleton.json").read_text())["skeleton_sha"] == SKELETON_SHA


def test_ingest_over_an_existing_bundle_refuses_without_refresh(tmp_path, fake_gh):
    gh_mod.ingest("carbonscott/psdata", 23, tmp_path / "bundles")
    with pytest.raises(BundleExistsError, match="already exists"):
        gh_mod.ingest("carbonscott/psdata", 23, tmp_path / "bundles")


def test_ingest_leaves_no_tmp_files_behind(gh_bundle):
    """Every whole-file write is tmp + fsync + os.replace. The tmp must never survive."""
    written = {p.name for p in gh_bundle.iterdir()}
    assert set(INGEST_FILES) <= written
    assert written <= set(INGEST_FILES) | set(OPTIONAL_INGEST_FILES)


# --------------------------------------------------------------------------- #
# portfolio.py — the read-only offline adapter
# --------------------------------------------------------------------------- #

@needs_portfolio
def test_portfolio_reads_the_prose_metadata(portfolio_bundle):
    sk = _skeleton(portfolio_bundle)
    assert sk["pr_id"] == "psdata-23"
    assert (sk["repo"], sk["owner"], sk["number"]) == ("psdata", "carbonscott", 23)
    assert sk["state"] == "merged"
    assert sk["title"].startswith("fix(perf-01): actually coalesce the batch read")


@needs_portfolio
def test_portfolio_says_it_does_not_know_the_shas(portfolio_bundle):
    """DESIGN.md's objection #2 to the portfolio ("no hunk identity, no head SHA"),
    reproduced as nulls rather than as four inventions. A fabricated head_sha would
    silently disarm the force-push detector."""
    b = json.loads((portfolio_bundle / "bundle.json").read_text())
    assert b["head_sha"] is None
    assert b["base_sha"] is None
    assert b["merge_commit"] is None
    assert b["gh_version"] is None  # no `gh` was involved
    assert _skeleton(portfolio_bundle)["author"] is None


@needs_portfolio
def test_portfolio_provenance_fills_only_the_unknowable(tmp_path):
    bundle = portfolio_mod.ingest(
        PORTFOLIO_PR,
        tmp_path / "bundles",
        provenance={"head_sha": HEAD_SHA, "base_sha": BASE_SHA, "author": "carbonscott"},
    )
    b = json.loads((bundle / "bundle.json").read_text())
    assert (b["head_sha"], b["base_sha"]) == (HEAD_SHA, BASE_SHA)
    assert _skeleton(bundle)["author"] == "carbonscott"

    # It cannot quietly rewrite a fact the source actually knows.
    with pytest.raises(IngestError, match="provenance may only supply"):
        portfolio_mod.ingest(
            PORTFOLIO_PR, tmp_path / "b2", provenance={"title": "a nicer title"}
        )


@needs_portfolio
def test_portfolio_intent_is_the_github_body_byte_for_byte(portfolio_bundle, gh_bundle):
    """The portfolio's README carries the body verbatim — including its own '##' headings,
    which is why the extractor runs to EOF instead of stopping at the next section."""
    pf = (portfolio_bundle / "intent.md").read_text()
    gh_intent = (gh_bundle / "intent.md").read_text()
    assert pf == gh_intent
    assert len(pf.rstrip("\n")) == 2665
    assert "## Fix (confined to the batch-read path of `index.py`)" in pf  # not truncated
    assert pf.rstrip("\n").endswith("oracle `7967fd21`.")


@needs_portfolio
def test_portfolio_stats_agree_with_its_own_prose_table(portfolio_bundle):
    """The README's numbers are prose; ours are COMPUTED from the diff. They agree — which
    is the cross-check, not the source."""
    pr = portfolio_mod.read_portfolio(PORTFOLIO_PR)
    assert pr.declared_stats == {"additions": 521, "deletions": 27, "files": 4}
    assert _skeleton(portfolio_bundle)["stats"] == pr.declared_stats
    assert [(f["path"], f["status"], f["additions"], f["deletions"]) for f in pr.declared_files] == [
        (path, status, adds, dels) for path, status, adds, dels, _ in CENSUS
    ]


@needs_portfolio
def test_portfolio_is_never_written_to(tmp_path):
    """The portfolio is READ-ONLY by guardrail. Two proofs: the tree is byte-identical
    afterwards, and an out_dir aimed INTO it is refused outright."""
    def snapshot() -> dict:
        return {
            str(p.relative_to(PORTFOLIO_PR)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(PORTFOLIO_PR.rglob("*"))
            if p.is_file()
        }

    before = snapshot()
    portfolio_mod.ingest(PORTFOLIO_PR, tmp_path / "bundles")
    assert snapshot() == before

    with pytest.raises(portfolio_mod.PortfolioError, match="refusing to write into"):
        portfolio_mod.ingest(PORTFOLIO_PR, PORTFOLIO_PR / "bundles")
    with pytest.raises(portfolio_mod.PortfolioError, match="refusing to write into"):
        portfolio_mod.ingest(PORTFOLIO_PR, PORTFOLIO_PR)


PORTFOLIO_ROOT = PORTFOLIO_PR.parent.parent


@pytest.mark.skipif(not PORTFOLIO_ROOT.is_dir(), reason="portfolio not present")
def test_the_adapter_is_not_overfit_to_pr_23(tmp_path):
    """Every PR in the portfolio — 59 of them, across 6 repos — ingests, validates clean,
    and has stats that agree with its own README. The README is prose (DESIGN.md's objection
    #3); we COMPUTE the numbers from the diff and only then check the prose agreed."""
    schema = pytest.importorskip("annotated_diff.schema")
    prs = sorted(p for p in PORTFOLIO_ROOT.glob("*/PR-*") if p.is_dir())
    assert len(prs) >= 50, "expected the full 59-PR window"

    for d in prs:
        bundle = portfolio_mod.ingest(d, tmp_path / d.parent.name)
        errors = [m for m in schema.validate(bundle) if m.startswith("ERROR")]
        assert errors == [], f"{d.name}: {errors[:2]}"

        pr = portfolio_mod.read_portfolio(d)
        stats = json.loads((bundle / "skeleton.json").read_text())["stats"]
        assert stats == pr.declared_stats, f"{d.name}: computed {stats} != README {pr.declared_stats}"


# --------------------------------------------------------------------------- #
# THE PORT IS CLEAN — same core, same skeleton, either source
# --------------------------------------------------------------------------- #


@needs_portfolio
def test_gh_and_portfolio_skeletons_differ_only_in_headers(gh_bundle, portfolio_bundle):
    """The receipt on DESIGN.md's central measurement (SCHEMA.md §6.2).

    Two renderers of the same PR — GitHub's and a local `git diff` — produce diffs that
    differ on exactly 5 lines, all of them `@@` headers, all of them only in git's trailing
    xfuncname guess. Strip the headers and the two skeletons are BYTE-IDENTICAL: same ids,
    same o/n, same body_sha (9/9), same skeleton_sha.

    Hashing `header + body` would mark 5 of 9 hunks falsely STALE merely by switching ingest
    adapter — the staleness detector firing on its own ingest path. That is why body_sha
    hashes the body plus o/n and never the header.
    """
    sk_gh = _skeleton(gh_bundle)
    sk_pf = _skeleton(portfolio_bundle)
    h_gh, h_pf = _hunks(sk_gh), _hunks(sk_pf)

    # The portfolio genuinely cannot know these three; that is not a skeleton difference.
    for k in ("author", "head_sha", "base_sha"):
        sk_pf[k] = sk_gh[k]

    # --- 1. the headers ARE different, in exactly the 5 places SCHEMA.md §6.2 names ---
    differing = {a["ref"] for a, b in zip(h_gh, h_pf, strict=True) if a["header"] != b["header"]}
    assert differing == HEADER_DIVERGENCE
    assert len(differing) == 5 and len(h_gh) == 9

    # ...and the divergence is ONLY in the trailing xfuncname label: the -o,+n ranges match.
    for a, b in zip(h_gh, h_pf, strict=True):
        assert a["header"].split("@@")[1] == b["header"].split("@@")[1]

    # --- 2. identity is IDENTICAL: 9/9 body_sha, and the same digest over the whole thing -
    assert [h["body_sha"] for h in h_gh] == BODY_SHAS
    assert [h["body_sha"] for h in h_pf] == BODY_SHAS
    assert sk_gh["skeleton_sha"] == sk_pf["skeleton_sha"] == SKELETON_SHA

    # --- 3. body_offset shifts, and that is CORRECT ------------------------------------
    # body_offset is a byte POINTER INTO THIS BUNDLE'S OWN pr.diff, so a longer @@ label
    # above a hunk necessarily moves it. It is not identity — neither body_sha nor
    # skeleton_sha hashes it — and the proof that each offset is right FOR ITS OWN SOURCE
    # is that both slice out the same bytes. The drift is exactly the cumulative
    # header-length delta above each hunk, and totals the 78 bytes SCHEMA.md §6.2 measured.
    raw_gh = (gh_bundle / "pr.diff").read_bytes()
    raw_pf = (portfolio_bundle / "pr.diff").read_bytes()
    running = 0
    for a, b in zip(h_gh, h_pf, strict=True):
        assert a["body_len"] == b["body_len"]
        assert (
            raw_gh[a["body_offset"] : a["body_offset"] + a["body_len"]]
            == raw_pf[b["body_offset"] : b["body_offset"] + b["body_len"]]
        ), f"{a['ref']}: the two sources' offsets do not slice out the same body"
        # A hunk's OWN @@ line sits immediately above its body, so it counts too.
        running += len(b["header"].encode()) - len(a["header"].encode())
        assert b["body_offset"] - a["body_offset"] == running
    assert running == -78 == len(raw_pf) - len(raw_gh)  # every differing byte is in a label

    # --- 4. normalize the two source-relative display fields, and the documents are equal -
    def canon(sk: dict) -> str:
        for f in sk["files"]:
            for h in f["hunks"]:
                h["header"] = "@@"  # the xfuncname artifact
                h["body_offset"] = 0  # the pointer into this source's own pr.diff
        return json.dumps(sk, indent=2, sort_keys=True)

    assert canon(sk_gh) == canon(sk_pf)


@needs_portfolio
def test_the_header_is_the_only_thing_that_differs_in_the_raw_diffs(portfolio_bundle, gh_bundle):
    """The upstream fact the skeleton test rests on: 627 lines each, 5 differing lines, all @@."""
    a = (gh_bundle / "pr.diff").read_text().split("\n")
    b = (portfolio_bundle / "pr.diff").read_text().split("\n")
    assert len(a) == len(b)
    differing = [(x, y) for x, y in zip(a, b, strict=True) if x != y]
    assert len(differing) == 5
    assert all(x.startswith("@@") and y.startswith("@@") for x, y in differing)

    # Bodies byte-identical: the md5 SCHEMA.md §6.2 records for both sources.
    def body_md5(lines: list[str]) -> str:
        joined = "\n".join(ln for ln in lines if not ln.startswith("@@"))
        return hashlib.md5(joined.encode()).hexdigest()

    assert body_md5(a) == body_md5(b)


# --------------------------------------------------------------------------- #
# guardrails
# --------------------------------------------------------------------------- #


BANNED_HTTP = ("requests", "httpx", "aiohttp", "urllib.request", "urllib3", "http.client")


def test_ingest_source_names_no_http_client():
    """The app's defining guardrail is zero network calls at runtime. `ad ingest` reaches
    GitHub through a `gh` SUBPROCESS — never through an HTTP library, which is what keeps
    one out of the runtime venv entirely. (MCP lost the debate partly for dragging `httpx`
    into it.)"""
    pkg = Path(gh_mod.__file__).parent
    for src in pkg.glob("*.py"):
        text = src.read_text()
        for name in BANNED_HTTP:
            assert f"import {name}" not in text, f"{src.name} imports {name}"
            assert f"from {name} import" not in text, f"{src.name} imports from {name}"


def test_importing_ingest_pulls_in_no_http_client():
    """The grep above is necessary but not sufficient — a transitive import would slip past
    it. So ask a CLEAN interpreter what actually landed in sys.modules."""
    probe = (
        "import sys; import annotated_diff.ingest.gh, annotated_diff.ingest.portfolio; "
        f"print([m for m in {BANNED_HTTP!r} if m in sys.modules])"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert out == "[]", f"importing annotated_diff.ingest pulled in an HTTP client: {out}"


def test_gh_failure_surfaces_ghs_own_stderr(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "gh"
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "sys.stderr.write('could not find pull request 999\\n')\n"
        "sys.exit(1)\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")

    with pytest.raises(gh_mod.GhError) as exc:
        gh_mod.ingest("carbonscott/psdata", 999, tmp_path / "bundles")
    assert "could not find pull request 999" in str(exc.value)
    assert not (tmp_path / "bundles" / "psdata-999").exists()  # no half-written bundle


def test_a_bare_repo_name_is_refused_not_guessed(tmp_path):
    with pytest.raises(IngestError, match="<owner>/<name>"):
        gh_mod.ingest("psdata", 23, tmp_path)


# --------------------------------------------------------------------------- #
# the pure core both adapters share
# --------------------------------------------------------------------------- #


def _meta(**kw) -> PRMeta:
    base = dict(
        pr_id="psdata-23", repo="psdata", owner="carbonscott", number=23,
        url="https://github.com/carbonscott/psdata/pull/23",
        title="fix(perf-01): actually coalesce the batch read", slug="x", state="merged",
    )
    return PRMeta(**{**base, **kw})


def test_mint_skeleton_is_a_pure_function_of_the_diff():
    text = GH_DIFF.read_text()
    assert mint_skeleton(_meta(), text) == mint_skeleton(_meta(), text)


def test_make_pr_id_rejects_what_a_ref_cannot_anchor():
    assert make_pr_id("psdata", 23) == "psdata-23"
    assert make_pr_id("PSData", 23) == "psdata-23"  # the Ref grammar is lowercase
    with pytest.raises(IngestError, match="not a valid pr_id"):
        make_pr_id("has space", 23)


@pytest.mark.parametrize(
    "title,expected",
    [
        ("fix(perf-01): actually coalesce the batch read", "fix-perf-01-actually-coalesce-the-batch"),
        ("feat: US-002 — Replace sys.exit", "feat-us-002-replace-sys-exit"),
        ("", ""),
    ],
)
def test_slugify_is_deterministic_and_url_safe(title, expected):
    slug = slugify(title)
    assert slug == expected
    assert slug == slugify(title)  # both adapters compute the same one
    assert len(slug) <= 40


@needs_portfolio
def test_slug_is_recorded_and_identical_across_adapters(gh_bundle, portfolio_bundle):
    """`slug` feeds the left rail's search predicate (title + summary + slug, UI-SPEC R2).
    It is a pure function of the title, so the two adapters cannot disagree on it."""
    a = json.loads((gh_bundle / "bundle.json").read_text())
    b = json.loads((portfolio_bundle / "bundle.json").read_text())
    title = json.loads((gh_bundle / "pr.json").read_text())["title"]
    assert a["slug"] == b["slug"] == slugify(title)
    assert a["slug"].startswith("fix-perf-01-actually-coalesce")


def test_atomic_write_replaces_rather_than_truncates(tmp_path):
    """os.replace is POSIX-atomic: a concurrent reader sees the old file or the new one,
    never a torn one. The serve shim is threaded; this is what stops two rebuilds from
    serving a blank page."""
    from annotated_diff.ingest import atomic_write_text

    target = tmp_path / "view.json"
    atomic_write_text(target, "old")
    atomic_write_text(target, "new-and-longer")
    assert target.read_text() == "new-and-longer"
    assert list(tmp_path.iterdir()) == [target]  # no .tmp.<pid> survivor


def test_subprocess_is_never_run_through_a_shell():
    """Prose full of backticks and `$` is the reason the CLI is not the authoring channel;
    a shell in the ingest path would re-import the same hazard."""
    src = Path(gh_mod.__file__).read_text()
    assert "shell=True" not in src
    assert "os.system" not in src
