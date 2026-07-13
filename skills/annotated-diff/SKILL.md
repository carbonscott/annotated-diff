---
name: annotated-diff
description: Review a GitHub PR as an annotated diff — freeze the PR into a bundle, author per-hunk annotations keyed to stable hunk ids, hand it to a human reviewer, and answer the notes they leave. Use when asked to review or annotate a PR, serve a review UI, or answer/resolve reviewer notes on an existing review bundle.
argument-hint: <owner/repo#N | bundle-id | notes>
---

# annotated-diff

Turn one PR into an annotated diff, and carry the reviewer's notes back.

The `ad` CLI owns everything deterministic: hunk ids, content hashes, staleness, validation,
note folding, exit codes. You own the only thing that needs judgment — **what the diff means**.
Do not re-implement `ad`'s half, and do not let it do yours.

## The binary

`ad` is on PATH — installed as an editable uv tool, so it runs from any cwd and tracks the repo's
source without a reinstall. If `command -v ad` comes back empty, install it and carry on:

```bash
uv tool install --editable "$(dirname "$(dirname "$(readlink -f ~/.claude/skills/annotated-diff)")")"
```

Reviews land in **`.ai/annotated-diff/bundles/<pr-id>/`, relative to your cwd**, so a review driven
from the repo under review is filed beside it. After ingest, every verb takes the bare id
(`ad validate psdata-23`) and resolves it under that root — never a full path.

## Which leg am I on?

Establish state before doing anything — `ls .ai/annotated-diff/bundles/`, then `ad coverage <id>`:

| state | leg |
| --- | --- |
| no bundle for this PR | **A — ingest and annotate** |
| bundle exists, coverage < 100% | **A**, resumed. `annotations.json` is incremental; keep what's there |
| coverage 100%, no open notes | **B — hand it to the reviewer** |
| open notes | **C — answer them** |

---

## A. Ingest and annotate

**1. Freeze the PR.** The only step that touches the network — the running app never does.

```bash
ad ingest --repo <owner>/<name> --pr <N>
```

Prints `<dir> · N files · M hunks · <skeleton_sha>`. For an offline snapshot dir instead: `--portfolio <dir>`.

**2. Read the bundle, in this order.**

- `intent.md` — the PR body, **verbatim**. What the author claims. Read it *before* the diff so you
  review the change against its own claim.
- `skeleton.json` — the worksheet. Per-file hunk ids (`h1..hN`, diff order), `@@` headers, byte spans,
  and the **computed** `shape`. These ids are handed to you. Never invent one.
- `pr.diff` — the text.
- `bundle.json` — provenance, including `head_sha`.

**3. Read past the diff.** A diff shows the changed lines and hides every caller of them. Nearly every
claim worth making — *"this is the single funnel every batch read goes through"* — cannot be made from
the diff alone. Fetch the file at head:

```bash
gh api repos/<owner>/<name>/contents/<path>?ref=<head_sha> \
  -H "Accept: application/vnd.github.raw" > <scratch>/<file>
```

Then grep it for callers of whatever the hunk touched. Skip this and you will write annotations that
describe the diff back to a reviewer who can already read the diff.

**4. Write `annotations.json`** into the bundle, with your Write tool. Contract below.

**5. Gate it — both, every time.**

```bash
ad validate <id>                    # exit 1 = broken anchor, or you authored a fact
ad coverage <id> --fail-under 100   # exit 1 = you silently wrote nothing
```

Fix and re-run until both exit 0. **Never report a review done on a red gate.**

---

## The annotations contract

Full shape and JSON Schema: `reference/SCHEMA.md` §3. Four rules, all enforced by `ad validate`:

1. **No diff text, ever.** `body`, `header`, `o`, `n`, `lines`, `diff`, `patch` are forbidden on a hunk
   annotation. Diff text lives in `pr.diff` and nowhere else; `build_view` splices it back in for the UI.
   You never transcribe a line of diff into JSON. (AD-312)
2. **Keyed to skeleton ids.** Every `path` and every hunk `id` must exist in `skeleton.json`. This is the
   foreign key the filesystem does not enforce. A miss is cheap to fix — the error carries a did-you-mean.
   (AD-301 / AD-302)
3. **Never author a fact.** `title`, `intent`, `stats`, `state`, `author`, `head_sha` must not appear.
   `shape` is computed — omit it. You are not the source of truth for a number you could miscount.
   (AD-310 / AD-311)
4. **Every impact carries an id** — `i1..iN`, unique across the whole document, in document order. The UI's
   `onShowImpact(id)` has nothing to reveal without it. (AD-320 / AD-321)

And one no validator can catch:

> **Never `Write` `notes.jsonl`.** It is an append-only log, and it holds the one irreplaceable datum in the
> system: what the human said. `Write` is a whole-file truncate. Touch it *only* through `ad notes add`
> and `ad notes resolve`.

### Vocabulary

- `flags[].kind` — `ok` (clean) · `under` / `over` (under- or over-engineering smell) · `risk` (wide blast
  radius, shared path). `label` ≤ 40 chars.
- `graph.nodes[].group` — `changed` · `downstream` · `uses` · `tests` · `docs`. Author **structure**, never
  layout: an `nx`/`ny` is rejected (AD-330). A `node.path`, if given, must be a file this PR touches (AD-331).
- `graph.rels[]` — `{from, to, label, dashed}`. `dashed` marks an indirect or inferred relation.

---

## The quality bar

The gold standard is on disk, in the tool's own repo (`REPO`, resolved below). Read it before your first
annotation: `$REPO/bundles/psdata-23/annotations.json`, and `notes.jsonl` beside it for how a note gets answered.

What makes it good:

- **Every claim carries a receipt.** *"read_stack (index.py:1269) and iter_events (index.py:1327) both call
  read_events"* — not *"this has wide impact"*. A claim with no `file:line` is a guess the reviewer cannot check.
- **Objective. No verdicts.** A flag names a property of the code, not a grade: *"span computed twice, by two
  rules"* — then exactly which two, and exactly when they disagree. The reviewer does the judging.
- **A hunk note says what the change *does*** — locally, specifically. Not what it looks like, not whether you
  approve.
- **An impact is a ripple, not a cross-reference.** `target` plus why *this* change matters *there*. If you
  cannot say why, it is not an impact.
- **Say what you could not establish.** *"the coalescing ratio is not pinned — every assertion is a strict
  inequality"* is worth more than a confident summary. `under` / `over` / `risk` exist for exactly this.

Length is not the bar; **checkability** is. A short annotation with a line number beats a paragraph without one.

---

## B. Hand it to the reviewer

```bash
ad show <id>                 # text render, in-terminal
ad serve <id> [<id> ...]     # web UI on 127.0.0.1:8765 — several PRs in one window
```

`serve` refuses to start on a bundle that does not validate (`--force` overrides, and says so).

A note the reviewer dictates to you rather than typing in the UI:

```bash
ad notes add <id> '<pr-id>/<path>#h2' 'the question' --author <name>
```

The ref is checked against the skeleton *before* it appends — a note cannot anchor to a hunk that does not exist.

---

## C. The return leg — answer the notes

This is the leg the whole design exists for.

```bash
ad notes list <id> --for-agent
```

Each note arrives **pre-joined to its code**: `path`, `hunk_id`, `header`, and the actual diff text of the hunk
it anchors to — but only while its `body_sha` still matches. A note whose hunk changed since it was written comes
back `stale: true` with a reason and **no code**, on purpose: confidently wrong code is worse than none. Re-read
that hunk yourself before answering it.

Answer at the same bar — **go read the source**. The reviewer asked precisely because the diff did not answer it.

```bash
ad notes resolve <id> <note-id> --action acted     --text '<the answer, with receipts>'
ad notes resolve <id> <note-id> --action dismissed --text '<why it does not hold>'
```

`acted` = you established the answer or changed something. `dismissed` = the premise does not hold, and `--text`
says why. If answering changed your judgment, **rewrite `annotations.json`** — it is whole-file and you are its
only writer — then re-validate.

Close the leg:

```bash
ad notes list <id> --open --fail-if-any   # exit 1 while anything is unanswered
```

---

## Exit codes are the contract

`0` = the verb did what it said. `1` = it ran and the answer is **no** (a validation error, coverage under the
bar, a note still open). `2` = it could not run at all (no bundle, bad usage, a failed ingest).

Never report a round trip closed while a gate is red. **A run that silently wrote nothing must not look fine** —
that is the exact failure this tool was built to make impossible.

## Reference

The tool's repo — nothing here hardcodes where it lives, because this skill is a symlink *into* it:

```bash
REPO=$(dirname "$(dirname "$(readlink -f ~/.claude/skills/annotated-diff)")")
```

- `$REPO/reference/SCHEMA.md` — the frozen contract. §3 annotations · §6 staleness · §7 every validation
  code and message. Read §3.3 for the JSON Schema before authoring, and grep it by `AD-xxx` code when a
  gate fails.
- `$REPO/DESIGN.md` — why files, why the bundle, why not MCP.
- `$REPO/bundles/psdata-23/` — a complete review: annotated, reviewed, notes answered.
