# `annotated-diff` — On-Disk Data Contract

**Status: FROZEN.** This document is the normative spec for every byte `annotated-diff` writes or reads.
It is implemented verbatim. Where it disagrees with `annotation-schema.sample.json`, **this document wins** —
the sample is mock data and is wrong on the facts (see §0.2).

Architecture decided 3–0: **filesystem-native**. Input unit = one PR, ingested via `gh` into a self-contained
bundle directory. Storage = plain files. `build_view(bundle_dirs) -> dict` is the only function that knows what
a diff or an annotation is. Claude Code's channel is **files** — it Reads `skeleton.json`, Writes
`annotations.json`, and reads notes back. With exactly one exception, spelled out in §4.1.

---

## 0. Ground truth: PR #23

Every example in this document is **real**, measured from `carbonscott/psdata` PR #23, not invented.

```
$ gh pr view 23 --repo carbonscott/psdata --json ...
title      fix(perf-01): actually coalesce the batch read (real syscall reduction, byte-exact)
author     carbonscott          state MERGED
base       main @ e6372b1e58eaf852d804498dbfdfbd4bd6ce4ec4
head       fix/perf-01 @ 7fa833c5b646c7cc961c8202d28a30671e5bee1e
merge      310d6861579ee9b144393469b82f8350a78ce1d2
+521 / -27 across 4 files, 3 commits
```

### 0.1 The real hunk census — 9 hunks in 4 files

Counted from the actual `gh pr diff 23 --repo carbonscott/psdata` (627 lines). These are the ids the agent gets
handed and never has to guess:

| file | status | +/- | hunks | hunk ids |
|---|---|---|---|---|
| `run_tests.sh` | modified | +1 / −0 | **1** | `h1` |
| `src/psdata/index.py` | modified | +101 / −5 | **2** | `h1`, `h2` |
| `tests/test_batch_us009.py` | modified | +70 / −22 | **5** | `h1`…`h5` |
| `tests/test_perf01_coalesced_reads.py` | added | +349 / −0 | **1** | `h1` |
| **total** | | **+521 / −27** | **9** | |

Per-file `+/-` reproduce GitHub's own `files[].additions/deletions` exactly, which is the arithmetic check that
the hunk split is right: `1+101+70+349 = 521` and `0+5+22+0 = 27`.

### 0.2 What the sample schema gets wrong — and why the schema must catch it

`annotation-schema.sample.json` annotates **`src/psdata/reader.py`** and **`src/psdata/const.py`**.
**Neither file exists in PR #23.** It also claims `stats {additions: 48, deletions: 14, files: 3}` (real: 521/27/4)
and `shape {src: 78, tests: 22}` (real: **src 19, tests 81** — the proportions are inverted; one test file alone
is +349).

This is not a nitpick, it is the design's central hazard, stated by all three judges: an agent-authored anchor to a
file the PR does not touch **reaches disk, renders nowhere, and is findable by nothing**. Filesystem-native
concedes write-time foreign keys; §7 is how it pays that back. Every rule below exists so that
`ad validate` turns exactly this mistake into a non-zero exit with a did-you-mean.

---

## 1. Bundle layout

One PR = one self-contained directory. Nothing outside it is needed to render it.

```
bundles/psdata-23/
├── bundle.json        meta + provenance (the ingest receipt)
├── pr.json            raw `gh pr view` payload, verbatim
├── pr.diff            raw `gh pr diff` payload, verbatim  ← the ONLY home of diff text
├── intent.md          PR body VERBATIM — never summarized, by anyone
├── skeleton.json      core-minted worksheet: stable hunk ids the agent never guesses
├── annotations.json   agent-authored judgments. NO diff bodies.
├── notes.jsonl        append-only event log: reviewer notes + agent replies
└── view.json          derived render cache (disposable)
```

| file | written by | write discipline | regenerable? |
|---|---|---|---|
| `bundle.json` | **core** (`ad ingest`) | whole-file, tmp + `os.replace` | yes (re-ingest) |
| `pr.json` | **core** (`ad ingest`) | whole-file, tmp + `os.replace`; **immutable after ingest** | yes (re-ingest) |
| `pr.diff` | **core** (`ad ingest`) | whole-file, tmp + `os.replace`; **immutable after ingest** | yes (re-ingest) |
| `intent.md` | **core** (`ad ingest`) | whole-file, tmp + `os.replace`; **immutable after ingest** | yes (re-ingest) |
| `skeleton.json` | **core** (derived from `pr.diff` + `pr.json`) | whole-file, tmp + `os.replace` | yes — pure function of `pr.diff` |
| `annotations.json` | **agent** (Claude Code `Write`, or `ad annotate apply --from`) | **whole-file rewrite** — the agent owns the whole document | no — **this is judgment, not fact** |
| `notes.jsonl` | **reviewer** (via the serve shim) **+ agent** (via `ad notes …`) | **append-only, `O_APPEND` + `fsync`. NEVER a whole-file Write.** | **NO — irreplaceable. See §4.1.** |
| `view.json` | **core** (`build_view`) | derived; tmp + `os.replace` | yes — pure function of the other files |

**`intent.md` is the PR body, byte-for-byte.** Intent is the primary review axis; the tool never summarizes it and
the agent never restates it. It is extracted from `pr.json.body` at ingest and `ad validate` checks the two are
byte-equal (`AD-106`), so the duplication is a *checked invariant* rather than a place two copies can drift.

**What is deliberately NOT in the bundle.** No `web/`, no `review.html`, no vendored fonts. Derived render assets
are **shared across bundles**, not copied into each one — 59 PRs must not mean 59 copies of IBM Plex, and the
zero-network audit must have exactly one tree to grep. `ad serve` takes N bundles and serves one shared `web/`,
routing a POSTed note by looking `payload.pr` up in the **served-bundle set** — a dict lookup, never a path join
(`pr: "../../../etc"` must not become a filesystem path).

**No `annotations.todo.json`.** The winning proposal carried a separate empty-slot worksheet alongside
`skeleton.json`. Two files that must agree is one file too many: the slot checklist is folded into
`skeleton.json.annotation_slots` (§2.5), so the agent reads exactly one worksheet.

**The two irreplaceable-vs-derived classes.** `pr.diff`/`pr.json`/`skeleton.json`/`view.json` can all be rebuilt
from GitHub or from each other; delete them and lose nothing. `annotations.json` and `notes.jsonl` cannot.
`annotations.json` is a single-writer whole-file document, so a rewrite is safe. `notes.jsonl` has **two**
writers and is therefore append-only — this is the single most important rule in this document (§4.1).

**Why `tmp + os.replace` for every whole-file write.** The serve shim is a `ThreadingHTTPServer`; two handlers
rebuilding `view.json` concurrently will otherwise truncate each other and serve a blank page. Write to
`<name>.tmp.<pid>` in the same directory, `fsync`, then `os.replace()` onto the target — POSIX-atomic within a
filesystem.

**Bundle id.** The directory name is the `pr_id`: `<repo>-<number>`, e.g. `psdata-23`. It is the first segment of
every Ref (§5), so it must not contain `/` or `#`.

### 1.1 `bundle.json`

The ingest receipt. Freezes *what was fetched and how*, so staleness (§6) is a comparison against a known point.

```json
{
  "schema_version": 1,
  "pr_id": "psdata-23",
  "repo": "psdata",
  "owner": "carbonscott",
  "number": 23,
  "url": "https://github.com/carbonscott/psdata/pull/23",
  "ingested_at": "2026-07-12T00:00:00Z",
  "diff_source": "pr",
  "base_sha": "e6372b1e58eaf852d804498dbfdfbd4bd6ce4ec4",
  "head_sha": "7fa833c5b646c7cc961c8202d28a30671e5bee1e",
  "merge_commit": "310d6861579ee9b144393469b82f8350a78ce1d2",
  "gh_version": "gh version 2.x",
  "skeleton_sha": "sha256:1e1f8b30026fa830"
}
```

- `diff_source` ∈ `{"pr", "merge-first-parent"}` — which diff renderer produced `pr.diff`. **Recorded, never
  hashed into hunk identity** (§6 explains why: the two sources emit different `@@` labels for identical bodies).
- `skeleton_sha` — digest of the canonical skeleton (§2.3). The staleness anchor.

---

## 2. `skeleton.json` — the worksheet

Core-generated, **read-only to the agent**. Its entire job: hand the agent stable ids so it never counts hunks in
its head. (Across 9 hunks in 4 files — where `index.py`'s `h1` and `h2` are 66 lines apart — an LLM counting hunks
by eye will eventually write `h3` where it meant `h2`.)

The agent reads this file, and writes `annotations.json` keyed to the ids it finds here. It never invents a path
and never invents a hunk id.

### 2.1 Fields

| field | type | notes |
|---|---|---|
| `schema_version` | int | `1` |
| `pr_id` | string | `"psdata-23"` — bundle id, first segment of every Ref |
| `repo` / `owner` / `number` | string / string / int | |
| `title` | string | verbatim from GitHub. **Fact — the agent must not restate it.** |
| `intent_file` | string | always `"intent.md"`. A **pointer, not a copy** — the PR body is verbatim in `intent.md` and is never inlined here, so there is no second copy to drift. The agent reads it; it NEVER summarizes it into `annotations.json`. |
| `state` | enum | `open` \| `closed` \| `merged` |
| `author` | string | |
| `head_sha` / `base_sha` | string | |
| `stats` | object | `{additions, deletions, files}` — **computed**, never authored |
| `shape` | object | `{src, tests, docs, bench}` int percentages summing to 100 — **computed** (§2.4), never authored |
| `skeleton_sha` | string | `"sha256:<16 hex>"` — digest of the canonical skeleton (§2.3) |
| `files[]` | array | in `pr.diff` order |
| `annotation_slots` | object | the fill-in checklist (§2.5) |

**`files[]` entry**

| field | type | notes |
|---|---|---|
| `path` | string | new-side path, repo-relative, POSIX separators |
| `old_path` | string \| null | non-null only when `status == "renamed"` |
| `status` | enum | `added` \| `modified` \| `removed` \| `renamed` |
| `additions` / `deletions` | int | per file |
| `hunk_count` | int | **the count the agent must match** |
| `hunks[]` | array | in diff order |

**`hunks[]` entry** — this is the row the agent annotates against.

| field | type | notes |
|---|---|---|
| `id` | string | `h1..hN`, per-file, diff order. **Stable within an ingest.** |
| `ref` | string | the full typed Ref, e.g. `psdata-23/src/psdata/index.py#h2` — **pre-formatted so the agent never string-builds it** |
| `header` | string | the `@@` line **verbatim**, incl. its context label. Display only. **Not hashed** (§6). |
| `o` / `o_lines` | int | old start line / old line count |
| `n` / `n_lines` | int | new start line / new line count |
| `additions` / `deletions` | int | within this hunk |
| `body_sha` | string | `"sha256:<16 hex>"` over body + `o`/`n` only (§6) |
| `body_offset` / `body_len` | int | byte span of the hunk body inside `pr.diff`. Lets `build_view` slice the text out without re-parsing, and is why **no diff text is ever duplicated into another file**. |

### 2.2 The real `skeleton.json` for `psdata-23`

Values below are measured, not illustrative. `body_sha` is reproducible with §6.1's algorithm.

```json
{
  "schema_version": 1,
  "pr_id": "psdata-23",
  "repo": "psdata",
  "owner": "carbonscott",
  "number": 23,
  "title": "fix(perf-01): actually coalesce the batch read (real syscall reduction, byte-exact)",
  "intent_file": "intent.md",
  "state": "merged",
  "author": "carbonscott",
  "head_sha": "7fa833c5b646c7cc961c8202d28a30671e5bee1e",
  "base_sha": "e6372b1e58eaf852d804498dbfdfbd4bd6ce4ec4",
  "stats": { "additions": 521, "deletions": 27, "files": 4 },
  "shape": { "src": 19, "tests": 81, "docs": 0, "bench": 0 },
  "skeleton_sha": "sha256:1e1f8b30026fa830",

  "files": [
    {
      "path": "run_tests.sh",
      "old_path": null,
      "status": "modified",
      "additions": 1, "deletions": 0,
      "hunk_count": 1,
      "hunks": [
        { "id": "h1", "ref": "psdata-23/run_tests.sh#h1",
          "header": "@@ -71,6 +71,7 @@ if [[ ${#TESTS[@]} -eq 0 && \"${PSDATA_NO_DEFAULT_TESTS:-}\" != \"1\" ]]; then",
          "o": 71, "o_lines": 6, "n": 71, "n_lines": 7,
          "additions": 1, "deletions": 0,
          "body_sha": "sha256:960f8ab70c70b705" }
      ]
    },
    {
      "path": "src/psdata/index.py",
      "old_path": null,
      "status": "modified",
      "additions": 101, "deletions": 5,
      "hunk_count": 2,
      "hunks": [
        { "id": "h1", "ref": "psdata-23/src/psdata/index.py#h1",
          "header": "@@ -952,6 +952,72 @@ def _assemble_stream_dgram(self, stream, chunk_path, offset, size, raw, ts,",
          "o": 952, "o_lines": 6, "n": 952, "n_lines": 72,
          "additions": 66, "deletions": 0,
          "body_sha": "sha256:45bff103b8e0c8a4" },
        { "id": "h2", "ref": "psdata-23/src/psdata/index.py#h2",
          "header": "@@ -1081,11 +1147,41 @@ def read_events(self, ks, *, max_bytes=DEFAULT_READ_MEM_LIMIT):",
          "o": 1081, "o_lines": 11, "n": 1147, "n_lines": 41,
          "additions": 35, "deletions": 5,
          "body_sha": "sha256:ade8e6b6f28dfc47" }
      ]
    },
    {
      "path": "tests/test_batch_us009.py",
      "old_path": null,
      "status": "modified",
      "additions": 70, "deletions": 22,
      "hunk_count": 5,
      "hunks": [
        { "id": "h1", "ref": "psdata-23/tests/test_batch_us009.py#h1",
          "header": "@@ -18,9 +18,11 @@",
          "o": 18, "o_lines": 9, "n": 18, "n_lines": 11,
          "additions": 5, "deletions": 3,
          "body_sha": "sha256:7c23a7619960297c" },
        { "id": "h2", "ref": "psdata-23/tests/test_batch_us009.py#h2",
          "header": "@@ -226,9 +228,11 @@ def test_read_stack_matches_per_event():",
          "o": 226, "o_lines": 9, "n": 228, "n_lines": 11,
          "additions": 5, "deletions": 3,
          "body_sha": "sha256:72789d186561c416" },
        { "id": "h3", "ref": "psdata-23/tests/test_batch_us009.py#h3",
          "header": "@@ -254,12 +258,12 @@ def test_batch_coalesces_pread_no_scan():",
          "o": 254, "o_lines": 12, "n": 258, "n_lines": 12,
          "additions": 2, "deletions": 2,
          "body_sha": "sha256:be642df01425367b" },
        { "id": "h4", "ref": "psdata-23/tests/test_batch_us009.py#h4",
          "header": "@@ -274,11 +278,61 @@ def spy_open(path, *a, **kw):",
          "o": 274, "o_lines": 11, "n": 278, "n_lines": 61,
          "additions": 55, "deletions": 5,
          "body_sha": "sha256:415ba6d50bb6eb33" },
        { "id": "h5", "ref": "psdata-23/tests/test_batch_us009.py#h5",
          "header": "@@ -287,16 +341,10 @@ def spy_open(path, *a, **kw):",
          "o": 287, "o_lines": 16, "n": 341, "n_lines": 10,
          "additions": 3, "deletions": 9,
          "body_sha": "sha256:d148cc7ccbb133e8" }
      ]
    },
    {
      "path": "tests/test_perf01_coalesced_reads.py",
      "old_path": null,
      "status": "added",
      "additions": 349, "deletions": 0,
      "hunk_count": 1,
      "hunks": [
        { "id": "h1", "ref": "psdata-23/tests/test_perf01_coalesced_reads.py#h1",
          "header": "@@ -0,0 +1,349 @@",
          "o": 0, "o_lines": 0, "n": 1, "n_lines": 349,
          "additions": 349, "deletions": 0,
          "body_sha": "sha256:75bcbfc6f804dcf2" }
      ]
    }
  ],

  "annotation_slots": {
    "summary": 1,
    "flags": "1..6",
    "file_summaries": 4,
    "hunk_notes": 9,
    "impacts": "0..N",
    "graph_nodes": ">=4"
  }
}
```

### 2.3 `skeleton_sha`

```
canon = json.dumps(
    [ {"path": f.path,
       "hunks": [ {"id": h.id, "o": h.o, "n": h.n, "body_sha": h.body_sha} for h in f.hunks ]}
      for f in files ],
    sort_keys=True, separators=(",", ":"))
skeleton_sha = "sha256:" + sha256(canon.encode()).hexdigest()[:16]
```

Measured for PR #23: **`sha256:1e1f8b30026fa830`**. It covers only identity (path, id, ranges, body hash) — not
titles, stats, or headers — so it changes exactly when an anchor's meaning changes.

### 2.4 `shape` — computed, never authored

Weight each file by **churn = additions + deletions**, bucket it, convert to integer percentages with the
**largest-remainder method** so the four values sum to exactly 100.

Bucket by first match, in this precedence order (the order matters — `tests/` beats `src/`):

1. `bench` — path contains a `bench/` or `benchmarks/` segment, or basename starts with `bench_` / contains `_bench`
2. `tests` — path contains a `test/` or `tests/` segment, or basename starts with `test_`, ends `_test.py`, or contains `test`
3. `docs` — path contains a `doc/` or `docs/` segment, or basename ends `.md` / `.rst` / `.txt`
4. `src` — everything else

For PR #23:

| file | churn | bucket |
|---|---|---|
| `run_tests.sh` | 1 | tests (basename contains `test`) |
| `src/psdata/index.py` | 106 | src |
| `tests/test_batch_us009.py` | 92 | tests |
| `tests/test_perf01_coalesced_reads.py` | 349 | tests |

`src = 106/548 = 19.343% → 19` · `tests = 442/548 = 80.657% → 81` · `docs = 0` · `bench = 0` · **sum = 100.**

The sample's `{src: 78, tests: 22}` is the inversion this rule exists to prevent. **An agent-supplied `shape`
that disagrees with this computation is a hard error** (§7, `AD-311`) — not a warning, not a silent overwrite.

### 2.5 `annotation_slots`

The coverage contract, restated as a checklist so `ad coverage --fail-under 100` and the agent are reading the
same numbers. For PR #23: 1 summary, 4 file summaries, **9 hunk notes**, ≥1 flag, ≥4 graph nodes.

---

## 3. `annotations.json` — agent-authored

The agent's judgments. **Facts live elsewhere.**

### 3.0 Why this is not the sample schema — and does not contradict it

`annotation-schema.sample.json` is the **wire format**, not the storage format. Its shape — a window document with
`prs[]`, each carrying `stats`, `shape`, `intent`, and hunk `body` text — is exactly what `build_view()` **emits**
to clients. It is not what the agent writes.

> **Storage is normalized; the view is denormalized; the schema is the view.**

`build_view()` is the join: it reads `skeleton.json` (facts), `annotations.json` (judgments), `pr.diff` (text) and
`notes.jsonl` (folded events), and emits the sample-schema document with the hunk `body`, `o`, `n`, `header`,
`stats`, `shape` and `intent` **spliced back in from the files that own them**. So the component still receives
every field it renders; the agent simply never authors a field it could get wrong. Nothing about the sample's
*wire* shape is rejected here — only its use as a *storage* shape.

### 3.1 The four hard rules

1. **NO diff bodies.** Diff text lives in `pr.diff` and nowhere else. The agent never transcribes a line of diff.
   Structurally enforced: `body`, `header`, `o`, `n` are **forbidden properties** on a hunk annotation
   (`additionalProperties: false` + explicit `not` guards, §3.3). `build_view` splices the body in from
   `pr.diff` at `body_offset..body_offset+body_len`.
2. **Keyed to skeleton ids.** Every `path` must exist in `skeleton.json`; every hunk `id` must exist in that
   file's hunk list. This is the foreign key the filesystem does not enforce and §7 does.
3. **Facts are not re-authored.** `title`, `intent`, `stats`, `state`, `author`, `head_sha` MUST NOT appear.
   `shape` MAY appear, but only if it is byte-equal to the computed value (§2.4) — otherwise it is an error.
   The agent is never the source of truth for a number it could have miscounted.
4. **Every impact has an id.** The design component's `onShowImpact` (`PR-Review.dc.html:559`) is a no-arg stub
   bound to `() => this.setState({ tab: 'graph' })` — it flips the tab but cannot say *which* impact to reveal.
   Stable `impact.id` is what lets the fixed handler take an argument: `onShowImpact("i1")`.

   Format: **`i1..iN`, unique across the whole document**, in document order. The winning proposal sketched
   `<hunk_id>:<index>` (e.g. `h3:0`), which is **rejected**: hunk ids are only unique *per file*, so
   `index.py#h3:0` and `test_batch_us009.py#h3:0` collide on exactly the identifier `onShowImpact` must
   disambiguate. A document-scoped counter cannot collide. (Judge-silent area: the debate required "stable impact
   ids" and specified no format — this is decided here, see §8 item 3.)

### 3.2 Shape of the document

```json
{
  "schema_version": 1,
  "pr_id": "psdata-23",
  "skeleton_sha": "sha256:1e1f8b30026fa830",
  "generated_at": "2026-07-12T09:14:00Z",
  "generator": "claude-code",

  "summary": "One plain sentence: what this PR is about.",

  "flags": [
    { "kind": "risk", "label": "Hot path", "note": "Short, objective rationale — no verdicts." }
  ],

  "files": [
    {
      "path": "src/psdata/index.py",
      "summary": "What this file's changes do.",
      "hunks": [
        {
          "id": "h2",
          "note": "What this specific diff does locally.",
          "impacts": [
            { "id": "i1",
              "target": "tests/test_batch_us009.py",
              "note": "Why this change matters elsewhere." }
          ]
        }
      ]
    }
  ],

  "graph": {
    "nodes": [
      { "id": "index",  "label": "index.py",       "group": "changed", "path": "src/psdata/index.py" },
      { "id": "batch",  "label": "test_batch_us009", "group": "tests", "path": "tests/test_batch_us009.py" }
    ],
    "rels": [
      { "from": "batch", "to": "index", "label": "covers", "dashed": false }
    ]
  }
}
```

**`skeleton_sha` is mandatory.** It is how the tool knows *which ingest the agent was looking at*. If it does not
match the current `skeleton.json`, the annotations were written against a different diff and every anchor in them
is suspect (§6.3, `AD-401`).

**Graph carries `group`, never coordinates.** `nx`/`ny` are presentation and are **computed by core**. An
agent-supplied `nx` or `ny` is rejected (`AD-330`) — the agent authors *structure* (`group`, `rels`), core authors
*layout*. `node.path`, when present, must resolve to a skeleton file (`AD-331`), which is what makes the graph
checkable rather than decorative.

### 3.3 JSON Schema (draft 2020-12)

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://annotated-diff/schema/annotations-v1.json",
  "title": "annotated-diff annotations.json",
  "type": "object",
  "additionalProperties": false,
  "required": ["schema_version", "pr_id", "skeleton_sha", "summary", "files"],

  "$defs": {
    "hunkId":   { "type": "string", "pattern": "^h[1-9][0-9]*$" },
    "impactId": { "type": "string", "pattern": "^i[1-9][0-9]*$" },
    "prId":     { "type": "string", "pattern": "^[a-z0-9][a-z0-9._-]*-[0-9]+$" },
    "sha":      { "type": "string", "pattern": "^sha256:[0-9a-f]{16}$" },
    "path": {
      "type": "string",
      "minLength": 1,
      "pattern": "^(?!/)(?!.*(^|/)\\.\\.(/|$))[^#\\n]+$",
      "description": "Repo-relative POSIX path. No leading slash, no '..' segment, no '#' (Ref separator)."
    },
    "prose": { "type": "string", "minLength": 1, "maxLength": 2000 },

    "forbidDiffText": {
      "description": "Rule 1: the agent never transcribes diff text or facts core already owns.",
      "not": {
        "anyOf": [
          { "required": ["body"] },   { "required": ["header"] },
          { "required": ["o"] },      { "required": ["n"] },
          { "required": ["lines"] },  { "required": ["diff"] },
          { "required": ["patch"] }
        ]
      }
    }
  },

  "properties": {
    "schema_version": { "const": 1 },
    "pr_id":          { "$ref": "#/$defs/prId" },
    "skeleton_sha":   { "$ref": "#/$defs/sha" },
    "generated_at":   { "type": "string", "format": "date-time" },
    "generator":      { "type": "string" },

    "summary": { "$ref": "#/$defs/prose" },

    "shape": {
      "description": "OPTIONAL and DISTRUSTED. If present it MUST equal the value core computes (§2.4). Disagreement is error AD-311, never a silent overwrite. Omitting it is the recommended practice.",
      "type": "object",
      "additionalProperties": false,
      "required": ["src", "tests", "docs", "bench"],
      "properties": {
        "src":   { "type": "integer", "minimum": 0, "maximum": 100 },
        "tests": { "type": "integer", "minimum": 0, "maximum": 100 },
        "docs":  { "type": "integer", "minimum": 0, "maximum": 100 },
        "bench": { "type": "integer", "minimum": 0, "maximum": 100 }
      }
    },

    "flags": {
      "type": "array",
      "maxItems": 6,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["kind", "label"],
        "properties": {
          "kind": {
            "enum": ["ok", "under", "over", "risk"],
            "description": "ok = clean; under/over = under/over-engineering smell; risk = wide blast radius / shared path."
          },
          "label": { "type": "string", "minLength": 1, "maxLength": 40 },
          "note":  { "type": "string", "maxLength": 2000 }
        }
      }
    },

    "files": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["path", "summary"],
        "properties": {
          "path":    { "$ref": "#/$defs/path" },
          "summary": { "$ref": "#/$defs/prose" },
          "hunks": {
            "type": "array",
            "items": {
              "allOf": [{ "$ref": "#/$defs/forbidDiffText" }],
              "type": "object",
              "additionalProperties": false,
              "required": ["id", "note"],
              "properties": {
                "id":   { "$ref": "#/$defs/hunkId" },
                "note": { "$ref": "#/$defs/prose" },
                "impacts": {
                  "type": "array",
                  "items": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["id", "target", "note"],
                    "properties": {
                      "id": {
                        "$ref": "#/$defs/impactId",
                        "description": "Unique across the whole document. onShowImpact(id) needs it to identify WHICH impact."
                      },
                      "target": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Free text. A repo-relative path is validated against the repo tree (AD-322, warn); prose like 'PnccdCamera + 3 subclasses' is allowed."
                      },
                      "note": { "$ref": "#/$defs/prose" }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },

    "graph": {
      "type": "object",
      "additionalProperties": false,
      "required": ["nodes", "rels"],
      "properties": {
        "nodes": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["id", "label", "group"],
            "not": { "anyOf": [{ "required": ["nx"] }, { "required": ["ny"] }] },
            "properties": {
              "id":    { "type": "string", "pattern": "^[a-zA-Z0-9_-]+$" },
              "label": { "type": "string", "minLength": 1, "maxLength": 40 },
              "group": { "enum": ["changed", "downstream", "uses", "tests", "docs"] },
              "path":  { "$ref": "#/$defs/path",
                         "description": "Optional. If present MUST be a file in skeleton.json (AD-331)." }
            }
          }
        },
        "rels": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["from", "to", "label"],
            "properties": {
              "from":   { "type": "string" },
              "to":     { "type": "string" },
              "label":  { "type": "string", "minLength": 1, "maxLength": 40 },
              "dashed": { "type": "boolean" }
            }
          }
        }
      }
    }
  }
}
```

JSON Schema catches *shape*. It cannot catch "`h3` does not exist in a 2-hunk file" or "this shape disagrees with
the computed one" — those are cross-document constraints, and they are §7's job.

---

## 4. `notes.jsonl` — the append-only event log

One JSON object per line, UTF-8, `\n`-terminated, **no trailing commas, no pretty-printing, no rewriting**.
This file holds the reviewer's words. It is the only thing in the bundle that cannot be regenerated from GitHub.

### 4.1 The O_APPEND rule — read this before writing any code

> **EVERY writer — including Claude Code — appends to `notes.jsonl` through the `ad notes` CLI, which does a
> single `O_APPEND` write followed by `fsync`. NO writer ever produces this file with a whole-file Write.**

Why this is not negotiable: **Claude Code's `Write` tool is a truncate-and-rewrite.** It has no append primitive
(`Edit` is read-modify-write, which is the same lost update with extra steps). If the agent "appends" a resolve
event by Writing the file, it writes back the bytes it read *at the start of its turn* — and any note the reviewer
saved through the UI in the meantime is **silently destroyed**. That is a lost update on the one datum in the
system that cannot be recovered from anywhere.

The escape hatch of `echo '{...}' >> notes.jsonl` is worse, not better: it drags the agent's own prose — which
contains quotes, backticks, `$`, newlines — through shell quoting.

So the rule has a precise shape:

- **Files channel** (`Write`) → `annotations.json`. A 20 KB document with one writer. Correct.
- **CLI verb** (`O_APPEND`) → `notes.jsonl`. A 200-byte event with two writers. Correct.

This is **not** a retreat from the files decision. Authoring a document is a Write; appending an event is an
atomic verb. `O_APPEND` on a local filesystem is atomic for writes under `PIPE_BUF`; the concurrency was measured
in the debate at 8 processes × 2400 appends with **0 lost and 0 torn** records — the SQLite rivals *dropped* the
reviewer's note (`database is locked`) in the same scenario.

Verbs (each one `O_APPEND` + `fsync`, each one exits non-zero on a bad anchor):

```
ad notes add     <ref>      --text <str> | --text-file <path>
ad notes delete  <note-id>
ad notes resolve <note-id>  --action acted|dismissed  --text <str> | --text-file <path>
```

`--text-file` exists so the agent's prose — full of quotes, backticks, `$` and newlines — **never crosses a
shell**. `echo '{...}' >> notes.jsonl` is not an acceptable substitute for this CLI; it re-imports the exact
shell-quoting hazard the architecture was chosen to avoid.

The three judges spelled this verb three different ways (`--acted`, `--action "<prose>"`, `--action-file`), which
would put the *enum* and the *prose* in the same flag. Settled here (§8 item 4): `--action` always carries the **enum**;
`--text` / `--text-file` always carry the **prose**, identically in `add` and `resolve`. One grammar, no overload.

The serve shim appends the reviewer's POSTed note the same way, and — critically — **validates the anchor against
`skeleton.json` before appending** (§7, `AD-2xx`). This is the one place the shim stops being a dumb byte-sink; it
must, or the architecture durably persists a note anchored to `h9` of a 5-hunk file: on disk, rendering nowhere,
findable by nothing.

Ordering: append + `fsync` + respond `200` **first**, rebuild `view.json` **after**. A malformed
`annotations.json` (the agent may be mid-Write) must never turn a note that is *already durable* into a 500 that
tells the reviewer their note failed.

### 4.2 Event shape

Common fields on every event:

| field | type | notes |
|---|---|---|
| `v` | int | `1` |
| `op` | enum | `add` \| `delete` \| `resolve` |
| `id` | string | event id — ULID or `evt_<ts>_<rand6>`. Unique per line. |
| `ts` | string | RFC 3339 UTC, e.g. `2026-07-12T09:20:11Z` |
| `actor` | enum | `reviewer` \| `agent` |

**`op: "add"`** — creates a note.

| field | type | notes |
|---|---|---|
| `note_id` | string | the note's stable identity; `delete`/`resolve` target this. Format `n-<6 hex>`, e.g. `n-7f3a91`. |
| `ref` | string | the typed Ref (§5). PR-, file-, or hunk-level. **The only anchor field.** |
| `text` | string | the reviewer's words, verbatim |
| `body_sha` | string \| null | **stamped by core at append time**, copied from the skeleton hunk. Null for PR-/file-level refs. This is the staleness witness (§6.3) — the human never types it. |
| `author` | string | optional display name |

**The anchor is the Ref and nothing else.** Earlier sketches carried `scope`, `pr`, `path` and `hunk` as separate
fields *alongside* `ref`. They are dropped: the Ref parses to all four (§5.3), and four redundant copies of one
anchor is four chances for them to disagree on disk with no way to say which is right. One anchor, one field, one
parser.

**`op: "delete"`** — a **tombstone**. The line is appended; the original `add` line is never removed.

| field | type | notes |
|---|---|---|
| `note_id` | string | target |

**`op: "resolve"`** — the agent's reply on the return leg.

| field | type | notes |
|---|---|---|
| `note_id` | string | target |
| `action` | enum | `acted` \| `dismissed` |
| `text` | string | what the agent did, or why it declined |

Example (real anchors from PR #23):

```jsonl
{"v":1,"op":"add","id":"evt_1752312011_a3f9c1","ts":"2026-07-12T09:20:11Z","actor":"reviewer","note_id":"n-7f3a91","ref":"psdata-23/src/psdata/index.py#h2","body_sha":"sha256:ade8e6b6f28dfc47","text":"What happens if the merged span exceeds max_bytes?","author":"cwang"}
{"v":1,"op":"add","id":"evt_1752312099_77bd02","ts":"2026-07-12T09:21:39Z","actor":"reviewer","note_id":"n-c410de","ref":"psdata-23/tests/test_perf01_coalesced_reads.py","body_sha":null,"text":"349 lines of new test — is any of it redundant with test_batch_us009?"}
{"v":1,"op":"resolve","id":"evt_1752315510_0be41a","ts":"2026-07-12T10:18:30Z","actor":"agent","note_id":"n-7f3a91","action":"acted","text":"Added a guard: the merged span is capped at max_bytes and falls back to per-dgram preads. See index.py#h2."}
{"v":1,"op":"delete","id":"evt_1752315600_ff01aa","ts":"2026-07-12T10:20:00Z","actor":"reviewer","note_id":"n-c410de"}
```

### 4.3 Fold rules → note status

`build_view` folds the log into note objects. **Read the file top to bottom, in line order. Line order is the only
ordering that counts** — `ts` is display metadata and may be skewed; never sort by it.

```
notes = {}                                  # note_id -> note
for each line, in file order:
    op == "add":
        if note_id already present  -> AD-503 (duplicate note id); keep the FIRST, ignore this line
        else notes[note_id] = { id, ref, text, author, created_at: ts,
                                body_sha, status: "open",
                                acted_at: null, acted_note: null, deleted: false }

    op == "delete":
        if note_id unknown -> AD-502 (dangling event); skip the line
        notes[note_id].deleted = true

    op == "resolve":
        if note_id unknown -> AD-502 (dangling event); skip the line
        notes[note_id].status     = "acted" if action == "acted" else "dismissed"
        notes[note_id].acted_at   = ts
        notes[note_id].acted_note = text
        # LAST resolve wins — a later resolve overwrites an earlier one

emit [ n for n in notes.values() if not n.deleted ]
```

- **`status ∈ {open, acted, dismissed}`** is a *derived* value. It is never stored, so it can never disagree with
  the log.
- `delete` **suppresses but does not erase**: the `add` line stays on disk forever. A deleted note is recoverable
  by reading the log; it is simply not rendered and not counted.
- `open` is the default and the actionable set: `ad notes list --open --fail-if-any` is the gate that makes an
  unattended "answer the notes" run fail loudly instead of no-op'ing.
- The UI's open-note badge and `ad notes list --open` are **the same predicate over the same fold** — one
  definition, two clients.

### 4.4 Compaction — the one sanctioned rewrite

The log grows forever: tombstones and resolves accumulate and `build_view` folds them on every read. At review
scale (tens of notes) this is free. If it ever isn't, **`ad notes compact <bundle>`** is the *only* thing in the
system permitted to rewrite `notes.jsonl`. It:

1. folds the log (§4.3),
2. re-emits one `add` per surviving note plus one `resolve` for each resolved note (dropping tombstoned notes and
   superseded resolves),
3. writes to a tmp file and `os.replace`s it into place,
4. refuses to run while `ad serve` is up (checks a `notes.lock` file it creates and removes).

It is a **human-invoked, offline maintenance verb**. The agent never calls it, the shim never calls it, and no
code path calls it implicitly. Everything else in the system appends.

### 4.5 The return leg is pre-joined

`ad notes list psdata-23 --open --for-agent` emits each open note **already joined to its code**: the `@@` header,
the exact diff lines it anchors to (sliced from `pr.diff` via `body_offset`), and the head-tree path. The agent
never re-parses a patch in its head.

**This is strictly conditional on anchor integrity.** Pre-joining a *drifted* anchor is worse than not
pre-joining — it hands the agent confidently wrong code with no diff to doubt. So `--for-agent` **joins on
`body_sha`, not on the positional id**, and refuses to emit a note whose `body_sha` no longer matches the
skeleton: that note is reported as `stale`, not silently re-pointed at whatever `h2` means today.

### 4.6 Verbs that read the log

```
ad notes list <bundle> [--open] [--for-agent] [--json] [--fail-if-any]
```

`--open` filters the fold to `status == "open"`. `--fail-if-any` exits non-zero when the filtered set is
non-empty — this is what makes an unattended "answer the reviewer's notes" run **fail loudly instead of silently
no-op'ing**. `--for-agent` adds the pre-join of §4.5.

---

## 5. The typed `Ref`

One anchor string. Formatted and parsed in exactly one place (`core/ids.py`). It is the identifier the tool uses
internally **and** the string the UI puts on the clipboard — so a ref copied out of the UI and pasted into a chat
is the same identifier, not a parallel notation.

### 5.1 Grammar

```
ref      := pr_id [ "/" path [ "#" hunk_id ] ]
pr_id    := repo "-" number          e.g. psdata-23
repo     := [a-z0-9][a-z0-9._-]*     (lowercase)
number   := [1-9][0-9]*
path     := repo-relative POSIX path; no leading "/", no ".." segment, no "#"
hunk_id  := "h" [1-9][0-9]*          e.g. h2
```

Three levels, matching the three places a note can hang:

| level | example | meaning |
|---|---|---|
| PR | `psdata-23` | the whole PR |
| file | `psdata-23/src/psdata/index.py` | one file |
| hunk | `psdata-23/src/psdata/index.py#h2` | one hunk |

### 5.2 It already matches what the UI emits — verified

`PR-Review.dc.html` builds the clipboard string at lines 461/465:

```js
const fileRefFull = `${sel.id}/${f.path}`;              // line 461
const hRefFull    = `${sel.id}/${f.path}#${h.id}`;      // line 465
…
onCopyRef: () => this.copyRef(hRefFull)                 // line 474 → copyRef at line 401
```

`copyRef` (line 401) writes exactly that string to `navigator.clipboard`. With `sel.id = "psdata-23"`,
`f.path = "src/psdata/index.py"`, `h.id = "h2"`, the clipboard receives:

```
psdata-23/src/psdata/index.py#h2
```

**This document adopts that string unchanged.** No transformation, no normalization, no prefix. The UI's short
display label (`index.py#h2`, from `hRefShort` at line 466) is **display only** and is never persisted or parsed —
it is ambiguous across two files with the same basename.

### 5.3 Parse rules

```
parse(s):
  1. reject if s contains "\n", a leading "/", or a ".." path segment      -> AD-201
  2. split off the hunk: at the LAST "#". Left = locator, right = hunk_id.
     (Paths containing "#" are rejected at ingest, AD-101, so the last "#" is unambiguous.)
  3. split the locator at the FIRST "/". Left = pr_id, right = path (may be empty).
  4. split pr_id at the RIGHTMOST "-" that is followed by digits only.
     Left = repo, right = number.  ("psdata-23" -> repo=psdata, number=23)
  5. hunk_id without a path is invalid                                     -> AD-201
```

`format(pr_id, path=None, hunk_id=None)` is the exact inverse and is the **only** place a Ref string is built.
Round-trip is total: `parse(format(x)) == x` for every valid `x`.

---

## 6. Hunk identity and staleness

### 6.1 Identity

**Hunk ids are per-file `h1..hN`, assigned in diff order** — the order the `@@` lines appear for that file in
`pr.diff`. They are positional, and that is fine *within* an ingest, because core mints them and the agent only
ever copies them.

Across ingests, position is not identity. The content hash is:

```python
def body_sha(o: int, n: int, body: str) -> str:
    # body = the hunk's lines joined with "\n", each line keeping its
    #        leading prefix char (" ", "+", "-", "\"), trailing blank lines stripped.
    #        The "@@" header line is NOT part of the body.
    payload = f"{o}\n{n}\n{body}\n"
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
```

**The preimage is the hunk BODY plus the `o`/`n` start lines. The `@@` header line is NOT hashed.**

### 6.2 Why the header must not be hashed — the evidence

I compared the two diffs of PR #23 that this tool can ingest:

- `gh pr diff 23 --repo carbonscott/psdata` (GitHub's renderer)
- the portfolio's copy at
  `/home/exedev/projects/min-lcls2/pr-review-2026-07-12/psdata/PR-23-fix-perf-01-actually-coalesce-the/pr.diff`
  (local `git diff`) — **read-only, never written**

Both are **627 lines**. They differ on **exactly 5 lines, and all 5 are `@@` headers.**

**Bodies: byte-identical.** Strip the `@@` lines and the two files hash the same:
`md5(non-@@ lines) = fc9a8116f1a49d4b2d657d501d77a868` for both. All 9 `body_sha` values match across the two
sources — `sha256:960f8ab70c70b705`, `45bff103b8e0c8a4`, `ade8e6b6f28dfc47`, `7c23a7619960297c`,
`72789d186561c416`, `be642df01425367b`, `415ba6d50bb6eb33`, `d148cc7ccbb133e8`, `75bcbfc6f804dcf2` — 9/9.

**Headers: 5 of 9 differ, and only in the trailing context label.** The `-o,+n` ranges are identical in every
case; the divergence is entirely in git's `xfuncname` guess:

| ref | `gh pr diff` | portfolio `pr.diff` |
|---|---|---|
| `psdata-23/src/psdata/index.py#h1` | `@@ -952,6 +952,72 @@ def _assemble_stream_dgram(self, stream, chunk_path, offset, size, raw, ts,` | `@@ -952,6 +952,72 @@ class RunIndex:` |
| `psdata-23/src/psdata/index.py#h2` | `@@ -1081,11 +1147,41 @@ def read_events(self, ks, *, max_bytes=DEFAULT_READ_MEM_LIMIT):` | `@@ -1081,11 +1147,41 @@ class RunIndex:` |
| `psdata-23/tests/test_batch_us009.py#h1` | `@@ -18,9 +18,11 @@` | `@@ -18,9 +18,11 @@ path:` |
| `psdata-23/tests/test_batch_us009.py#h4` | `@@ -274,11 +278,61 @@ def spy_open(path, *a, **kw):` | `@@ -274,11 +278,61 @@ def test_batch_coalesces_pread_no_scan():` |
| `psdata-23/tests/test_batch_us009.py#h5` | `@@ -287,16 +341,10 @@ def spy_open(path, *a, **kw):` | `@@ -287,16 +341,10 @@ def test_batch_coalesces_pread_no_scan():` |

The other 4 headers (`run_tests.sh#h1`, `test_batch_us009.py#h2`, `#h3`, `test_perf01_coalesced_reads.py#h1`) are
identical. Total byte difference between the two files: **78 bytes, all inside `@@` labels.**

**The consequence, measured:** hashing `sha1(header + body)[:8]` — the scheme the winning proposal originally
shipped — marks **5 of 9 hunks falsely STALE** merely by changing which command produced the diff. Every reviewer
note on `index.py#h1`, `index.py#h2`, and three hunks of `test_batch_us009.py` would be flagged as drifted while
the code under them had not changed by one byte. The staleness detector would fire on its own ingest adapter.

Hashing body + `o`/`n` gives **0 of 9 false positives** across the same two sources. The `@@` context label is a
`xfuncname` artifact of the renderer, not content. It is carried in `skeleton.json` for display and is never
hashed.

### 6.3 Staleness

Re-ingest (`ad ingest --refresh`) recomputes `skeleton.json` from a fresh `pr.diff` and mints a new
`skeleton_sha`. Nothing else is touched — `annotations.json` and `notes.jsonl` are left exactly as they are.
Drift then shows up in two independent places:

1. **Annotations.** `annotations.json.skeleton_sha != skeleton.json.skeleton_sha` → the whole document was written
   against a different diff (`AD-401`, warning) and every anchor in it is re-checked from scratch by `AD-30x`.
2. **Notes.** Each `add` event carries the `body_sha` core stamped at append time. On re-ingest, for each note
   whose ref is hunk-level: look up the hunk *by id* in the new skeleton and compare `body_sha`.
   - hunk id gone (file now has fewer hunks) → `AD-402`, **stale**
   - hunk id present, `body_sha` differs → `AD-403`, **stale**
   - `body_sha` matches → **fresh**

A force-push that reorders hunks and renumbers `h2` → `h3` silently re-anchors a positional note to *different
code*. The `body_sha` comparison is the only thing in the system that catches it. `ad validate` reports the count
as **`N stale hunks`**, and `ad notes list --for-agent` **refuses to pre-join a stale note** (§4.5) rather than
hand the agent code that is confidently wrong.

### 6.4 Body normalization (canonicalization for hashing)

To make `body_sha` reproducible across renderers:

- Keep each body line's **leading prefix character** verbatim: `" "` context, `"+"` add, `"-"` del, `"\"` for the
  `\ No newline at end of file` marker. (PR #23 has none of the last.)
- **A bare empty line in a diff body is an empty context line** — some renderers emit `""` where others emit `" "`.
  Normalize a body line that is exactly `""` to `" "` before hashing. (PR #23 contains zero such lines, so this
  rule is inert here, but it is a latent cross-renderer hazard and the client's own `parseHunk`
  (`PR-Review.dc.html:353`) already trims leading/trailing blank body lines — which would shift line numbers. Core
  must therefore emit bodies already normalized and must never rely on client-side trimming.)
- Strip trailing blank lines from the body before hashing.
- Do **not** strip or normalize anything else — not whitespace, not tabs, not CRLF. A whitespace-only change *is*
  a change.

---

## 7. `ad validate` — every check, every message

This is the payback for the one weakness the architecture conceded. As the judges put it: filesystem-native trades
**write-time impossibility for read-time detectability** — SQLite's `FOREIGN KEY(hunk_id) REFERENCES hunk(id)`
makes a hallucinated anchor structurally impossible; plain files make it merely *detectable*. So detection must be
total, and it must be a **gate**, not a report.

**Exit codes.** `0` = clean. `1` = at least one `ERROR`. `2` = the bundle is unreadable/malformed at a level that
stopped the scan. Warnings alone do not fail. `ad build` and `ad serve` **refuse to run** if `ad validate` would
exit non-zero.

**Where it runs.** Not just on demand:
- `ad annotate apply --from <json>` runs the full §7.3 set and is **all-or-nothing** — a document with one bad
  anchor is rejected in its entirety, leaving no half-annotated bundle behind.
- The serve shim runs §7.4 on **every** POSTed note before it appends. This is the one place the shim is not a
  dumb byte-sink.
- `ad notes add|resolve|delete` run §7.4 before appending.

### 7.1 Bundle integrity (`AD-1xx`)

| code | check | message |
|---|---|---|
| `AD-101` | every file in `pr.diff` has a `#`-free, `..`-free, non-absolute path | `ERROR AD-101: path '<path>' cannot be anchored (contains '#', '..' or a leading '/')` |
| `AD-102` | required files present | `ERROR AD-102: bundle psdata-23 is missing <file>` |
| `AD-103` | `bundle.json` / `pr.json` / `pr.diff` parse | `ERROR AD-103: <file> is not readable: <reason>` |
| `AD-104` | `skeleton.json` is current w.r.t. `pr.diff` | `ERROR AD-104: skeleton.json is stale — pr.diff changed since it was minted; run 'ad ingest --refresh'` |
| `AD-105` | `bundle.json.pr_id` == directory name | `ERROR AD-105: bundle.json declares pr_id '<a>' but the directory is '<b>'` |
| `AD-106` | `intent.md` is byte-equal to `pr.json.body` | `ERROR AD-106: intent.md does not match the PR body — intent is VERBATIM and must never be summarized; run 'ad ingest --refresh'` |

### 7.2 Document well-formedness (`AD-2xx`)

| code | check | message |
|---|---|---|
| `AD-201` | Ref parses (§5.3) | `ERROR AD-201: '<ref>' is not a valid ref (expected <pr>/<path>[#hN])` |
| `AD-202` | `annotations.json` is valid JSON | `ERROR AD-202: annotations.json is not valid JSON: <reason> (line <n>)` |
| `AD-203` | `annotations.json` validates against §3.3 | `ERROR AD-203: annotations.json <json-pointer>: <schema message>` |
| `AD-204` | `notes.jsonl` line is valid JSON | `ERROR AD-204: notes.jsonl line <n> is not valid JSON — the log is append-only and must never be rewritten` |
| `AD-205` | `notes.jsonl` line has a known `op` | `ERROR AD-205: notes.jsonl line <n>: unknown op '<op>' (expected add, delete or resolve)` |
| `AD-206` | `annotations.json.pr_id` == bundle id | `ERROR AD-206: annotations.json declares pr_id '<a>' but this bundle is '<b>'` |

### 7.3 Referential integrity — the foreign keys the filesystem does not enforce (`AD-3xx`)

**This is the set that catches the exact bug the sample data ships with.**

| code | check | message |
|---|---|---|
| `AD-301` | every annotated `path` exists in `skeleton.json` | `ERROR AD-301: no such file in psdata-23 — did you mean src/psdata/index.py?` |
| `AD-302` | every annotated hunk `id` exists in that file | `ERROR AD-302: no such hunk h9 in src/psdata/index.py (has h1..h2) — did you mean h2?` |
| `AD-303` | no duplicate `path` in `files[]` | `ERROR AD-303: src/psdata/index.py is annotated twice` |
| `AD-304` | no duplicate hunk `id` within a file | `ERROR AD-304: src/psdata/index.py#h2 is annotated twice` |
| `AD-310` | forbidden fact fields absent (`title`, `intent`, `stats`, `state`, `author`, `head_sha`) | `ERROR AD-310: annotations.json must not carry '<field>' — it is a fact, owned by skeleton.json` |
| `AD-311` | **agent-supplied `shape` == computed `shape`** | `ERROR AD-311: shape disagrees with the computed value — authored {src:78,tests:22,docs:0,bench:0}, computed {src:19,tests:81,docs:0,bench:0}. shape is COMPUTED; remove it.` |
| `AD-312` | forbidden diff text absent (`body`, `header`, `o`, `n`, `lines`, `diff`, `patch`) | `ERROR AD-312: src/psdata/index.py#h2 carries '<field>' — diff text lives in pr.diff and must never be transcribed into annotations.json` |
| `AD-320` | `impact.id` unique across the document | `ERROR AD-320: impact id 'i1' is used twice — onShowImpact cannot disambiguate it` |
| `AD-321` | `impact.id` matches `^i[1-9][0-9]*$` | `ERROR AD-321: '<id>' is not a valid impact id (expected i1, i2, …)` |
| `AD-322` | `impact.target`, if path-shaped, exists in the head tree | `WARN AD-322: impact target 'pscalib/loader.py' is not a file in this repo at 7fa833c` |
| `AD-330` | graph nodes carry no `nx`/`ny` | `ERROR AD-330: graph node '<id>' carries layout coords — nx/ny are COMPUTED by core; author 'group' instead` |
| `AD-331` | `node.path`, if present, is a skeleton file | `ERROR AD-331: graph node '<id>' points at 'src/psdata/reader.py', which this PR does not touch` |
| `AD-332` | every `rel.from`/`rel.to` resolves to a node id | `ERROR AD-332: rel '<from>' → '<to>': no node with id '<to>'` |
| `AD-340` | every note `ref`'s `pr_id` == bundle id | `ERROR AD-340: notes.jsonl line <n>: ref '<ref>' belongs to another PR` |
| `AD-341` | every note `ref`'s path exists in `skeleton.json` | `ERROR AD-341: notes.jsonl line <n>: no such file in psdata-23 — did you mean src/psdata/index.py?` |
| `AD-342` | every note `ref`'s hunk id exists | `ERROR AD-342: notes.jsonl line <n>: no such hunk h9 in src/psdata/index.py (has h1..h2) — did you mean h2?` |

`AD-301`/`AD-302`/`AD-341`/`AD-342` compute the did-you-mean by nearest match (`difflib.get_close_matches` over the
skeleton's real paths; for hunks, clamp to the file's actual `h1..hN` range). **`AD-301` and `AD-331` are exactly
what the sample schema would trip on** — it annotates `src/psdata/reader.py` and `src/psdata/const.py`, and PR #23
touches neither.

### 7.4 Note-anchor gate — runs on the write path, before the append (`AD-4xx` / staleness)

| code | check | message |
|---|---|---|
| `AD-401` | `annotations.json.skeleton_sha` == current | `WARN AD-401: annotations were authored against skeleton sha256:<old> but the bundle is now sha256:<new> — re-run 'ad annotate'` |
| `AD-402` | note's hunk still exists | `WARN AD-402: note <note_id> anchors to src/psdata/index.py#h3, which no longer exists (file now has h1..h2) — STALE` |
| `AD-403` | note's `body_sha` still matches | `WARN AD-403: note <note_id> anchors to src/psdata/index.py#h2, whose content changed since the note was written — STALE` |
| — | summary line | `<N> stale hunks` |
| `AD-501` | `note_id` referenced by `resolve`/`delete` exists | `ERROR AD-501: notes.jsonl line <n>: resolve targets unknown note '<note_id>'` |
| `AD-502` | dangling event (fold-time) | `WARN AD-502: notes.jsonl line <n>: event targets unknown note '<note_id>' — skipped` |
| `AD-503` | duplicate `note_id` on two `add` events | `ERROR AD-503: notes.jsonl line <n>: note id '<note_id>' was already created on line <m>` |
| `AD-504` | `resolve.action` is in the enum | `ERROR AD-504: notes.jsonl line <n>: action '<a>' is not one of acted, dismissed` |

`AD-402`/`AD-403` are **warnings, not errors**: a stale note is *real data about real code that really changed*.
It must never be deleted, never be silently re-anchored, and never block a build. It is surfaced, marked `STALE`
in the UI, and withheld from `--for-agent` pre-joining.

### 7.5 Coverage — the silent-no-op gate

Separate verb, same fold:

```
$ ad coverage psdata-23 --fail-under 100
{files: 4/4, hunks: 9/9, impacts: 3, missing: []}
```

Exits non-zero below the threshold, naming what is missing (`missing: ["tests/test_batch_us009.py#h4"]`). Without
this, an annotate run that wrote nothing looks exactly like an annotate run that succeeded. Paired with
`ad notes list --open --fail-if-any` on the return leg, so an unattended round trip **cannot** silently no-op.

### 7.6 Worked example — the rules run against the mock

The proof that this pays back the conceded weakness. Feeding `annotation-schema.sample.json` — the reference
data the project ships with — through the §7 checks against the real `skeleton.json` for PR #23:

```
$ ad validate psdata-23 --from reference/annotation-schema.sample.json

ERROR AD-301: no such file in psdata-23 — did you mean src/psdata/index.py?
ERROR AD-301: no such file in psdata-23 — did you mean src/psdata/index.py?
ERROR AD-311: shape disagrees with the computed value — authored {"src":78,"tests":22,"docs":0,"bench":0},
              computed {"src":19,"tests":81,"docs":0,"bench":0}. shape is COMPUTED; remove it.
ERROR AD-312: src/psdata/reader.py#h1 carries 'body' — diff text lives in pr.diff and must never be
              transcribed into annotations.json
ERROR AD-312: src/psdata/reader.py#h1 carries 'header' — …
ERROR AD-312: src/psdata/reader.py#h1 carries 'o' — …
ERROR AD-312: src/psdata/reader.py#h1 carries 'n' — …
ERROR AD-321: impact has no id — onShowImpact cannot disambiguate it

8 errors, exit 1
```

Two hallucinated files (`reader.py`, `const.py` — neither in the PR), an inverted `shape`, four transcribed diff
fields, and an unidentifiable impact. **Every defect in the reference data is caught, by name, with a
did-you-mean.** SQLite would have made these writes impossible; plain files make them *loud*. That is the whole
trade, and this is the receipt.

A clean bundle prints instead:

```
psdata-23 · 4 files · 9 hunks · 3 flags · 5 impacts · 0 stale hunks · 0 schema errors
```

---

## 8. Deviations from the debate, recorded

Three points where the judges conflicted or were silent. Resolved here, on the record.

1. **Hash preimage.** Judge 2's graft endorsed `sha1(header+body)[:8]` verbatim; Judges 1 and 3 said the header
   must not be hashed, each with a receipt. **Resolved for body + `o`/`n`** (2–1, and the dissent is empirically
   right): §6.2 measures `sha1(header+body)` producing **5 of 9 false stale hunks** on this very PR. Judge 2's
   *contract* is kept intact — a per-hunk content hash, `ad validate` reporting `N stale hunks`, force-push
   renumbering detected. Only the preimage changes. Width is `sha256[:16]` rather than `sha1[:8]`: 64 bits of
   collision resistance for a field that gates whether a reviewer's note is shown against the right code.

2. **`notes.jsonl` writer count.** Judge 1 required three single-writer files (adding `resolutions.json`); Judges
   2 and 3 allowed two `O_APPEND` appenders on one log. **Resolved for two appenders, no `resolutions.json`**
   (2–1, backed by the 8 × 2400-append experiment: 0 lost, 0 torn). Judge 1's actual concern — *the agent's `Write`
   tool must never touch `notes.jsonl`* — is honored absolutely and is the whole of §4.1. A fourth file would add
   a fold and a failure mode to solve a problem that `O_APPEND` already solves.

3. **Impact ids.** Judge-silent: all three required "stable impact ids" in the core payload; none specified a
   format, and `onShowImpact` is named once in the whole debate and never grafted. **Defined here** as `i1..iN` in
   document order, unique per document, agent-authored, validated by `AD-320`/`AD-321`. The winning proposal's own
   `<hunk_id>:<index>` sketch (`h3:0`) is rejected — hunk ids are unique only per *file*, so it collides across
   files on precisely the identifier `onShowImpact` exists to disambiguate (§3.1 rule 4).

4. **`ad notes resolve` flag naming.** The judges spelled it `--acted` (B), `--action "<prose>"` (lens 1) and
   `--action-file` (lens 0) — two of which put the enum and the prose in the same flag. **Settled** (§4.1):
   `--action` carries only the enum `acted|dismissed`; `--text` / `--text-file` carry the prose, with the same
   spelling in `add` and `resolve`.

5. **Folded status enum.** B and lens 2 say `{open, acted, dismissed}`; C's MCP proposal said `answered`.
   **Settled for `{open, acted, dismissed}`** (2–1, and it is the enum the UI badge and `ad notes list --open`
   already share). `answered` is not a status: it conflates "I did it" with "I declined, and here's why" — which
   is the one distinction the reviewer actually needs on the return leg.

6. **Note anchor fields.** The proposal's JSONL line carried `scope`, `pr`, `path`, `hunk` **and** `ref`.
   **Settled for `ref` alone** (§4.2): it parses to all four, and redundant anchor copies on an append-only log
   are unresolvable once they disagree.
