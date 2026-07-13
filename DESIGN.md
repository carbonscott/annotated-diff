# annotated-diff — DESIGN

A front-end-agnostic tool that turns **one PR** into an **annotated diff** — the annotations authored by Claude
Code — and carries **the reviewer's notes back to Claude Code**. The web UI implements the Claude Design component
`PR Review.dc.html`.

This document settles four decisions. Each was argued end-to-end by three rival architectures, cross-attacked, and
ruled on by a three-judge panel (`reference/debate/{proposals,attacks,verdicts}.json`). The verdict was **unanimous,
3-0**, for the filesystem-native architecture: conformance 8.5, ergonomics 8.4, failure-modes 8.0.

| decision | verdict (one line) |
| --- | --- |
| [(a) Ingestion unit](#decision-a-ingestion) | **One PR, frozen to disk by `ad ingest` via `gh`** into a self-contained bundle. The portfolio directory is a *derived, window-scoped, read-only vimdiff cache with no hunk identity* — it is a fixture, not the input. |
| [(b) Storage substrate](#decision-b-storage) | **Plain files, split by writer**: `annotations.json` (agent, whole-file) + `notes.jsonl` (append-only event log). No database. |
| [(c) Core/client boundary](#decision-c-boundary) | **One pure function** — `annotated_diff.view.build_view(bundle_dirs) -> dict`. It is the only thing in the system that knows what a diff is. Clients own pixels and keystrokes, nothing else. |
| [(d) Claude Code channel](#decision-d-channel) | **Files.** The agent Reads a core-minted `skeleton.json` worksheet and Writes `annotations.json` with its native tools. CLI is retained for small atomic verbs; MCP is rejected outright. |

---

<a id="decision-a-ingestion"></a>
## (a) The input unit is a single PR

**Verdict.** `ad ingest --repo carbonscott/psdata --pr 23` shells out to `gh` **once, at build time**, and freezes
one PR into a self-contained bundle:

```
bundles/psdata-23/
  bundle.json      provenance: headRefOid, mergeCommit, diff_source, fetched_at   [core]
  pr.diff          the PR's diff, byte-exact as `gh pr diff` returns it           [core]
  intent.md        the PR body, VERBATIM — never summarized                       [core]
  skeleton.json    core-minted hunk ids: the worksheet handed TO the agent        [core]
  annotations.json the agent's judgments, keyed to those ids                      [agent]
  notes.jsonl      the reviewer's notes + the agent's resolutions, append-only    [reviewer + agent]
```

Ingest touches the network; **the running app never does**. That is the same distinction as `git fetch` versus
`git log`, and it is the one the guardrail draws.

**Rationale.** Everything an annotation attaches to — hunk ids, file paths, intent, diff bytes — is per-PR. Nothing
is per-window except the left rail's card list, which is *a list of PRs*. Making the bundle the unit buys provenance
(a head SHA to detect staleness against), writability (annotations live next to the diff they annotate; archiving a
review is `cp -r` of one directory), and independence (reviewing #23 never requires the other 58 PRs to exist).

**Reconciling the `prs` array.** The design component's data contract (`reference/annotation-schema.sample.json`) is
window-scoped: `{window, prs: [...]}`. That array is a **rendering envelope, not a storage unit**. `build_view` composes
N bundles into `prs: [...]` *at read time*; one bundle renders as an array of one, and the component never learns
which happened. The PR is the write unit; the window is the read unit.

**Rejected — the pr-review portfolio directory as the input.** (`/home/exedev/projects/min-lcls2/pr-review-2026-07-12/`)

1. **Wrong decomposition.** Its payload is `old/` + `new/` whole-file snapshots plus `pairs.txt` — a
   two-files-at-a-time shape engineered for vimdiff, which diffs exactly two files at a time. An annotated diff needs
   **hunks**. The only usable artifact in it is `pr.diff`, which is a copy of what `gh pr diff` returns anyway.
2. **No hunk identity, no head SHA.** There is nothing durable for a note to anchor to, and nothing to detect a
   force-push against. Anchoring is the whole problem; the portfolio does not have the primitives for it.
3. **Its metadata is prose.** `README.md` carries the file table and the verbatim intent, and *zero* hunk structure,
   per-file summaries, flags, or cross-file impacts — none of the things the annotation document exists to hold.
4. **It is read-only by guardrail.** Annotations and notes must be written beside their PR, so a portfolio-as-input
   design immediately needs a shadow write-directory keyed by path — i.e. the bundle, badly.
5. **Its unit is a 59-PR window across 6 repos.** Adopting it adopts the coupling this tool exists to break.

It survives as a **read-only offline adapter** (`ingest/portfolio.py`: read `pr.diff` and the `## Intent` section of
`README.md`; never write there). That adapter is not a hedge — it is what *proves* the ingestion port is clean, since
the same core must produce the same skeleton from either source. See [staleness](#hunk-identity) for the one real
difference between the two sources, which we measured.

**Rejected — clone-and-`git diff`.** Requires a clone of every repo and re-derives what `gh pr diff` hands us, and
the base-SHA rules (merge-base vs. first-parent) are subtle enough to be worth not re-implementing.

---

<a id="decision-b-storage"></a>
## (b) Storage: plain files, split by writer

**Verdict.** Two authored files, one derived:

- **`annotations.json`** — agent-authored, whole-file rewrite, **exactly one writer**. Contains **no diff bodies**:
  only judgments, keyed to hunk ids. The agent never transcribes 30KB of escaped diff text into JSON.
- **`notes.jsonl`** — an **append-only event log** (`add` / `delete` / `resolve`), folded at read time into note
  status `{open, acted, dismissed}`. Every writer — *including Claude Code* — appends through a small CLI verb doing
  a single `O_APPEND` write. **Claude Code must never touch this file with its `Write` tool**, because `Write` is a
  whole-file truncate, and this file holds the one irreplaceable datum in the system: what the human said.
- **`view.json`** — derived, disposable, written `tmp` + `os.replace()` (POSIX-atomic, so a reader never sees a
  half-written file).

Single-writer-per-file is precisely what buys the right to have no database: the two authored files never touch the
same bytes, so there is no lost update to prevent and no transaction to buy.

**Rejected — SQLite.** Three reasons, the third measured:

1. **It kills the static read path.** A browser cannot read a `.sqlite` without shipping ~1.5MB of `sql.js` WASM —
   and even then it operates on an in-memory copy and *cannot write back*. SQLite therefore forces a real application
   server to exist before anything can be read at all.
2. **It is a worse interface for the agent, and for the human.** Claude Code's leverage is Read/Grep/Edit over text.
   And the one artifact a human most wants to `git diff` before trusting an LLM's judgments becomes an opaque binary
   blob.
3. **It fails at the very thing it was chosen for.** A judge ran the two-writer scenario on this box: SQLite's
   WAL + `BEGIN IMMEDIATE` + `busy_timeout` path **dropped the reviewer's note** (`database is locked`) under exactly
   the contention it exists to survive. Append-only JSONL lost **0 of 2400** concurrent appends. The rival's own
   design conceded this from the other side: its busy-write path answers with a **503 and a retry hint**, which means
   discarding a human's prose at the moment two writers meet.

**Rejected — one big JSON document.** Whole-file rewrite by two writers is the lost-update bug, written down.

**Rejected — `localStorage`.** This is what the source component actually does today (key `prr-comments-v1`,
`PR-Review.dc.html:320`). A note that lives only in a browser profile is not durable, is invisible to Claude Code, and
is one cache-clear from gone. The round trip is the project; localStorage is the absence of one.

---

<a id="decision-c-boundary"></a>
## (c) Core/client boundary: one pure function

**Verdict.**

```python
annotated_diff.view.build_view(bundle_dirs: list[Path]) -> dict
```

is the entire boundary. It emits the sample-schema window document **plus a semantic presentation model**: typed lines
`{kind, oldN, newN, text}`, **both** `unified[]` and row-paired `splitRows[{old|null, new|null}]`, stable hunk and
impact ids, copy-refs, note keys folded from the event log, and graph node/edge geometry — **and never a color.**

Two clients consume that one call:

- `clients/cli/show.py` — `from annotated_diff.view import build_view`. Prints the annotated diff as text. Works with
  the server deleted: no daemon, no port, no socket.
- `clients/web/app.js` — eats the serialized output of the same function (`view.json`).

The core is the **only diff parser in the system**. Clients own pixels and keystrokes; they contain no `@@` parsing,
no sign-sniffing, no line arithmetic, and no annotation logic. Enforced mechanically, in both directions, by two greps
in the test suite: no `@@`/sign-sniffing/line-arithmetic under `clients/`, and no `oklch(` under `src/`.

**Rejected — HTTP as the boundary.** It turns the text client into a `urllib` caller against a daemon that must
already be running, so printing a character in CI or a fresh shell becomes `ConnectionRefused`. (The rival that
proposed it went further and *forbade* its CLI client from importing the core — shipping a test to enforce the
prohibition — which makes the required proof "the import lines showing both clients depend on the same core module"
impossible to print at all.)

**Rejected — raw `annotations.json` + `pr.diff` as the boundary.** That ships a unified-diff parser in JavaScript
**and** in Python, and the split-alignment defect below then has to be fixed twice, identically, in two languages.

---

<a id="decision-d-channel"></a>
## (d) Claude Code reads and writes through FILES

**Verdict.** Claude Code Reads `pr.diff`, `intent.md`, `skeleton.json` and `notes.jsonl`, and Writes
`annotations.json`, using its **native tools**. `skeleton.json` is a core-generated worksheet: it hands the agent the
stable hunk ids so it never has to guess one. Authoring is native, resumable after an interruption, `git diff`-able,
needs zero config and zero approval prompt, and works headless from any cwd in any session.

The **`ad` CLI is retained — but as the derive/validate/mutate-log surface, never as the authoring channel**:
`ad ingest`, `ad validate`, `ad coverage --fail-under`, `ad notes list --for-agent`, `ad notes resolve`, `ad show`,
`ad build`, `ad serve`. Small payloads in, structured output out, real exit codes.

**Rejected — the CLI as the write channel.** Pushing a 20-30KB authored document through argv/stdin means either
shell-quoting prose full of backticks and `$` — and PR #23's real body contains `` `_COALESCE_MAX_GAP = 64 KiB` ``, so
a single backtick corrupts the review — or writing a temp file and passing its path, at which point files already won
and the CLI is files-with-extra-steps. It also forfeits incremental, resumable authoring.

**Rejected — MCP.** It lost hardest, on facts a judge went and checked rather than asserted:

- `uv pip install mcp` pulls **29 packages**, including four compiled extension wheels, `starlette`, `uvicorn`, and
  **`httpx` — an HTTP client** — into the runtime venv of an app whose defining guardrail is *zero network calls*.
- Its worst failure mode is a **silent no-op**: a `.mcp.json` in the wrong directory, or a forgotten
  `--allowedTools`, yields "a plausible-looking turn that wrote nothing" — the worst possible property for the single
  loop this project is graded on.
- It **inverts bundle-as-truth**: once writes go through a server process, `git diff` stops telling you what the agent
  claimed.
- Its consumption leg is a tool call, not a command — so even its own round-trip demo has to print the CLI it declared
  the loser.

The agent is already standing in the directory. Give it the files.

---

<a id="conceded-weakness"></a>
## The one thing we give up — and how we pay it back

All three judges, independently, named the **same** cost of the winning architecture, so it goes in the design rather
than in a footnote:

> The bundle gives up **write-time referential integrity**. A database's
> `FOREIGN KEY(hunk_id) REFERENCES hunk(id)` makes it *structurally impossible* to anchor an annotation or a note to a
> file or hunk the PR does not contain. Files catch that later, out-of-band, when validation runs — a gate that can be
> skipped.

This is not hypothetical. **The design component's own sample data commits exactly this error**: it annotates
`src/psdata/reader.py` and `src/psdata/const.py`, and **neither file exists in PR #23** (which touches `run_tests.sh`,
`src/psdata/index.py`, `tests/test_batch_us009.py`, `tests/test_perf01_coalesced_reads.py`). An architecture whose
reference data ships with the bug it is vulnerable to must pay the trade-off back explicitly:

1. **Every write path validates its anchor against `skeleton.json` — including the note-save path.** The note endpoint
   is *not* a dumb byte-sink. It resolves `(pr, path, hunk)` before appending, and rejects with a did-you-mean:
   `no such hunk h9 in src/psdata/index.py (has h1..h2) — did you mean h2?` Otherwise a note reaches disk (round trip
   "closed"!) and then renders nowhere and is findable by nothing.
2. **`ad annotate apply --from <json>` is a single, validating, all-or-nothing gate** — no half-annotated document.
3. **Computed facts are never trusted from the agent.** `shape` is computed by core; an agent-supplied `shape` that
   disagrees is an error. (Receipt: the sample claims `src 78 / tests 22`; PR #23 is actually **tests 81 / src 19** —
   inverted.)
4. **A run that silently wrote nothing exits non-zero**: `ad coverage --fail-under 100`.

Running these rules against the component's own sample data produces **8 errors, exit 1** — it catches both
hallucinated files (with a did-you-mean), the inverted shape, the transcribed diff fields, and the id-less impact. The
full rule list and its error strings are in [`reference/SCHEMA.md`](reference/SCHEMA.md) §7.

<a id="hunk-identity"></a>
## Hunk identity and staleness

Hunk ids are per-file `h1..hN` in diff order. The content hash covers the **hunk body plus the `o`/`n` start lines —
never the `@@` header.**

Measured, not assumed: `gh pr diff 23` and the portfolio's `pr.diff` for the same PR are both 627 lines and differ on
**exactly 5 lines, all of them `@@` headers**, purely in the trailing git `xfuncname` context label (`@@ -952,6 +952,72
@@ class RunIndex:` vs. `@@ -952,6 +952,72 @@ def _assemble_stream_dgram(...)`). Strip the headers and both hash to the
same `md5`. So hashing `header+body` would falsely mark **5 of 9 hunks stale** merely by switching ingest adapter;
hashing body + `o`/`n` gives **0 of 9** false positives. The header is carried for display and never hashed.

---

<a id="defects"></a>
## The source component's three known defects

Full evidence in [`reference/UI-SPEC.md`](reference/UI-SPEC.md). All three are **fixed**, not declined. Each fix lands in
the *client* as presentation work, or in the *core* as structure — never as diff logic in a client.

<a id="defect-graph"></a>
### Defect 1 — the never-rendered graph nodes (`nx`/`ny`/`group` are dead) → **FIXED**

**Diagnosis (confirmed, and it is not what it looks like).** `gnodes` (`PR-Review.dc.html:496-500`) and `gedges`
(`:501-504`) *are* computed, and *are* packed into the view model at `:561` — and then **nothing binds them**. A grep of
the template half for `graph.|gnodes|gedges|cx|cy` returns exactly one hit: `:245`, `<sc-for list="{{ graph.rels }}">`,
which renders a *text list*. And `grep -cE '<svg|<circle|<line\b|<rect|<path\b|viewBox'` over all 803 lines returns
**0**.

So this is a **missing renderer, not missing coordinates**. `nx`/`ny`/`group`, the `W=288/H=214` canvas (`:491`) and the
`gfill`/`gstroke` maps (`:492-493`) are all dead code. A Python layout module would fix nothing — it would compute
coordinates that are already being computed and still drawn by no one.

**Fix.** Core emits node/edge geometry (positions, radii, endpoints — **no colors**); the web client gains an SVG
renderer that consumes it. Consuming core-supplied geometry is pure presentation, so this is legitimate client work and
does not breach [(c)](#decision-c-boundary). No schema change.

<a id="defect-split"></a>
### Defect 2 — the unaligned split view → **FIXED**

**Diagnosis (confirmed, and worse than reported).** `parseHunk` (`:353-375`) pushes to `oldCol` only on `-` (`:366`) and
to `newCol` only on `+` (`:363`), and to both on context — so `len(oldCol) = ctx + dels` and `len(newCol) = ctx + adds`.
They are equal only by coincidence. The template renders them as two **independent** stacks (`:171-190`), so the moment
the counts diverge, the rows stop corresponding.

The kicker is the wrap: both column cells carry `white-space:pre-wrap; word-break:break-word` inside `flex:1;min-width:0`
(`:177`, `:185`). A long line therefore wraps to two visual rows on one side and one on the other — which means **even
index-padded arrays would still drift.** Padding the data is necessary and not sufficient.

**Fix.** Two parts, and both are required:
- **Core** emits a row-paired model: `rows[] = {kind: ctx|del|add|change, old: {n,text}|null, new: {n,text}|null}`,
  zipping runs of `-`/`+` into paired change rows. Core emits **both** `unified[]` and `splitRows[]` — reconstructing
  one from the other is not safe (rebuilding unified from split pairs interleaves `-d1 +a1 -d2 +a2`, a diff that never
  existed).
- **Client** renders **one flex row box per pair**, both cells inside it, so the row's height is the max of its two
  sides and a wrap on either side can no longer drift them apart.

<a id="defect-impact"></a>
### Defect 3 — the no-arg `onShowImpact` stub → **FIXED**

**Diagnosis (confirmed, and the root cause is deeper than the missing argument).** The ripple button at `:165` binds
root-level `{{ onShowImpact }}` — with no arguments — and the handler at `:559` is
`() => this.setState({ tab: 'graph' })`. It flips the tab and nothing else. But the reason it passes no id is that
**there is no id to pass**: `impactList` items (`:467-470`) are `{target, note, fromShort, refLabel, onCopyRef}`, and the
Impact tab is a flat list of every impact across every file and hunk. Clicking "ripple → …" therefore lands the reader at
the top of an unselected scroll — breaking the button's own tooltip, *"See the full ripple note in the Impact panel."*

**Fix.** Core mints stable, **document-unique** impact ids `i1..iN` (not `h3:0` — hunk ids are unique only *per file*, so
that form collides across files on exactly the identifier this button exists to disambiguate). The client passes the id,
selects the card, and scrolls it into view.

### Also found, also fixed

- **Ripple chips are nested inside `sc-if hunk.note`** — a hunk with impacts but no note renders none of them.
- **`rels[].dashed` is read at `:503` and dropped at `:505`** — it never reaches the template.
- **Notes persist only to `localStorage['prr-comments-v1']`** (`:320`) — replaced by the durable `notes.jsonl` round trip.
- **Google Fonts are fetched at runtime** — fonts get vendored locally; the app makes no network calls.

---

## Module layout

```
annotated-diff/
  src/annotated_diff/          THE CORE — the only code that knows what a diff or an annotation is
    ingest/gh.py               `gh` adapter (authoritative)
    ingest/portfolio.py        read-only offline adapter (proves the port is clean)
    diff.py                    unified-diff parser: files, hunks, typed lines
    align.py                   row-pairing: unified[] and splitRows[]
    ids.py                     the typed Ref: `psdata-23/src/psdata/index.py#h2` <-> (pr, path, hunk)
    schema.py                  validation rules + error strings
    notes.py                   append-only event log; the fold to {open, acted, dismissed}
    view.py                    build_view(bundle_dirs) -> dict          <-- THE BOUNDARY
    cli.py                     `ad` — derive/validate/mutate-log verbs
  clients/cli/show.py          text client   — imports build_view
  clients/web/{index.html, app.js, style.css, fonts/}   web client — eats build_view's output
  bundles/<repo>-<n>/          one PR per bundle
  reference/                   the design component, the schema, the UI spec, the debate corpus
```

The typed Ref matches the string the component's `copyRef` (`:401`, used at `:465`) **already emits**, byte for byte —
so a ref copied out of the UI and pasted into a chat is the same identifier the tool uses internally.
