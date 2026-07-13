"""Bundle builders for the storage/validation tests.

Plain functions, not pytest fixtures, so this module never contends with the
shared `conftest.py` (owned by the diff builder).

The skeleton is SCHEMA.md §2.2 **verbatim** — measured from the real PR #23, not
invented. `test_schema.py::test_fixture_skeleton_sha_is_the_measured_one` proves it
still hashes to the `sha256:1e1f8b30026fa830` the document records.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parents[1]
REFERENCE = REPO_ROOT / "reference"

SKELETON_FIXTURE = FIXTURES / "skeleton.psdata-23.json"
SAMPLE_DOC = REFERENCE / "annotation-schema.sample.json"

#: The read-only portfolio. Read from; NEVER written to.
PORTFOLIO_DIFF = Path(
    "/home/exedev/projects/min-lcls2/pr-review-2026-07-12/psdata/"
    "PR-23-fix-perf-01-actually-coalesce-the/pr.diff"
)

#: PR #23's body. Byte-identical in `intent.md` and `pr.json.body` — AD-106 checks
#: exactly that, which is what turns the duplication into a *checked* invariant.
INTENT = """PERF-01: the batch read claimed to coalesce and did not.

`read_events` issued one pread per dgram. This PR merges adjacent spans whose gap is
under `_COALESCE_MAX_GAP = 64 KiB` into a single pread, then slices the buffer.

Byte-exact: the assembled dgrams are identical; only the syscall count changes.
"""


def real_pr_diff() -> str:
    """The real 627-line diff of PR #23."""
    for candidate in (FIXTURES / "psdata-23.gh.diff", FIXTURES / "psdata-23.portfolio.diff"):
        if candidate.exists():
            return candidate.read_text(encoding="utf-8")
    if PORTFOLIO_DIFF.exists():
        return PORTFOLIO_DIFF.read_text(encoding="utf-8")
    return "diff --git a/run_tests.sh b/run_tests.sh\n"  # AD-102 only needs the file to exist


def skeleton_doc() -> dict:
    return json.loads(SKELETON_FIXTURE.read_text(encoding="utf-8"))


def build_bundle(tmp_path: Path, name: str = "psdata-23") -> Path:
    """A complete, clean bundle: 4 files, 9 hunks, no annotations, no notes."""
    sk = skeleton_doc()
    d = tmp_path / name
    d.mkdir(parents=True, exist_ok=True)

    shutil.copyfile(SKELETON_FIXTURE, d / "skeleton.json")
    (d / "pr.diff").write_text(real_pr_diff(), encoding="utf-8")
    (d / "intent.md").write_text(INTENT, encoding="utf-8")
    (d / "pr.json").write_text(
        json.dumps(
            {
                "number": 23,
                "title": sk["title"],
                "author": {"login": "carbonscott"},
                "state": "MERGED",
                "body": INTENT,
                "headRefOid": sk["head_sha"],
                "baseRefOid": sk["base_sha"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (d / "bundle.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pr_id": name,
                "repo": "psdata",
                "owner": "carbonscott",
                "number": 23,
                "url": "https://github.com/carbonscott/psdata/pull/23",
                "ingested_at": "2026-07-12T00:00:00Z",
                "diff_source": "pr",
                "base_sha": sk["base_sha"],
                "head_sha": sk["head_sha"],
                "merge_commit": "310d6861579ee9b144393469b82f8350a78ce1d2",
                "gh_version": "gh version 2.x",
                "skeleton_sha": sk["skeleton_sha"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return d


def clean_annotations() -> dict:
    """A well-formed annotations.json: every anchor real, no fact re-authored, no
    diff text transcribed, every impact identified."""
    sk = skeleton_doc()
    return {
        "schema_version": 1,
        "pr_id": "psdata-23",
        "skeleton_sha": sk["skeleton_sha"],
        "generated_at": "2026-07-12T09:14:00Z",
        "generator": "claude-code",
        "summary": "Merges adjacent dgram spans into one pread, byte-exact.",
        "flags": [
            {"kind": "risk", "label": "Hot path", "note": "read_events runs on every batch read."}
        ],
        "files": [
            {
                "path": "run_tests.sh",
                "summary": "Adds the new perf test to the default suite.",
                "hunks": [{"id": "h1", "note": "Registers test_perf01_coalesced_reads.py."}],
            },
            {
                "path": "src/psdata/index.py",
                "summary": "Implements the coalescing read.",
                "hunks": [
                    {"id": "h1", "note": "New _coalesce helper."},
                    {
                        "id": "h2",
                        "note": "read_events merges spans under the gap threshold.",
                        "impacts": [
                            {
                                "id": "i1",
                                "target": "tests/test_batch_us009.py",
                                "note": "The pread-count assertions move with this.",
                            }
                        ],
                    },
                ],
            },
            {
                "path": "tests/test_batch_us009.py",
                "summary": "Tightens the syscall assertions.",
                "hunks": [{"id": f"h{i}", "note": f"Assertion {i}."} for i in range(1, 6)],
            },
            {
                "path": "tests/test_perf01_coalesced_reads.py",
                "summary": "New end-to-end perf regression test.",
                "hunks": [{"id": "h1", "note": "349 lines of new coverage."}],
            },
        ],
        "graph": {
            "nodes": [
                {"id": "index", "label": "index.py", "group": "changed", "path": "src/psdata/index.py"},
                {
                    "id": "batch",
                    "label": "test_batch_us009",
                    "group": "tests",
                    "path": "tests/test_batch_us009.py",
                },
            ],
            "rels": [{"from": "batch", "to": "index", "label": "covers", "dashed": False}],
        },
    }


def write_annotations(bundle_dir: Path, doc: dict) -> Path:
    p = bundle_dir / "annotations.json"
    p.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return p
