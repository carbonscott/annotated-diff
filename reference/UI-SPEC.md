# UI-SPEC — `PR Review.dc.html` rebuild contract

**Authoritative UI specification** for the vanilla-JS rebuild of the Claude Design component.

- Source of truth: `/home/exedev/projects/code-review/annotated-diff/reference/PR-Review.dc.html` (804 lines).
  All `L<n>` citations below refer to that file.
- Data contract: `/home/exedev/projects/code-review/annotated-diff/reference/annotation-schema.sample.json`
  (cited as `schema:<line>`).
- Acceptance: `.goal/annotated-diff.json` → `done_when[6]` (regions) and `done_when[7]` (no network).

The rebuild is **vanilla JS, no Node, no build step, no network at runtime**. The original is a React-in-browser
"dc" component whose template dialect (`sc-for list="…" as="x"`, `sc-if value="…"`, `{{ }}` interpolation) is
driven by a view model returned from `renderVals()` (L415–L577). In the rebuild **every semantic field in that
view model must be computed in the Python core** and handed to a dumb client. The client contains **no diff
parsing and no annotation logic**. Colors are the client's business and must NOT come from the core (§2.3).

Structural facts to preserve:

| Fact | Source |
|---|---|
| Component props | `L305`: `diffDefault` enum `split\|unified` (default `split`); `density` enum `comfortable\|compact` (default `comfortable`); `showLineNumbers` boolean (default `true`); `$preview` 1280×800 |
| Component state | `L312`: `{ selId, diffMode, showIntent, filterRepo:'all', flaggedOnly:false, search:'', comments:{}, composer:null, composerText:'', tab:'graph', copiedRef:null }` |
| Note persistence | `L316` `localStorage.getItem('prr-comments-v1')`, `L320` `persist()`. **In the rebuild this must be replaced by a durable server-side file** (`done_when[4]`); localStorage alone is a failing implementation. |
| Copy-ref feedback | `L401–406` `copyRef()` writes to clipboard, sets `copiedRef`, clears it after **1300 ms** |
| Shell layout | `L28` `height:100vh; display:flex; flex-direction:column; background:#e9e2d6` → header (`L30`) + `L46` `flex:1; display:flex; min-height:0` row containing left rail (334px) / main (flex:1) / right rail (322px) |

---

## 0. Global chrome (R0)

**Source:** `L14–L25` (helmet `<style>`), `L28` (shell).

```css
html,body{margin:0;height:100%}
*{box-sizing:border-box}
body{background:#e9e2d6;color:#33302b;font-family:'IBM Plex Sans',system-ui,sans-serif;-webkit-font-smoothing:antialiased}
a{color:oklch(0.5 0.09 250);text-decoration:none}
a:hover{color:oklch(0.44 0.11 250)}
button{font:inherit;color:inherit}
input,textarea{font:inherit}
::-webkit-scrollbar{width:11px;height:11px}
::-webkit-scrollbar-thumb{background:rgba(0,0,0,0.14);border-radius:7px;border:3px solid transparent;background-clip:content-box}
::-webkit-scrollbar-thumb:hover{background:rgba(0,0,0,0.24);background-clip:content-box}
```

**Typefaces** (`L13`, loaded from `fonts.googleapis.com` in the original — **must be vendored locally**, `done_when[7]`):

- `'IBM Plex Sans'` weights 400/500/600 — UI chrome, default body font.
- `'IBM Plex Mono'` weights 400/500 — every code, ref, number, repo-badge and hunk-header string.
- `'Newsreader'` (italic + optical size, weights 400/500) — all *prose*: PR summary, file summary, hunk notes,
  impact notes, flag notes, reviewer notes, composer textarea.

The three-font split is load-bearing: **mono = machine facts, Newsreader = human prose, Plex Sans = chrome.**

**Palette (paper/ink):** page `#e9e2d6`; chrome/panel `#f4efe6`; rails `#efe8dc`; main canvas `#faf6ee`;
raised card `#fffdf8`; inset `#f2ede4`; input/idle chip `#faf7f0`; ink `#33302b` / `#2c2925` / `#25221e`;
muted ink `#7d786f`, `#8a857c`, `#948e83`, `#9a9488`, `#a8a294`, `#b3ab9d`; hairlines `rgba(0,0,0,0.06 → 0.16)`.

---

## 1. Region inventory

22 regions (R0–R21). Every region named in `done_when[6]` is covered; regions marked **(extra)** were found in
source but not named in the acceptance list and are still required for fidelity.

### R1 — App header (overview bar)

- **Source:** `L30–L44`
- **Binds:** `overview.window` (`L35`) ← `renderVals` `L528` ← schema `window` (`schema:4`).
  `overview.progress` (`L43`) ← `L528`: `` `${D.prs.filter(p => this.countForPr(p.id)).length}/${D.prs.length} annotated` `` — i.e. *count of PRs having ≥1 reviewer note* / *total PRs*.
- **Handlers:** none.
- **Visual:** `flex:none; display:flex; align-items:center; gap:18px; padding:11px 22px; border-bottom:1px solid rgba(0,0,0,0.1); background:#f4efe6`.
  - Wordmark "PR Portfolio": `Newsreader, 20px, weight 500, letter-spacing:-0.01em, color:#2c2925` (`L32`).
  - Kicker "annotated review": `11px; letter-spacing:0.08em; text-transform:uppercase; color:#9a9488` (`L33`).
  - `overview.window`: `IBM Plex Mono, 11.5px, #8a857c` (`L35`).
  - **Shape legend** (`L38–L41`), 4 swatches `width:9px;height:5px;border-radius:2px`, labels `11px #8a857c`:
    | key | swatch color |
    |---|---|
    | src | `oklch(0.5 0.03 60)` |
    | tests | `oklch(0.66 0.08 150)` |
    | docs | `oklch(0.72 0.08 78)` |
    | bench | `oklch(0.63 0.08 250)` |
  - `overview.progress`: `IBM Plex Mono, 11.5px, #6b665e; padding-left:14px; border-left:1px solid rgba(0,0,0,0.12)` (`L43`).

> In the rebuild the app is **single-PR** (`done_when[0a]`). `overview.window`/`overview.progress` degrade to
> a single-PR caption; the legend and layout are unchanged.

### R2 — Left rail: search input

- **Source:** `L50` (inside filter block `L49–L57`)
- **Binds:** `filters.search` ← `state.search` (`L530`).
- **Handlers:** `onInput → onSearch` (`L535`): `(e) => this.setState({ search: e.target.value })`.
  Consumed by the PR filter predicate at `L430–L434`: `q = search.toLowerCase()`, match if
  `(p.title + ' ' + p.summary + ' ' + p.slug).toLowerCase().includes(q)`. **Case-insensitive substring over
  title + summary + slug — not fuzzy, not tokenized.**
- **Visual:** placeholder `Filter title or summary…`;
  `width:100%;padding:7px 10px;border:1px solid rgba(0,0,0,0.14);border-radius:7px;background:#faf7f0;font-size:12.5px;color:#33302b;outline:none`.
  Container: `padding:12px 13px 11px;display:flex;flex-direction:column;gap:9px;border-bottom:1px solid rgba(0,0,0,0.08)`.

### R3 — Left rail: repo chips + flagged filter

- **Source:** `L51–L56` (chips `L52–L54`, flagged `L55`); built at `L424–L429`.
- **Binds:** `filters.repos[]` = `{ label, onClick, bg, color, border }`. The list is
  `['all', ...new Set(D.prs.map(p => p.repo))]` (`L424`) ← schema `prs[].repo` (`schema:10`).
  `filters.flaggedBg / flaggedColor / flaggedBorder` (`L531–L533`) ← `state.flaggedOnly`.
- **Handlers:**
  - `chip.onClick` (`L427`) → `setState({ filterRepo: r })`. Predicate at `L432`: `filterRepo === 'all' || p.repo === filterRepo`.
  - `onToggleFlagged` (`L536`) → `setState({ flaggedOnly: !flaggedOnly })`. Predicate at `L433`:
    `!flaggedOnly || (p.flags || []).some(f => f.kind !== 'ok')` — **"flagged" means *any* flag whose `kind` is not `ok`.**
- **Visual:** row `display:flex;gap:5px;flex-wrap:wrap;align-items:center`. Chip
  `padding:3px 9px;border-radius:20px;font-size:11px;cursor:pointer`, colors (`L428`):
  | state | bg | color | border |
  |---|---|---|---|
  | chip selected | `#33302b` | `#f4efe6` | `#33302b` |
  | chip idle | `#faf7f0` | `#7d786f` | `rgba(0,0,0,0.14)` |
  | flagged ON (`L531–533`) | `oklch(0.55 0.12 45)` | `#fff` | `oklch(0.55 0.12 45)` |
  | flagged OFF | `#faf7f0` | `#7d786f` | `rgba(0,0,0,0.14)` |

  The flagged button is pushed right with `margin-left:auto` (`L55`).

### R4 — Left rail: PR cards (shape bars + note counts)

- **Source:** `L58–L82`; view model `L431–L451`.
- **Binds** — each `prsList[i]` (`L440–L450`):
  | field | line | origin in schema |
  |---|---|---|
  | `id` | 441 | `prs[].id` (`schema:9`) |
  | `repo`, `number`, `title`, `summary` | 441 | `schema:10,11,13,17` |
  | `adds`,`dels`,`files` | 442 | `prs[].stats.{additions,deletions,files}` (`schema:20`) |
  | `state`, `stateColor` | 443 | `prs[].state` (`schema:15`) |
  | `repoColor`,`repoBg` | 444 | derived from `repo` via `repoStyle()` (`L322–L325`) |
  | `hasFlag`,`flagColor`,`flagLabel` | 445 | `prs[].flags[]` (`schema:23`) via `topFlag()` (`L335–L338`) + `flagStyle()` (`L326–L334`) |
  | `shapeSegs[]` | 446 | `prs[].shape` (`schema:21`) via `shapeSegs()` (`L339–L342`) |
  | `commentCount` | 447 | reviewer notes, `countForPr()` (`L383–L387`) — **not** in the annotation schema |
  | `bg`,`border`,`shadow` | 448 | selection state |
  | `onClick` | 449 | → `select(p.id)` |
- **Handlers:** `pr.onClick` → `select(id)` (`L389`): `setState({ selId: id, composer: null, showIntent: false, tab: 'graph' })`.
  **Selecting a PR resets the composer, collapses intent, and forces the right rail back to the Impact tab.**
- **Visual:**
  - Scroll container `flex:1;overflow:auto;padding:9px 9px 40px` (`L58`).
  - Card button (`L60`): `display:block;width:100%;text-align:left;padding:10px 11px;margin-bottom:6px;border-radius:9px;cursor:pointer`.
    Selected: `bg:#fffdf8; border:1px solid rgba(0,0,0,0.16); box-shadow:0 1px 4px rgba(0,0,0,0.08)`.
    Idle: `bg:transparent; border:1px solid transparent; box-shadow:none` (`L448`).
  - Repo badge (`L62`): `IBM Plex Mono 10px/500; padding:1px 6px; border-radius:4px`, color/bg from `repoStyle`.
  - `#{number}` (`L63`): mono 11px `#9a9488`.
  - State (`L64`): 10px; `merged → oklch(0.5 0.09 300)`, `closed → oklch(0.55 0.1 27)`, else `#8a857c` (`L443`).
  - Flag dot (`L66`, `sc-if pr.hasFlag`): `7px` circle, `background: flagStyle(topFlag.kind).dot`, `title = flag label`.
  - Title (`L68`): 13px/500, `line-height:1.3`, `#2c2925`. Summary (`L69`): `Newsreader 12.5px italic`, `line-height:1.4`, `#7d786f`.
  - Stats row (`L70–79`): `+adds` mono 10.5px `oklch(0.5 0.1 150)`; `−dels` mono 10.5px `oklch(0.52 0.11 28)`
    (note the glyph is U+2212 MINUS, not hyphen); `{files}f` 10.5px `#a8a294`.
  - **Shape bar** (`L75–L77`): `display:flex;width:66px;height:5px;border-radius:3px;overflow:hidden;background:rgba(0,0,0,0.07)`;
    each seg `width:{{seg.w}}` (a `NN%` string) and `background:{{seg.color}}` from `shapeSegs()` (`L339–341`):
    ```js
    const col = { src:'oklch(0.5 0.03 60)', tests:'oklch(0.66 0.08 150)', docs:'oklch(0.72 0.08 78)', bench:'oklch(0.63 0.08 250)' };
    return ['src','tests','docs','bench'].filter(k => shape[k]).map(k => ({ w: shape[k]+'%', color: col[k], title: `${k} ${shape[k]}%` }));
    ```
    Zero-valued keys are **omitted** (the `filter`), order is always src, tests, docs, bench.
  - **Note count** (`L78`, `sc-if pr.commentCount`): mono 10px `#8a857c`, rendered `{{n}}✎` (U+270E).

### R5 — PR header: identity row

- **Source:** `L87–L94`; view model `L538–L549`.
- **Binds:** `sel.repo`, `sel.repoColor`, `sel.repoBg`, `sel.number`, `sel.state`, `sel.stateBg`, `sel.stateColor`,
  `sel.author` (`L539–L541`) ← `prs[].{repo,number,state,author}` (`schema:10,11,14,15`).
- **Handlers:** `sel.onNote` (`L549`) → `openComposer('pr', sel.id, null, null, `${sel.repo}#${sel.number}`)` →
  `setState({ composer:{ key:'pr|<prId>', label }, composerText:'', tab:'notes' })` (`L390–392`).
  **Opening any composer force-switches the right rail to the Notes tab.**
- **Visual:** header block `padding:16px 26px 13px;border-bottom:1px solid rgba(0,0,0,0.08)`; main pane background `#faf6ee` (`L85`).
  - Repo badge (`L88`): mono 10.5px/500, `padding:2px 7px;border-radius:4px`.
  - `#{number}` (`L89`): mono 12px `#9a9488`.
  - State pill (`L90`): `font-size:11px;padding:1px 8px;border-radius:20px`, colors (`L541–L542`):
    | state | bg | color |
    |---|---|---|
    | merged | `oklch(0.94 0.04 300)` | `oklch(0.42 0.09 300)` |
    | closed | `oklch(0.94 0.04 27)` | `oklch(0.46 0.11 27)` |
    | other | `rgba(0,0,0,0.06)` | `#7d786f` |
  - Author (`L91`): mono 11.5px `#a8a294`.
  - `＋ Note on PR` button (`L93`): `padding:4px 11px;border-radius:7px;font-size:11.5px;border:1px solid rgba(0,0,0,0.16);background:#f4efe6;color:#5f5a51`. Glyph is U+FF0B FULLWIDTH PLUS.

### R6 — PR header: title + summary

- **Source:** `L95–L96`. **Binds:** `sel.title`, `sel.summary` (`L539`) ← `schema:13,17`.
- **Visual:** `h1` `Newsreader 500 24px; line-height:1.18; letter-spacing:-0.012em; color:#25221e; margin:0 0 9px`.
  `p` `Newsreader 15.5px; line-height:1.5; color:#59544b; margin:0 0 13px; max-width:74ch`.

### R7 — PR header: stats, shape bar, flag pills, intent toggle

- **Source:** `L97–L113`.
- **Binds:** `sel.adds`, `sel.dels`, `sel.files` (`L543`); `sel.shapeSegs` (`L544`); `sel.flags[]` (`L545`);
  `sel.intentToggleLabel` (`L547`).
  `sel.flags[i]` = `{ kind, label, note, dot, color, bg, border }` ← `prs[].flags[]` (`schema:23–29`, `kind ∈ ok|under|over|risk`).
- **Handlers:** `sel.onToggleIntent` (`L548`) → `setState({ showIntent: !showIntent })`.
- **Visual:**
  - Stats (`L99–L101`): mono 12px, `+` `oklch(0.5 0.1 150)`, `−` `oklch(0.52 0.11 28)`, `{n} files` 12px `#a8a294`.
  - Shape bar (`L103–L105`): `width:150px;height:7px;border-radius:4px;overflow:hidden;background:rgba(0,0,0,0.07)`;
    each seg carries `title="{{seg.title}}"` = `` `${k} ${pct}%` ``.
  - **Flag pill** (`L108`): `display:inline-flex;align-items:center;gap:5px;font-size:11px;padding:2px 9px;border-radius:20px`,
    `background:{{f.bg}}; color:{{f.color}}; border:1px solid {{f.border}}`, leading 6px dot `background:{{f.dot}}`,
    `title="{{f.note}}"`. Colors from `flagStyle()` (`L326–L334`), reproduced verbatim:
    | kind | dot | color | bg | border |
    |---|---|---|---|---|
    | `ok` | `oklch(0.58 0.08 150)` | `oklch(0.42 0.08 150)` | `oklch(0.95 0.035 150)` | `oklch(0.86 0.05 150)` |
    | `under` | `oklch(0.66 0.11 78)` | `oklch(0.46 0.09 70)` | `oklch(0.96 0.04 80)` | `oklch(0.88 0.06 80)` |
    | `over` | `oklch(0.58 0.13 45)` | `oklch(0.44 0.12 42)` | `oklch(0.95 0.04 45)` | `oklch(0.87 0.06 45)` |
    | `risk` | `oklch(0.56 0.14 27)` | `oklch(0.44 0.13 27)` | `oklch(0.95 0.04 27)` | `oklch(0.87 0.06 27)` |
    Unknown kind falls back to `ok` (`L333`). Severity order for `topFlag` (`L336`): `risk(0) < over(1) < under(2) < ok(3)`.
  - Intent toggle (`L112`): `font-size:11.5px;color:#8a857c;background:none;border:none;text-decoration:underline;text-underline-offset:3px;text-decoration-color:rgba(0,0,0,0.2)`;
    label `'hide intent'` when open else `'read full intent'` (`L547`).

### R8 — PR header: intent panel (collapsible)

- **Source:** `L114–L119` (`sc-if sel.showIntent`). **Binds:** `sel.showIntent`, `sel.intent` (`L546`) ←
  `prs[].intent` — **PR body VERBATIM, newlines preserved, never summarized** (`schema:18`).
- **Visual:** `margin-top:12px;padding:12px 15px;border:1px solid rgba(0,0,0,0.1);border-radius:8px;background:#f2ede4`.
  Caption `Intent · PR body verbatim`: `10px;letter-spacing:0.09em;text-transform:uppercase;color:#a8a294;margin-bottom:7px`.
  Body `<pre>`: `IBM Plex Mono 12px;line-height:1.55;color:#4a463f;white-space:pre-wrap;word-break:break-word;margin:0`.

### R9 — Diff toolbar (split / unified)

- **Source:** `L122–L130`.
- **Binds:** `diff.splitBg`, `diff.splitColor`, `diff.unifiedBg`, `diff.unifiedColor` (`L553–L554`);
  `diff.hunkCount` (`L552`) = `files.reduce((a,f) => a + f.hunks.length, 0)`; `sel.files` (file count).
  Active mode: `mode = state.diffMode || props.diffDefault || 'split'` (`L520`), `isSplit = mode === 'split'` (`L521`).
- **Handlers:** `onSplit` (`L556`) → `setState({ diffMode:'split' })`; `onUnified` (`L557`) → `setState({ diffMode:'unified' })`.
- **Visual:** bar `flex:none;display:flex;align-items:center;gap:11px;padding:8px 26px;border-bottom:1px solid rgba(0,0,0,0.06);background:#f4efe6`.
  Segmented control `display:flex;border:1px solid rgba(0,0,0,0.14);border-radius:7px;overflow:hidden`;
  buttons `padding:4px 13px;font-size:11.5px;border:none` (Unified adds `border-left:1px solid rgba(0,0,0,0.14)`).
  Active: `background:#33302b; color:#f4efe6`. Inactive: `background:#faf7f0; color:#7d786f`.
  Hint text (`L127`, literal): `side-by-side pairs, same shape as your vimdiff walk` — 11px `#a8a294`.
  Right meter (`L129`): mono 11px `#a8a294`, `{{ diff.hunkCount }} hunks · {{ sel.files }} files`.

### R10 — Diff body: file section header

- **Source:** `L133–L143`; view model `L457–L488`.
- **Binds:** `file.path`, `file.status`, `file.statusBg`, `file.statusColor`, `file.adds`, `file.dels`,
  `file.refLabel` (`L481–L483`) ← `prs[].files[]` (`schema:31–38`: `path`, `status`, `additions`, `deletions`).
- **Handlers:**
  - `file.onCopyRef` (`L483`) → `copyRef(`${sel.id}/${f.path}`)` (`L461`, `L401–406`). Clipboard write +
    `copiedRef` for 1300 ms. Label = `refLabel(full, short)` (`L456`):
    `copiedRef === full ? '✓ copied' : ('ref ' + short)` where `short = f.path.split('/').pop()` (`L460`).
  - `file.onNote` (`L486`) → `openComposer('file', sel.id, f.path, null, base)` → key `file|<prId>|<path>`.
- **Visual:** section `margin-bottom:26px`; row `display:flex;align-items:center;gap:9px;margin-bottom:2px`.
  - Path (`L136`): mono 12.5px/500 `#33302b`.
  - Status chip (`L137`): `font-size:10px;padding:1px 7px;border-radius:4px`; `statusStyle()` (`L343–L351`):
    | status | bg | color |
    |---|---|---|
    | `added` | `oklch(0.94 0.04 150)` | `oklch(0.42 0.09 150)` |
    | `deleted` | `oklch(0.94 0.04 30)` | `oklch(0.46 0.1 30)` |
    | `modified` (and fallback) | `rgba(0,0,0,0.06)` | `#7d786f` |
    | `renamed` | `oklch(0.94 0.04 250)` | `oklch(0.44 0.09 250)` |
  - `+adds` mono 11px `oklch(0.5 0.1 150)`; `−dels` mono 11px `oklch(0.52 0.11 28)`.
  - Copy-ref button (`L141`): `IBM Plex Mono 10px; color:#8a857c; background:#f4efe6; border:1px solid rgba(0,0,0,0.13); border-radius:6px; padding:2px 8px`,
    `title="Copy this file's reference for Claude Code"`.
  - `＋ note` button (`L142`): `10.5px; color:#a8a294; background:none; border:1px solid rgba(0,0,0,0.12); border-radius:6px; padding:2px 8px`.

### R11 — Diff body: file summary + file-level notes

- **Source:** `L144` (summary), `L145–L150` (notes).
- **Binds:** `file.summary` (`L482`) ← `prs[].files[].summary` (`schema:38`);
  `file.comments[]` = `commentsFor('file|<prId>|<path>')` (`L485`, `L382`) — **reviewer notes, not schema data**.
- **Visual:** summary `Newsreader 13.5px italic; line-height:1.45; color:#6f6a61; margin:0 0 11px; max-width:76ch`.
  Note card (`L146`): `margin:0 0 9px;padding:8px 11px;border-left:3px solid oklch(0.7 0.09 78);background:oklch(0.965 0.02 78);border-radius:0 7px 7px 0`.
  Caption `your note · file`: `9px;letter-spacing:0.07em;text-transform:uppercase;color:#b09a5e`.
  Text: `Newsreader 13px; line-height:1.45; color:#4a463f`.

### R12 — Diff body: hunk card header

- **Source:** `L152–L159`; view model `L462–L479`.
- **Binds:** `hunk.header` (`L472`) ← `prs[].files[].hunks[].header` (`schema:42`, the raw `@@ … @@` string);
  `hunk.refLabel` (`L474`), built from `hRefFull = `${sel.id}/${f.path}#${h.id}`` (`L465`) and
  `hRefShort = `${base}#${h.id}`` (`L466`).
- **Handlers:** `hunk.onCopyRef` (`L474`) → `copyRef(hRefFull)`;
  `hunk.onNote` (`L477`) → `openComposer('hunk', sel.id, f.path, h.id, `${base} · ${h.header}`)` → key `hunk|<prId>|<path>|<hunkId>`.
- **Visual:** hunk card (`L153`): `margin-bottom:14px;border:1px solid rgba(0,0,0,0.09);border-radius:9px;overflow:hidden;background:#fffdf8`.
  Header bar (`L154`): `display:flex;align-items:center;gap:9px;padding:6px 12px;background:#f2ede4;border-bottom:1px solid rgba(0,0,0,0.07)`.
  Header text (`L155`): mono 11px `#a08e6a`.
  Copy-ref (`L157`): mono 10px `#8a857c`, `background:#faf6ee;border:1px solid rgba(0,0,0,0.13);border-radius:5px;padding:1px 7px`,
  `title="Copy this hunk's reference for Claude Code"`.
  `＋ note` (`L158`): 10px `#a8a294`, `background:none;border:none`.

### R13 — Diff body: hunk note + ripple (impact) chips

- **Source:** `L160–L169` (`sc-if hunk.note`; the impact chips are **nested inside it**).
- **Binds:** `hunk.note` (`L472`) ← `prs[].files[].hunks[].note` (`schema:45`);
  `hunk.impacts[]` = raw `h.impacts` (`L473`) ← `schema:46–51` (`{ target, note }`).
- **Handlers:** `onShowImpact` (`L165` → `L559`) — **defect (c), see §3.3.** Currently a no-arg root-level
  handler that only does `setState({ tab: 'graph' })`.
- **Visual:** wrapper `padding:10px 13px 4px;border-bottom:1px solid rgba(0,0,0,0.05)`.
  Note text (`L162`): `Newsreader 13.5px; line-height:1.5; color:#4f4a42; border-left:3px solid oklch(0.62 0.09 250); padding-left:11px`.
  Chip row (`L163`): `margin:9px 0 3px 11px;display:flex;gap:7px;flex-wrap:wrap`.
  Ripple chip (`L165`): `font-size:10px;font-family:'IBM Plex Mono';font-weight:500;padding:2px 9px;border-radius:5px;background:oklch(0.95 0.03 250);color:oklch(0.44 0.1 250);border:1px solid oklch(0.88 0.045 250)`,
  `title="See the full ripple note in the Impact panel"`, label `ripple → {{ imp.target }} ↗`.

> **Latent bug (extra):** because the impact chips live *inside* `sc-if hunk.note` (`L160`), a hunk whose
> `note` is empty renders **no ripple chips at all**, even if `impacts` is non-empty. The rebuild must render
> impacts independently of note presence.

### R14 — Diff body: split view

- **Source:** `L171–L190` (`sc-if diff.isSplit`); data from `parseHunk()` `L353–L375`.
- **Binds:** `hunk.oldCol[]`, `hunk.newCol[]` (`L475`), each item `{ n, text, bg, color }` (`L363`, `L366`, `L370–371`);
  `diff.fontSize` (`L552` ← `L419`: `dense ? '11px' : '12.5px'`); `diff.showNums` (`L418` ← prop `showLineNumbers`).
- **Handlers:** none.
- **Visual:**
  - Container (`L172`): `display:flex;font-family:'IBM Plex Mono',monospace;font-size:{{diff.fontSize}};line-height:1.6`.
  - Left column (`L173`): `flex:1;min-width:0;border-right:1px solid rgba(0,0,0,0.08)`. Right column (`L181`): `flex:1;min-width:0`.
  - Row (`L175`/`L183`): `display:flex;background:{{ln.bg}}`.
  - Gutter (`L176`/`L184`, `sc-if diff.showNums`): `flex:none;width:40px;text-align:right;padding:1px 9px;color:#c0b8a9;user-select:none`.
  - Text cell (`L177`/`L185`): `flex:1;white-space:pre-wrap;word-break:break-word;padding:1px 10px 1px 0;color:{{ln.color}}`.
- **Defect (b) lives here — see §3.2.** The two columns are two independent `sc-for` stacks.

### R15 — Diff body: unified view

- **Source:** `L191–L204` (`sc-if diff.isUnified`).
- **Binds:** `hunk.unified[]` (`L475`), each item `{ oldN, newN, sign, text, bg, color, signColor }` (`L362`, `L365`, `L369`).
- **Visual:**
  - Container (`L192`): mono, `font-size:{{diff.fontSize}};line-height:1.6`.
  - Row (`L194`): `display:flex;background:{{ln.bg}}`.
  - Two gutters (`L196–L197`): each `flex:none;width:36px;text-align:right;padding:1px 6px;color:#c8c0b1;user-select:none`.
  - Sign cell (`L199`): `flex:none;width:16px;text-align:center;color:{{ln.signColor}};user-select:none`.
  - Text cell (`L200`): identical to split.
- **Diff line colors** — class field `CC` (`L307–L310`), verbatim:
  ```js
  CC = {
    addBg: 'oklch(0.955 0.032 148)', delBg: 'oklch(0.955 0.032 30)',
    addTx: 'oklch(0.44 0.09 150)', delTx: 'oklch(0.47 0.11 30)', ctxTx: '#4a463f'
  };
  ```
  Context rows use `bg:'transparent'`, `color:CC.ctxTx`, `signColor:'transparent'` (`L369`).
  Signs: `'+'` for additions, `'−'` (U+2212) for deletions, `' '` (NBSP) for context.

### R16 — Diff body: hunk-level reviewer notes

- **Source:** `L206–L211`. **Binds:** `hunk.comments[]` = `commentsFor('hunk|<prId>|<path>|<hunkId>')` (`L476`).
- **Visual:** `margin:0;padding:9px 13px;border-top:1px solid rgba(0,0,0,0.06);background:oklch(0.965 0.02 78)`.
  Caption `your note · hunk`: `9px;letter-spacing:0.07em;text-transform:uppercase;color:#b09a5e`.
  Text `Newsreader 13px; line-height:1.45; color:#4a463f`.

### R17 — Diff body: collapsed-diff placeholder (extra)

- **Source:** `L214–L216` (`sc-if file.noHunks`, computed `L484`: `!(f.hunks && f.hunks.length)`).
  Schema sanctions this: *"Files with no `hunks` … render as 'diff collapsed'"* (`schema:61`).
- **Visual:** `font-family:'IBM Plex Mono';font-size:11px;color:#b3ab9d;padding:8px 12px;border:1px dashed rgba(0,0,0,0.14);border-radius:8px`.
  Text: `diff collapsed · {{ file.adds }} additions, {{ file.dels }} deletions`.

### R18 — Right rail: tab bar (Impact / Flags / Notes)

- **Source:** `L222–L227`; view model `L522–L524`, `L562–L569`.
- **Binds:** `tab.{graph,flags,notes}{Bg,Color,Line}`, `tab.notesBadge` (`L568`: `totalNotes ? '· ' + totalNotes : ''`),
  `tab.isGraph/isFlags/isNotes` (`L563`). Tab key set: `'graph' | 'flags' | 'notes'` — note the **Impact tab's
  internal key is `graph`**.
- **Handlers:** `tab.onGraph/onFlags/onNotes` (`L564`) → `setState({ tab: … })`.
- **Visual:** rail `flex:none;width:322px;border-left:1px solid rgba(0,0,0,0.1);background:#efe8dc;min-height:0`.
  Tab bar `display:flex;border-bottom:1px solid rgba(0,0,0,0.08)`; each button
  `flex:1;padding:10px 0;font-size:12px;border:none;border-bottom:2px solid {{line}}`.
  `T(name)` (`L523`) verbatim:
  | state | bg | color | underline |
  |---|---|---|---|
  | active | `#faf6ee` | `#2c2925` | `#8a7a52` |
  | inactive | `transparent` | `#8a857c` | `transparent` |
  Panel body (`L228`): `flex:1;overflow:auto;padding:15px 15px 40px`.

### R19 — Right rail: Impact tab (ripple cards + Structure list)

- **Source:** `L230–L252`; view model `L457–L470` (`impactList`), `L505` (`grels`), `L560–L561`.
- **Binds:**
  - `impact.items[]` (`L560`), each `{ target, note, fromShort, refLabel, onCopyRef }` (`L467–L470`).
    **Flattened across every hunk of every file of the selected PR, in file→hunk→impact order.**
    Origin: `prs[].files[].hunks[].impacts[]` (`schema:46–51`).
  - `impact.empty` (`L560`) = `impactList.length === 0`.
  - `graph.rels[]` (`L505`, `L561`), each `{ from, to, label }` where `from`/`to` are resolved from node **ids to
    labels** (`schema:73–76` × `schema:68–72`).
  - **Also packed but never bound:** `graph.w`, `graph.h`, `graph.nodes`, `graph.edges` (`L561`) — **defect (a), §3.1.**
- **Handlers:** `imp.onCopyRef` (`L469`) → `copyRef(hRefFull)` of the *source* hunk.
- **Visual:**
  - Captions (`L231`, `L244`): `10px;letter-spacing:0.09em;text-transform:uppercase;color:#a8a294`;
    `Ripple · what this change touches` (mb 10px) and `Structure` (`margin:18px 0 9px`).
  - Empty state (`L233`, literal): `No cross-file impact flagged for this PR — the changes stay local.` —
    `Newsreader italic 12.5px; color:#948e83; line-height:1.5; margin-bottom:18px`.
  - Impact card (`L236`): `margin-bottom:12px;padding:11px 12px;border-radius:9px;background:#faf7f0;border:1px solid rgba(0,0,0,0.08);border-left:3px solid oklch(0.6 0.09 250)`.
  - Target chip (`L238`): mono 10.5px/500, `padding:2px 8px;border-radius:5px;background:oklch(0.95 0.03 250);color:oklch(0.44 0.1 250)`, label `→ {{ imp.target }}`.
  - Note (`L240`): `Newsreader 13px; line-height:1.5; color:#4f4a42`.
  - Copy button (`L241`): mono 10px `#8a857c`, `background:#f4efe6;border:1px solid rgba(0,0,0,0.13);border-radius:5px;padding:1px 7px`, label `from {{ imp.refLabel }}`.
  - Structure row (`L246–L250`): `display:flex;gap:7px;align-items:baseline;margin-bottom:7px;font-size:11.5px`;
    `from`/`to` mono `#5f5a51`; `label` 10px `#b3ab9d`.

### R20 — Right rail: Flags tab

- **Source:** `L254–L266`. **Binds:** re-uses `sel.flags[]` (`L545`) — same objects as R7.
- **Visual:** caption `Review signals` (10px, ls .09em, uppercase, `#a8a294`, mb 11px).
  Card (`L257`): `margin-bottom:13px;padding:11px 13px;border-radius:9px;background:{{f.bg}};border:1px solid {{f.border}}`.
  Dot (`L259`): 8px circle `background:{{f.dot}}`. Label (`L260`): `12px; font-weight:600; color:{{f.color}}`.
  Kind (`L261`): `9.5px;letter-spacing:0.06em;text-transform:uppercase;color:{{f.color}};opacity:0.7;margin-left:auto`.
  Note (`L263`): `Newsreader 13px; line-height:1.5; color:#4f4a42`.

### R21 — Right rail: Notes tab (composer + thread)

- **Source:** `L268–L297`; view model `L508–L517` (thread), `L570–L575` (composer/thread).
- **Binds:**
  - `composer.active` / `composer.idle` (`L571`) = `!!state.composer` / `!state.composer`.
  - `composer.label` (`L571`) — set by whichever `openComposer` call fired:
    PR → `` `${sel.repo}#${sel.number}` `` (`L549`); file → `base` (`L486`); hunk → `` `${base} · ${h.header}` `` (`L477`).
  - `composer.text` ← `state.composerText`.
  - `thread.items[]` (`L515`) = `{ scope, scopeColor, target, text, ts, onDelete }`, sorted **newest first**
    (`L517`: `b.ts - a.ts`). `scope` = uppercased key level (`PR|FILE|HUNK`, `L513`).
    `target` (`L514`) = PR → `repo#number`; FILE → basename of path; HUNK → the hunk id.
  - `thread.empty` (`L575`).
- **Handlers:**
  - `composer.onInput` (`L572`) → `setState({ composerText: e.target.value })`.
  - `composer.onSave` (`L573` → `saveComposer()` `L393–L400`): trims; **empty text cancels silently**; appends
    `{ text, ts: Date.now() }` to `comments[key]`; persists; clears composer.
  - `composer.onCancel` (`L573`) → `setState({ composer:null, composerText:'' })`.
  - `t.onDelete` (`L515` → `deleteComment(key, idx)` `L407–L413`): removes by index; deletes the key entirely when
    the array empties; persists.
- **Note key grammar** — `keyFor()` (`L377–L381`), the durable identity of a reviewer note:
  ```
  pr|<prId>
  file|<prId>|<path>
  hunk|<prId>|<path>|<hunkId>
  ```
- **Visual:**
  - Composer active (`L270`): `margin-bottom:16px;padding:12px;border:1px solid oklch(0.72 0.09 78);border-radius:10px;background:oklch(0.97 0.02 78)`.
    Caption `Adding note · {{ composer.label }}`: `10px;letter-spacing:0.06em;text-transform:uppercase;color:#a8935a`.
    Textarea (`L272`): `width:100%;min-height:74px;padding:9px 10px;border:1px solid rgba(0,0,0,0.14);border-radius:7px;background:#fffdf8;font-family:'Newsreader',serif;font-size:13.5px;line-height:1.45;color:#33302b;outline:none;resize:vertical`,
    placeholder `What does this remind you to check?`.
    Save (`L274`): `padding:5px 14px;border-radius:7px;font-size:12px;border:none;background:oklch(0.55 0.1 78);color:#fff`.
    Cancel (`L275`): `padding:5px 12px;border-radius:7px;font-size:12px;border:1px solid rgba(0,0,0,0.14);background:none;color:#7d786f`.
  - Composer idle (`L280`): `margin-bottom:16px;padding:12px 13px;border:1px dashed rgba(0,0,0,0.16);border-radius:10px;font-size:12px;line-height:1.5;color:#948e83`;
    text: `Click ＋ note on the PR, a file, or a hunk to attach a reminder here.` (the `＋ note` span is mono).
  - Caption `Your notes on this PR` (`L282`): 10px, ls .09em, uppercase, `#a8a294`.
  - Empty thread (`L284`): `No notes yet.` — `Newsreader italic 12px #b3ab9d`.
  - Thread item (`L287`): `margin-bottom:11px;padding:10px 12px;border-radius:9px;background:#faf7f0;border:1px solid rgba(0,0,0,0.08)`.
    Scope (`L289`): `9px;letter-spacing:0.06em;text-transform:uppercase;color:{{t.scopeColor}}` — `scopeColor` (`L508`):
    | scope | color |
    |---|---|
    | `PR` | `oklch(0.5 0.09 250)` |
    | `FILE` | `oklch(0.5 0.08 172)` |
    | `HUNK` | `oklch(0.55 0.1 78)` |
    | fallback | `#8a857c` |
    Target (`L290`): mono 10px `#b3ab9d`. Delete (`L292`): 10px `#c0b0b0`, `background:none;border:none`.
    Text (`L294`): `Newsreader 13.5px; line-height:1.5; color:#4a463f`.

### Derived-style functions (client-side, verbatim)

`repoStyle()` (`L322–L325`):
```js
const hue = { psdata: 250, pscalib: 172, 'lab-notebook': 305, 'make-goal': 45 }[repo] ?? 220;
return { color: `oklch(0.48 0.08 ${hue})`, bg: `oklch(0.93 0.032 ${hue})` };
```

Graph palettes (`L492–L493`) — currently **unreachable** (defect a), but required by the SVG fix:
```js
const gfill   = { changed:'oklch(0.42 0.03 60)', downstream:'oklch(0.9 0.05 250)',  uses:'oklch(0.9 0.012 80)',    tests:'oklch(0.92 0.06 150)', docs:'oklch(0.93 0.06 78)' };
const gstroke = { changed:'none',                downstream:'oklch(0.58 0.09 250)',  uses:'rgba(0,0,0,0.22)',       tests:'oklch(0.58 0.09 150)', docs:'oklch(0.62 0.09 78)' };
// node radius: group === 'changed' ? 9 : 7   (L497)
// label y:     cy + r + 12                   (L499)
// label fill:  group === 'changed' ? '#4a463f' : '#7d786f'  (L499)
// canvas:      W = 288, H = 214              (L491)
// edge dash:   rl.dashed ? '4 4' : '0'       (L503)
```

---

## 2. The view-model contract

This is the **complete enumeration of every field the template consumes**. In the rebuild, group (i) is the
Python core's output contract; group (ii) is the client's own business.

### 2.1 (i) SEMANTIC fields — the Python core MUST emit these

The core owns *all* diff parsing and *all* annotation logic. Names below are the recommended core field names;
the mapping to the original template names is given so nothing is lost.

**Document / PR**

| core field | template field | source | notes |
|---|---|---|---|
| `window` | `overview.window` | `L528` | schema `window` |
| `annotated_count`, `pr_count` | `overview.progress` | `L528` | counts of PRs with ≥1 note / total. Single-PR rebuild: still needed for the header caption. |
| `pr.id`, `pr.repo`, `pr.number`, `pr.slug`, `pr.title`, `pr.summary`, `pr.author`, `pr.state`, `pr.intent` | `sel.*`, `pr.*` | `L441`, `L539`, `L546` | verbatim from schema |
| `pr.stats.{additions,deletions,files}` | `sel.adds/dels/files`, `pr.adds/dels/files` | `L442`, `L543` | |
| `pr.shape.{src,tests,docs,bench}` | input to `shapeSegs` | `L339–341` | core emits **percentages**; client maps to colors |
| `pr.shape_segments[] = {key, pct}` | `sel.shapeSegs`, `pr.shapeSegs` | `L446`, `L544` | core may pre-filter zeros + fix order (src,tests,docs,bench); **no color** |
| `pr.flags[] = {kind, label, note}` | `sel.flags[]` | `L545` | `kind ∈ ok\|under\|over\|risk` |
| `pr.top_flag_kind`, `pr.has_flag` | `pr.hasFlag`, `pr.flagLabel` | `L445` | `topFlag` ordering `risk<over<under<ok` (`L336`) is **semantic** → core |
| `pr.hunk_count` | `diff.hunkCount` | `L552` | |

**Files**

| core field | template field | source |
|---|---|---|
| `file.path`, `file.status`, `file.additions`, `file.deletions`, `file.summary` | `file.path/status/adds/dels/summary` | `L481–482` |
| `file.basename` | short ref, composer label | `L460` |
| `file.ref` (full) = `<prId>/<path>` | `file.onCopyRef` payload | `L461` |
| `file.note_key` = `file\|<prId>\|<path>` | comment lookup | `L458`, `L379` |
| `file.no_hunks` (bool) | `file.noHunks` | `L484` |

**Hunks**

| core field | template field | source |
|---|---|---|
| `hunk.id`, `hunk.header`, `hunk.note` | `hunk.id/header/note` | `L472` |
| `hunk.old_start` (`o`), `hunk.new_start` (`n`) | consumed by `parseHunk` | `L354` |
| `hunk.ref_full` = `<prId>/<path>#<hunkId>` | `hunk.onCopyRef` payload | `L465` |
| `hunk.ref_short` = `<basename>#<hunkId>` | `hunk.ref`, ref label | `L466`, `L474` |
| `hunk.note_key` = `hunk\|<prId>\|<path>\|<hunkId>` | comment lookup | `L464`, `L380` |
| `hunk.impacts[] = {impact_id, target, note}` | `hunk.impacts` | `L473` — **`impact_id` is NEW; required by fix (c)** |

**Diff rows — the core is the ONLY place `body` is parsed.** The client must never see a raw `body` string.

| core field | template field | source |
|---|---|---|
| `hunk.unified[] = {kind, old_n, new_n, sign, text}` | `hunk.unified` | `L362`,`L365`,`L369`,`L374` |
| `hunk.rows[] = {old: {n, text} \| null, new: {n, text} \| null, kind}` | **replaces** `hunk.oldCol` / `hunk.newCol` | **fix (b)** — see §3.2 |
| *(legacy, being replaced)* `hunk.oldCol[]`, `hunk.newCol[]` = `{n, text}` | `L174`, `L182` | `L363`,`L366`,`L370–371`,`L374` |

`kind ∈ 'add' | 'del' | 'ctx'`. Line numbering rules (`L359–L373`), which the core must reproduce exactly:
- Leading/trailing blank lines of `body` are stripped (`L357–358`).
- `+` line → `new_n = n; n++`, no old number.
- `-` line → `old_n = o; o++`, no new number.
- anything else → context: text is `raw.slice(1)` if the first char is a space, otherwise the **whole raw line**
  (`L368`); both `o` and `n` advance.
- Sign glyphs: `'+'`, `'−'` (U+2212), NBSP `' '` for context.

**Impact / graph**

| core field | template field | source |
|---|---|---|
| `impacts[] = {impact_id, target, note, from_hunk_ref_short, from_hunk_ref_full}` | `impact.items` | `L467–470`, `L560` — flattened file→hunk→impact |
| `impact_empty` | `impact.empty` | `L560` |
| `graph.rels[] = {from_label, to_label, label, dashed}` | `graph.rels` | `L505` — ids already resolved to labels |
| `graph.nodes[] = {id, label, group, cx, cy, r}` and `graph.edges[] = {x1,y1,x2,y2,dashed}` and `graph.w/h` | **currently unbound** | `L496–L504`, `L561` — **fix (a)**: the core computes the geometry from `nx`/`ny` × canvas size; the client renders SVG and picks the colors |

**Tab / counts / state inputs** (state itself lives in the client; the core supplies the *inputs*)

| core field | template field | source |
|---|---|---|
| `notes[note_key][] = {id, text, ts}` | `file.comments`, `hunk.comments`, `thread.items` | `L382`, `L485`, `L476`, `L510–516` |
| `note_count_for_pr` | `pr.commentCount`, `tab.notesBadge` | `L383–387`, `L525`, `L568` |
| `thread[] = {scope, target, text, ts, note_key, index}` | `thread.items` | `L515` — sorted newest-first (`L517`) |
| `thread_empty` | `thread.empty` | `L575` |

**Client-owned state (NOT from the core):** `selId`, `diffMode`, `showIntent`, `filterRepo`, `flaggedOnly`,
`search`, `composer`, `composerText`, `tab`, `copiedRef` (`L312`). The *predicates* those states feed
(search-match, repo-match, flagged-match) are semantic and belong in the core if filtering is server-side;
in a single-PR rebuild the left rail's filtering may be a thin client-side pass over core-supplied PR summaries,
but **no diff or annotation logic may leak into it**.

### 2.2 Handler inventory (every interactive element)

| handler | template | impl | effect on state |
|---|---|---|---|
| `onSearch` | `L50` | `L535` | `search = e.target.value` |
| `chip.onClick` | `L53` | `L427` | `filterRepo = r` |
| `onToggleFlagged` | `L55` | `L536` | `flaggedOnly = !flaggedOnly` |
| `pr.onClick` | `L60` | `L389` | `selId=id; composer=null; showIntent=false; tab='graph'` |
| `sel.onNote` | `L93` | `L549` | `openComposer('pr', …)` → `composer`, `composerText=''`, `tab='notes'` |
| `sel.onToggleIntent` | `L112` | `L548` | `showIntent = !showIntent` |
| `onSplit` | `L124` | `L556` | `diffMode='split'` |
| `onUnified` | `L125` | `L557` | `diffMode='unified'` |
| `file.onCopyRef` | `L141` | `L483` → `L401` | clipboard write; `copiedRef=<full>`; auto-clear after 1300 ms |
| `file.onNote` | `L142` | `L486` | `openComposer('file', …)` |
| `hunk.onCopyRef` | `L157` | `L474` → `L401` | as above with hunk ref |
| `hunk.onNote` | `L158` | `L477` | `openComposer('hunk', …)` |
| `onShowImpact` | `L165` | `L559` | `tab='graph'` — **no argument; defect (c)** |
| `imp.onCopyRef` | `L241` | `L469` | clipboard write of the source hunk's full ref |
| `tab.onGraph/onFlags/onNotes` | `L224–226` | `L564` | `tab = 'graph'\|'flags'\|'notes'` |
| `composer.onInput` | `L272` | `L572` | `composerText = e.target.value` |
| `composer.onSave` | `L274` | `L573` → `L393` | append `{text, ts}` to `comments[key]`; persist; clear composer |
| `composer.onCancel` | `L275` | `L573` | `composer=null; composerText=''` |
| `t.onDelete` | `L292` | `L515` → `L407` | remove note by index; drop empty key; persist |

### 2.3 (ii) PRESENTATION fields — the client computes these; the core MUST NOT emit them

Every one of the following is currently baked into `renderVals()` and **must move to the client** in the rebuild.
**No color, background, border, shadow, font-size or px value may cross the core→client boundary.**

| presentation field(s) | current source | client derives from |
|---|---|---|
| `pr.repoColor`, `pr.repoBg`, `sel.repoColor`, `sel.repoBg` | `L322–325`, `L444`, `L539` | `repo` string |
| `pr.stateColor`, `sel.stateColor`, `sel.stateBg` | `L443`, `L541–542` | `state` string |
| `pr.flagColor`; `f.dot/color/bg/border` | `L326–334`, `L445`, `L545` | `flag.kind` |
| `file.statusBg`, `file.statusColor` | `L343–351`, `L481` | `file.status` |
| `seg.color` in every shape bar | `L340` | `shape_segments[].key` |
| `ln.bg`, `ln.color`, `ln.signColor` (all diff rows) | `CC` `L307–310`, `L362–371` | row `kind` (`add`/`del`/`ctx`) |
| `diff.fontSize` | `L419` | `density` prop |
| `diff.splitBg/splitColor/unifiedBg/unifiedColor` | `L553–554` | `isSplit` |
| `filters.flaggedBg/flaggedColor/flaggedBorder`; `chip.bg/color/border` | `L428`, `L531–533` | toggle state |
| `pr.bg`, `pr.border`, `pr.shadow` | `L448` | selection state |
| `tab.*Bg/*Color/*Line` | `L523`, `L565–567` | active tab |
| `t.scopeColor` | `L508`, `L515` | `scope` string |
| `gfill`, `gstroke`, node `fill`/`stroke`/`tx` | `L492–493`, `L499` | node `group` |
| `refLabel` string (`'✓ copied'` / `'ref ' + short`) | `L456` | `copiedRef` state + core-supplied refs |
| `intentToggleLabel`, `notesBadge` | `L547`, `L568` | client state + counts |

> **Boundary rule:** the core emits *kinds, numbers, ids, refs, text, counts and geometry*. The client emits
> *color, size, spacing and label strings*. If a field is a CSS value, it is a client field — no exceptions.

---

## 3. The three known defects

### 3.1 (a) The never-rendered graph nodes — **CONFIRMED**

**Evidence.**

1. `gnodes` is computed at `L496–L500`:
   ```js
   const gnodes = g.nodes.map(nd => {
     const cx = nd.nx * W, cy = nd.ny * H, r = nd.group === 'changed' ? 9 : 7;
     nodeById[nd.id] = { cx, cy };
     return { cx, cy, r, ty: cy + r + 12, label: nd.label, fill: gfill[nd.group] || gfill.uses, stroke: gstroke[nd.group] || 'rgba(0,0,0,0.2)', tx: nd.group === 'changed' ? '#4a463f' : '#7d786f' };
   });
   ```
2. `gedges` is computed at `L501–L504` (`{x1,y1,x2,y2,dash}`).
3. Both are packed into the view model at `L561`:
   `graph: { w: W, h: H, nodes: gnodes, edges: gedges, rels: grels },`
4. **Nothing in the template binds them.** Grep over the template half of the file (L1–L305) for
   `graph.|gnodes|gedges|nodes|edges|cx|cy` returns exactly **one** hit — `L245`:
   ```html
   <sc-for list="{{ graph.rels }}" as="r" hint-placeholder-count="3">
   ```
   which renders the *text* list `from · label · to` (`L246–L250`) built by `grels` (`L505`).
5. **There is no SVG anywhere in the file.**
   `grep -c -E '<svg|<circle|<line\b|<rect|<polyline|<path\b|<text\b|<g\b|viewBox' PR-Review.dc.html` → **`0`**.

**Therefore:** the schema fields `nodes[].nx`, `nodes[].ny`, `nodes[].group` (`schema:67–72`) are computed into
pixel geometry and colors and then **thrown away**. `W = 288, H = 214` (`L491`), `gfill`/`gstroke` (`L492–493`)
and the `r`/`ty`/`tx` derivations (`L497`, `L499`) are all dead code. Only `rels[].from`, `rels[].to`,
`rels[].label` reach the DOM; `rels[].dashed` (`schema:67`) is read at `L503` into `gedges.dash` and likewise
dies (`grels` at `L505` does not carry it).

**Disposition: FIX.** The Impact tab's "Structure" section (`L244–L251`) must become an actual node-link diagram.

*What the fix requires:*
- **Core:** emit `graph.nodes[] = {id, label, group, cx, cy, r}` and `graph.edges[] = {from, to, x1, y1, x2, y2, dashed, label}`
  plus `graph.w`, `graph.h` — i.e. the core does the `nx*W`, `ny*H`, radius and label-offset math (it is layout
  geometry, which is semantic-ish and deterministic; keeping it in the core keeps the CLI client able to describe
  the graph too). **The core must NOT emit `fill`/`stroke`/`tx`** — those are colors (§2.3).
- **Client:** an SVG renderer in the Impact tab: one `<svg viewBox="0 0 {w} {h}">`, `<line>` per edge (with
  `stroke-dasharray="4 4"` when `dashed`), `<circle>` per node, `<text>` label at `y = cy + r + 12`, colors keyed
  off `node.group` via the `gfill`/`gstroke`/`tx` maps quoted in §1.
- Keep the textual `rels` list below the SVG (it is the accessible/CLI-parity rendering).

*What the fix does NOT require:* no layout engine, no force simulation, no graph library, no interactivity, no
new schema fields. `nx`/`ny` are already 0..1 layout coordinates supplied by the annotation author (`schema:67`).

### 3.2 (b) The unaligned split view — **CONFIRMED, and worse than stated**

**Evidence.**

1. `parseHunk` (`L353–L375`) builds **three independent arrays**. The old and new columns are appended to
   *conditionally and asymmetrically*:
   ```js
   if (s === '+') {  … nc.push({ n, text: t, … }); n++; }        // L361–363: pushes to nc ONLY
   else if (s === '-') { … oc.push({ n: o, text: t, … }); o++; } // L364–366: pushes to oc ONLY
   else { … oc.push(…); nc.push(…); o++; n++; }                  // L367–372: pushes to BOTH
   return { unified: uni, oldCol: oc, newCol: nc };               // L374
   ```
   So `oc.length = #context + #deletions` and `nc.length = #context + #additions`. **These are equal only when
   the hunk has equal +/- counts.**
2. The template renders them as **two independent stacks inside a flex row** (`L171–L190`): left `<div>` (`L173`)
   `sc-for hunk.oldCol` (`L174`), right `<div>` (`L181`) `sc-for hunk.newCol` (`L182`). There is **no pairing
   construct** — row *i* of the left column is adjacent to row *i* of the right column only by accident of
   document flow.

**The failure, precisely.** Take hunk `psdata-23 / src/psdata/reader.py / h1` (`L600–L603`). Its body is
1 context + 5 deletions + 6 additions, so `oldCol.length = 6` and `newCol.length = 7`. The columns render:

| visual row | left (oldCol) | right (newCol) |
|---|---|---|
| 1 | `def read_panels…` (ctx) | `def read_panels…` (ctx) |
| 2 | `- out = []` | `+ merged = _coalesce(…)` |
| 3 | `- for off, length in spans:` | `+ buf = {}` |
| … | … | … |
| 7 | *(nothing — column ended)* | `+ return _slice(buf, spans)` |

The left column simply runs out. Every deletion is visually paired with whatever addition happens to occupy the
same ordinal slot — which is *not* the corresponding line. With unequal counts the two sides **stop corresponding
after the first change block**, and there is no gap/filler row to signal it. A reader doing a vimdiff-style walk
(which the toolbar copy at `L127` explicitly promises: *"side-by-side pairs, same shape as your vimdiff walk"*)
is misled.

**The wrap check — the second, deeper failure.** The row text cells **do wrap**:

- `L177` (old column): `<span style="flex:1;white-space:pre-wrap;word-break:break-word;padding:1px 10px 1px 0;color:{{ ln.color }}">`
- `L185` (new column): identical.

`white-space:pre-wrap` + `word-break:break-word` inside `flex:1;min-width:0` (`L173`, `L181`) means a long line
**wraps to N visual lines**, and each column's total height is the sum of its own rows' heights. **Therefore even
a perfectly index-padded pair of arrays would drift**: if line 12 wraps to 2 lines on the left but 1 on the right,
every subsequent pair on that hunk is off by one line-height. Padding the data is necessary but **not sufficient**.

**Disposition: FIX. The fix must be a ROW-PAIRED DOM, not merely padded data.**

*Required DOM shape* — one flex row per pair, both cells inside the same row box, so the row box's height is
`max(leftHeight, rightHeight)` and the two sides can never drift:

```html
<div class="hunk-split">                          <!-- was L172: display:flex -->
  <!-- one of these PER PAIRED ROW -->
  <div class="drow">                              <!-- display:flex; the row box -->
    <span class="gutter old">{old.n}</span>       <!-- flex:none; width:40px; text-align:right; padding:1px 9px; color:#c0b8a9; user-select:none -->
    <span class="cell old">{old.text}</span>      <!-- flex:1 1 0; min-width:0; white-space:pre-wrap; word-break:break-word -->
    <span class="gutter new">{new.n}</span>       <!-- same as old gutter -->
    <span class="cell new">{new.text}</span>      <!-- same as old cell -->
  </div>
</div>
```
- The column divider that was `border-right:1px solid rgba(0,0,0,0.08)` on the left column (`L173`) becomes
  `border-left:1px solid rgba(0,0,0,0.08)` on the **new-side gutter** of every row (or a single absolutely
  positioned rule) — the two columns no longer exist as boxes, so the rule must live on the row.
- Backgrounds (`ln.bg`) move from the row to the **cell+gutter pair**: `add` tint on the new side, `del` tint on
  the old side, transparent on context. A filler side (`null`) gets a neutral "absent" background
  (recommended: `rgba(0,0,0,0.02)`) and an empty gutter — never a copied line number.
- Both cells must keep `flex:1 1 0; min-width:0` so the 50/50 split survives long lines, and both keep
  `white-space:pre-wrap; word-break:break-word` (soft-wrapping is the intended behavior; the row box absorbs it).

*Implied core-side row model* — the core emits paired rows and the client never pairs anything:

```
hunk.rows[] = {
  kind: 'ctx' | 'del' | 'add' | 'change',   # 'change' = a del paired with an add
  old:  { n: <int>, text: <str> } | null,   # null => filler on the old side
  new:  { n: <int>, text: <str> } | null    # null => filler on the new side
}
```
Pairing rule the core must implement: walk the hunk body; accumulate a run of consecutive `-` lines and the run of
consecutive `+` lines that follows; zip them index-wise into `change` rows; emit the surplus of the longer run as
rows with `null` on the short side; emit context lines as rows with both sides populated and identical text.
`hunk.unified[]` (§2.1) stays as-is — it is already correct.

### 3.3 (c) The no-arg `onShowImpact` stub — **CONFIRMED**

**Evidence.** Two occurrences in the entire file:

- `L165` (the button, in the hunk's ripple-chip row):
  ```html
  <button onClick="{{ onShowImpact }}" title="See the full ripple note in the Impact panel" …>ripple → {{ imp.target }} ↗</button>
  ```
  It is bound to the **root-level** `onShowImpact`, not to `imp.onShowImpact` — the loop variable `imp` (`L164`)
  is used only for the label. **No argument is passed, and none can be: there is no per-item handler.**
- `L559` (the handler):
  ```js
  onShowImpact: () => this.setState({ tab: 'graph' }),
  ```

**What is lost.** The click carries *zero* identity. The handler knows only "some ripple chip was clicked", not
**which** impact, which hunk it came from, or which file. Consequences:

- The Impact tab (`L235`, `impact.items`) is a **flat list of every impact across every hunk of every file** of the
  selected PR (`L467–L470`). For `psdata-23` that is already several cards; for a large PR it is a long scroll.
  Clicking `ripple → pscalib/loader.py ↗` dumps the reader at the top of that list with no selection, no scroll,
  no highlight. The user must re-find, by eye, the card they just clicked.
- The promise in the button's own `title` — *"See the full ripple note in the Impact panel"* — is not kept: it
  shows the panel, not *the* note.
- `impactList` items (`L467–470`) have **no id field** at all (`{ target, note, fromShort, refLabel, onCopyRef }`),
  so even a handler that *wanted* an argument has nothing stable to pass. This is the root cause.

**Disposition: FIX.**

*What the fix requires:*
1. **Core:** give every impact a stable identity. Emit `impact_id` (recommended:
   `<pr_id>/<file_path>#<hunk_id>/<impact_index>`) on **both** `hunk.impacts[]` (§2.1) and the flattened
   `impacts[]` list, so the chip and the card refer to the same key. Also emit `from_hunk_ref_full` /
   `from_hunk_ref_short` on the flattened item (already present as `fromShort`, `L468`).
2. **Client state:** add `selectedImpactId` alongside `tab` (`L312`).
3. **Client handler:** `onShowImpact(impactId)` → `setState({ tab: 'graph', selectedImpactId: impactId })`.
   Bind it per-item — `onClick="{{ imp.onShowImpact }}"` — so the loop variable's identity is captured.
4. **Right rail:** the Impact tab must (a) render each card with `id="impact-<impact_id>"`, (b) `scrollIntoView`
   the selected card after the tab switch, and (c) visually mark it as selected (recommended: swap the card's
   `border-left:3px solid oklch(0.6 0.09 250)` (`L236`) for a stronger token and add a brief highlight — a client
   presentation choice, not a core one).
5. Clearing: selecting a different PR (`select()`, `L389`) must reset `selectedImpactId` to `null`, exactly as it
   already resets `composer`/`showIntent`/`tab`.

*What the fix does NOT require:* no schema change (impacts already exist at `schema:46–51`; the id is *derived*
from position), no new endpoint, no routing.

---

## 4. Conformance table (skeleton)

`implementing file:line` is left as **TODO** for the implementer. `status` is one of
`pending | done | declined — DESIGN.md#<anchor>`.

| region/defect | source lines | implementing file:line | status |
|---|---|---|---|
| R0 · Global chrome (reset, fonts, palette, shell) | `L14–L28`, `L46` | TODO | pending |
| R1 · App header (window, shape legend, progress) | `L30–L44` | TODO | pending |
| R2 · Left rail — search input | `L50` | TODO | pending |
| R3 · Left rail — repo chips + flagged filter | `L51–L56` | TODO | pending |
| R4 · Left rail — PR cards (shape bars, note counts) | `L58–L82` | TODO | pending |
| R5 · PR header — identity row (+ Note on PR) | `L87–L94` | TODO | pending |
| R6 · PR header — title + summary | `L95–L96` | TODO | pending |
| R7 · PR header — stats, shape bar, flag pills, intent toggle | `L97–L113` | TODO | pending |
| R8 · PR header — intent panel (collapsible) | `L114–L119` | TODO | pending |
| R9 · Diff toolbar (split/unified, hunk+file count) | `L122–L130` | TODO | pending |
| R10 · Diff body — file section header (status, copy-ref, +note) | `L133–L143` | TODO | pending |
| R11 · Diff body — file summary + file-level notes | `L144–L150` | TODO | pending |
| R12 · Diff body — hunk card header (copy-ref, +note) | `L152–L159` | TODO | pending |
| R13 · Diff body — hunk note + ripple chips | `L160–L169` | TODO | pending |
| R14 · Diff body — split view | `L171–L190` | TODO | pending |
| R15 · Diff body — unified view | `L191–L204` | TODO | pending |
| R16 · Diff body — hunk-level reviewer notes | `L206–L211` | TODO | pending |
| R17 · Diff body — collapsed-diff placeholder | `L214–L216` | TODO | pending |
| R18 · Right rail — tab bar (Impact/Flags/Notes + badge) | `L222–L227` | TODO | pending |
| R19 · Right rail — Impact tab (ripple cards + Structure) | `L230–L252` | TODO | pending |
| R20 · Right rail — Flags tab | `L254–L266` | TODO | pending |
| R21 · Right rail — Notes tab (composer + thread) | `L268–L297` | TODO | pending |
| **D-a · Never-rendered graph nodes** (`nx`/`ny`/`group` dead; `gnodes`/`gedges` packed, never bound; zero SVG elements) | computed `L491–L504`, packed `L561`, only `graph.rels` bound `L245`; `grep -c '<svg\|<circle\|<line'` → `0` | TODO | pending |
| **D-b · Unaligned split view** (independent `oldCol`/`newCol`; wrapping cells compound the drift) | `parseHunk` `L353–L375`; template `L171–L190`; wrap CSS `L177`, `L185` | TODO | pending |
| **D-c · No-arg `onShowImpact` stub** (impact identity lost; `impactList` items have no id) | button `L165`; handler `L559`; item shape `L467–L470` | TODO | pending |

### Extra findings (not in the acceptance list, worth a row)

| finding | source lines | implementing file:line | status |
|---|---|---|---|
| X-1 · Ripple chips are nested inside `sc-if hunk.note`, so a hunk with impacts but no note shows no chips | `L160`–`L169` | TODO | pending |
| X-2 · `rels[].dashed` (`schema:67`) is read into `gedges.dash` (`L503`) but `grels` (`L505`) drops it — dashed edges are unrepresentable in the text list | `L503`, `L505`, `L245–L250` | TODO | pending |
| X-3 · Reviewer notes persist **only** to `localStorage['prr-comments-v1']` — fails `done_when[4]` (durable file on disk) | `L316`, `L320` | TODO | pending |
| X-4 · Google Fonts are fetched from the network at runtime — fails `done_when[7]` (vendor locally) | `L11–L13` | TODO | pending |
