// annotated-diff — web client (R0–R21 of reference/UI-SPEC.md)
//
// THE BOUNDARY (DESIGN.md#decision-c-boundary):
//   This file owns PIXELS AND KEYSTROKES ONLY. It contains no diff parsing, no
//   sign-sniffing, no line-number arithmetic and no annotation logic. Every
//   structural fact — typed rows, hunk ids, impact ids, note keys, refs, graph
//   geometry — arrives already computed in view.json from
//   annotated_diff.view.build_view(). If something structural is missing here,
//   the CORE must grow it; this file must not.
//
// NO COLORS LIVE HERE. Every visual decision is expressed as a class name or a
// data-* attribute that style.css keys off:
//
//   <html data-density="comfortable|compact">        diff font size (R14/R15)
//   #app[data-mode="split"|"unified"]                which projection is visible (R9)
//   #right-rail[data-tab="impact"|"flags"|"notes"]   which panel is visible (R18)
//   .chip[aria-pressed]                              repo chip / flagged toggle (R3)
//   .pr-card[aria-selected]                          selected PR (R4)
//   .repo-badge[data-repo]                           repoStyle() hue map
//   .state-pill[data-state]  .pr-state[data-state]   merged/closed/other
//   .flag-pill[data-kind] .flag-card[data-kind] .flag-dot[data-kind]   ok|under|over|risk
//   .status-chip[data-status]                        added|modified|deleted|renamed
//   .seg[data-key] (.seg-src/.seg-tests/.seg-docs/.seg-bench)   shape bars + legend
//   .drow[data-kind] / .dside[data-kind] / .uline[data-kind]    add|del|ctx|change
//   .dside[data-absent="true"]                       split filler side (never a fake number)
//   .copy-ref[data-copied="true"]                    1300 ms "✓ copied" feedback
//   .impact-card[data-selected="true"]               R19 selection (defect (c))
//   .g-node[data-group] / .g-edge[data-dashed]       R19 SVG graph (defect (a))
//   .thread-item .scope[data-scope]                  PR|FILE|HUNK
//
// NETWORK: one same-origin GET of ./view.json, and POST/DELETE on ./api/notes.
// Nothing else. No CDN, no fonts, no beacons.

const VIEW_URL = 'view.json';
const NOTES_API = 'api/notes';
const COPIED_MS = 1300; // L401–406

// --------------------------------------------------------------------------
// props (L305) — overridable from the query string, no build step required
// --------------------------------------------------------------------------
const qs = new URLSearchParams(location.search);
const PROPS = {
  diffDefault: qs.get('diff') === 'unified' ? 'unified' : 'split',
  density: qs.get('density') === 'compact' ? 'compact' : 'comfortable',
  showLineNumbers: qs.get('nums') !== '0',
};

// --------------------------------------------------------------------------
// client state (L312) — none of this is semantic; all of it is UI memory
// --------------------------------------------------------------------------
const state = {
  doc: null,
  selId: null,
  diffMode: PROPS.diffDefault,
  showIntent: false,
  filterRepo: 'all',
  flaggedOnly: false,
  search: '',
  composer: null, // {scope, prId, path, hunk, label, key}
  composerText: '',
  saving: false,
  composerError: null,
  tab: 'impact', // the original's key for this tab is 'graph' (L562); the DOM calls it impact
  copiedRef: null,
  selectedImpactId: null, // defect (c)
  loadError: null,
};

// --------------------------------------------------------------------------
// tiny helpers (pixels only)
// --------------------------------------------------------------------------
const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

const html = (strings, ...vals) =>
  strings.reduce((out, s, i) => out + s + (i < vals.length ? String(vals[i] ?? '') : ''), '');

/** The selected PR object, straight out of the core's document. */
function sel() {
  const prs = state.doc?.prs ?? [];
  return prs.find((p) => p.id === state.selId) ?? prs[0] ?? null;
}

/** Left-rail predicate. Pure UI filtering over core-supplied summaries (UI-SPEC §2.1). */
function visiblePrs() {
  const q = state.search.trim().toLowerCase();
  return (state.doc?.prs ?? []).filter((p) => {
    if (state.filterRepo !== 'all' && p.repo !== state.filterRepo) return false;
    if (state.flaggedOnly && !p.flagged) return false; // `flagged` is computed by the core
    if (!q) return true;
    return `${p.title} ${p.summary} ${p.slug}`.toLowerCase().includes(q);
  });
}

function fmtTs(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return String(ts);
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** refLabel() (L456): the copy button's own label is client state, not core data. */
function refLabel(full, short) {
  return state.copiedRef === full ? '✓ copied' : `ref ${short}`;
}

// --------------------------------------------------------------------------
// render — regions are rebuilt in place; nothing here is incremental-clever
// --------------------------------------------------------------------------
function render(parts) {
  const all = !parts;
  const want = (p) => all || parts.includes(p);
  if (want('left')) renderLeftRail();
  if (want('header')) renderPrHeader();
  if (want('toolbar')) renderToolbar();
  if (want('diff')) renderDiffBody();
  if (want('right')) renderRightRail();
}

// ===================== R1 · app header =====================
function renderOverview() {
  const d = state.doc;
  $('window-caption').textContent = d.window ?? '';
  $('progress-caption').textContent = `${d.annotated_count}/${d.pr_count} annotated`;
}

// ===================== R2 · R3 · R4 — left rail =====================
function renderLeftRail() {
  const repos = ['all', ...new Set((state.doc.prs ?? []).map((p) => p.repo))];
  $('repo-chips').innerHTML = repos
    .map(
      (r) => html`<button class="chip" type="button" data-repo-filter="${esc(r)}"
        aria-pressed="${state.filterRepo === r}">${esc(r)}</button>`
    )
    .join('');

  $('flagged-toggle').setAttribute('aria-pressed', String(state.flaggedOnly));

  const cards = visiblePrs().map((p) => {
    const flagged = p.has_flag && p.top_flag;
    return html`
      <button class="pr-card" type="button" data-pr="${esc(p.id)}"
              aria-selected="${p.id === state.selId}">
        <span class="pr-card-top">
          <span class="repo-badge" data-repo="${esc(p.repo)}">${esc(p.repo)}</span>
          <span class="pr-number">#${esc(p.number)}</span>
          <span class="pr-state" data-state="${esc(p.state)}">${esc(p.state)}</span>
          ${flagged
            ? html`<i class="flag-dot" data-kind="${esc(p.top_flag.kind)}"
                      title="${esc(p.top_flag.label)}"></i>`
            : ''}
        </span>
        <span class="pr-title">${esc(p.title)}</span>
        <span class="pr-summary">${esc(p.summary)}</span>
        <span class="pr-stats">
          <span class="stat-add">+${esc(p.stats.additions)}</span>
          <span class="stat-del">−${esc(p.stats.deletions)}</span>
          <span class="stat-files">${esc(p.stats.files)}f</span>
          <span class="shape-bar shape-bar-sm">${shapeSegsHtml(p.shape_segments)}</span>
          ${p.note_count_for_pr
            ? html`<span class="note-count">${esc(p.note_count_for_pr)}✎</span>`
            : ''}
        </span>
      </button>`;
  });

  $('pr-list').innerHTML =
    cards.join('') || html`<p class="rail-empty">No PR matches this filter.</p>`;
}

/** Shape bar segments. Core gives {key, pct, title}; the width is data, the color is a class. */
function shapeSegsHtml(segs) {
  return (segs ?? [])
    .map(
      (s) => html`<i class="seg seg-${esc(s.key)}" data-key="${esc(s.key)}"
        style="width:${esc(s.pct)}%" title="${esc(s.title)}"></i>`
    )
    .join('');
}

// ===================== R5 · R6 · R7 · R8 — PR header =====================
function renderPrHeader() {
  const p = sel();
  if (!p) {
    $('pr-header').innerHTML = '';
    return;
  }
  $('pr-header').innerHTML = html`
    <!-- R5 identity -->
    <div class="pr-identity">
      <span class="repo-badge" data-repo="${esc(p.repo)}">${esc(p.repo)}</span>
      <span class="pr-number">#${esc(p.number)}</span>
      <span class="state-pill" data-state="${esc(p.state)}">${esc(p.state)}</span>
      <span class="pr-author">${esc(p.author)}</span>
      <span class="spacer"></span>
      <button class="btn-note btn-note-pr" type="button" data-note-scope="pr">＋ Note on PR</button>
    </div>

    <!-- R6 title + summary -->
    <h1 class="pr-h1">${esc(p.title)}</h1>
    <p class="pr-lede">${esc(p.summary)}</p>

    <!-- R7 stats · shape · flags · intent toggle -->
    <div class="pr-meta">
      <span class="stat-add">+${esc(p.stats.additions)}</span>
      <span class="stat-del">−${esc(p.stats.deletions)}</span>
      <span class="stat-files">${esc(p.stats.files)} files</span>
      <span class="shape-bar shape-bar-lg">${shapeSegsHtml(p.shape_segments)}</span>
    </div>
    <div class="flag-pills">
      ${(p.flags ?? [])
        .map(
          (f) => html`<span class="flag-pill" data-kind="${esc(f.kind)}" title="${esc(f.note)}">
            <i class="flag-dot" data-kind="${esc(f.kind)}"></i>${esc(f.label)}</span>`
        )
        .join('')}
      <span class="spacer"></span>
      <button class="intent-toggle" type="button" data-toggle-intent
        aria-expanded="${state.showIntent}">${state.showIntent ? 'hide intent' : 'read full intent'}</button>
    </div>

    <!-- R8 intent panel — the PR body VERBATIM. Never truncated, never reflowed. -->
    ${state.showIntent
      ? html`<div class="intent-panel">
          <div class="intent-caption">Intent · PR body verbatim</div>
          <pre class="intent-body">${esc(p.intent)}</pre>
        </div>`
      : ''}
  `;
}

// ===================== R9 — diff toolbar =====================
function renderToolbar() {
  const p = sel();
  $('app').dataset.mode = state.diffMode; // pure client state — no refetch, ever
  $('btn-split').setAttribute('aria-pressed', String(state.diffMode === 'split'));
  $('btn-unified').setAttribute('aria-pressed', String(state.diffMode === 'unified'));
  $('hunk-meter').textContent = p ? `${p.hunk_count} hunks · ${p.stats.files} files` : '';
}

// ===================== R10–R17 — diff body =====================
function renderDiffBody() {
  const p = sel();
  if (!p) {
    $('diff-body').innerHTML = '';
    return;
  }
  $('diff-body').innerHTML = (p.files ?? []).map((f) => fileSectionHtml(p, f)).join('');
}

function fileSectionHtml(p, f) {
  return html`
    <section class="file-section" data-path="${esc(f.path)}">
      <!-- R10 file header -->
      <div class="file-head">
        <span class="file-path">${esc(f.path)}</span>
        <span class="status-chip" data-status="${esc(f.status)}">${esc(f.status)}</span>
        <span class="stat-add">+${esc(f.additions)}</span>
        <span class="stat-del">−${esc(f.deletions)}</span>
        <span class="spacer"></span>
        <button class="copy-ref" type="button" data-ref="${esc(f.ref)}"
                data-copied="${state.copiedRef === f.ref}"
                title="Copy this file's reference for Claude Code">${esc(refLabel(f.ref, f.basename))}</button>
        <button class="btn-note" type="button" data-note-scope="file"
                data-path="${esc(f.path)}">＋ note</button>
      </div>

      <!-- R11 file summary + file-level reviewer notes -->
      ${f.summary ? html`<p class="file-summary">${esc(f.summary)}</p>` : ''}
      ${(f.notes ?? []).map((n) => noteCardHtml(n, 'file')).join('')}

      <!-- R12–R16 hunks -->
      ${(f.hunks ?? []).map((h) => hunkHtml(p, f, h)).join('')}

      <!-- R17 collapsed-diff placeholder -->
      ${f.no_hunks
        ? html`<div class="diff-collapsed">diff collapsed · ${esc(f.additions)} additions,
            ${esc(f.deletions)} deletions</div>`
        : ''}
    </section>`;
}

function noteCardHtml(n, scope) {
  return html`<div class="note-card" data-scope="${esc(scope)}" data-status="${esc(n.status)}"
      ${n.stale ? 'data-stale="true"' : ''}>
    <div class="note-caption">your note · ${esc(scope)}${n.stale ? ' · anchor moved' : ''}</div>
    <div class="note-text">${esc(n.text)}</div>
  </div>`;
}

function hunkHtml(p, f, h) {
  return html`
    <div class="hunk-card" data-hunk="${esc(h.id)}">
      <!-- R12 hunk header -->
      <div class="hunk-head">
        <span class="hunk-header-text">${esc(h.header)}</span>
        <span class="spacer"></span>
        <button class="copy-ref" type="button" data-ref="${esc(h.ref_full)}"
                data-copied="${state.copiedRef === h.ref_full}"
                title="Copy this hunk's reference for Claude Code">${esc(refLabel(h.ref_full, h.ref_short))}</button>
        <button class="btn-note" type="button" data-note-scope="hunk"
                data-path="${esc(f.path)}" data-hunk="${esc(h.id)}">＋ note</button>
      </div>

      <!-- R13 hunk note + ripple chips.
           X-1: the chips are SIBLINGS of the note, not children of it — a hunk with
           impacts but no note still shows every chip. -->
      ${h.note || (h.impacts ?? []).length
        ? html`<div class="hunk-annot">
            ${h.note ? html`<p class="hunk-note">${esc(h.note)}</p>` : ''}
            ${(h.impacts ?? []).length
              ? html`<div class="ripple-row">
                  ${h.impacts
                    .map(
                      (imp) => html`<button class="ripple-chip" type="button"
                        data-impact="${esc(imp.impact_id)}"
                        title="See the full ripple note in the Impact panel">ripple → ${esc(imp.target)} ↗</button>`
                    )
                    .join('')}
                </div>`
              : ''}
          </div>`
        : ''}

      <!-- R14 split · R15 unified. BOTH are rendered from their OWN core projection;
           neither is reconstructed from the other. #app[data-mode] shows one. -->
      ${splitHtml(h)}
      ${unifiedHtml(h)}

      <!-- R16 hunk-level reviewer notes -->
      ${(h.notes ?? []).map((n) => noteCardHtml(n, 'hunk')).join('')}
    </div>`;
}

/**
 * R14 / defect (b) — ONE FLEX ROW BOX PER PAIR.
 *
 * `h.rows` is the core's row-paired model: {kind, old:{n,text}|null, new:{n,text}|null}.
 * Both cells of a pair live inside the SAME .drow, so the row's height is the max of its
 * two sides and a soft-wrap on either side cannot drift the columns apart. There are no
 * column boxes here — that is precisely the original's bug (two independent sc-for stacks).
 * A null side is an explicit filler: no line number, no copied text, data-absent="true".
 */
function splitHtml(h) {
  const nums = PROPS.showLineNumbers;
  // The side (.dside-old / .dside-new) is what carries old-vs-new identity, data-kind and
  // data-absent; the gutter and the cell inherit all of it from the box they live in, so
  // style.css reaches them as `.dside-old .dcell` and they need no modifier of their own.
  const side = (cell) => html`
    <span class="dgutter" data-absent="${!cell}"
      ${nums ? '' : 'hidden'}>${cell ? esc(cell.n) : ''}</span>
    <span class="dcell" data-absent="${!cell}">${cell ? esc(cell.text) : ''}</span>`;

  const rows = (h.rows ?? [])
    .map(
      (r) => html`<div class="drow" data-kind="${esc(r.kind)}">
        <span class="dside dside-old" data-kind="${esc(r.kind)}" data-absent="${!r.old}"
          >${side(r.old)}</span>
        <span class="dside dside-new" data-kind="${esc(r.kind)}" data-absent="${!r.new}"
          >${side(r.new)}</span>
      </div>`
    )
    .join('');
  return html`<div class="hunk-split">${rows}</div>`;
}

/** R15 — the core's own unified[] projection. `sign` and `kind` are core-supplied. */
function unifiedHtml(h) {
  const nums = PROPS.showLineNumbers;
  const rows = (h.unified ?? [])
    .map(
      (ln) => html`<div class="uline" data-kind="${esc(ln.kind)}">
        <span class="ugutter" ${nums ? '' : 'hidden'}>${esc(ln.old_n ?? '')}</span>
        <span class="ugutter" ${nums ? '' : 'hidden'}>${esc(ln.new_n ?? '')}</span>
        <span class="usign" data-kind="${esc(ln.kind)}">${esc(ln.sign)}</span>
        <span class="dcell">${esc(ln.text)}</span>
      </div>`
    )
    .join('');
  return html`<div class="hunk-unified">${rows}</div>`;
}

// ===================== R18–R21 — right rail =====================
function renderRightRail() {
  const p = sel();
  const rail = $('right-rail');
  rail.dataset.tab = state.tab;
  for (const b of rail.querySelectorAll('.tabbar button[data-tab]')) {
    b.setAttribute('aria-selected', String(b.dataset.tab === state.tab));
  }
  for (const s of rail.querySelectorAll('.panel')) {
    s.hidden = s.id !== `panel-${state.tab}`;
  }
  const badge = p?.note_count_for_pr ?? 0;
  $('notes-badge').textContent = badge ? `· ${badge}` : '';

  if (!p) return;
  renderImpactPanel(p);
  renderFlagsPanel(p);
  renderNotesPanel(p);

  if (state.tab === 'impact' && state.selectedImpactId) {
    const card = $(`impact-${state.selectedImpactId}`);
    if (card) card.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
}

// R19 — Impact tab: ripple cards + the SVG graph (defect (a)) + the rels list
function renderImpactPanel(p) {
  const items = p.impacts ?? [];
  $('panel-impact').innerHTML = html`
    <div class="panel-caption">Ripple · what this change touches</div>
    ${p.impact_empty
      ? html`<p class="impact-empty">No cross-file impact flagged for this PR — the changes stay local.</p>`
      : items
          .map(
            (imp) => html`
              <div class="impact-card" id="impact-${esc(imp.impact_id)}"
                   data-impact="${esc(imp.impact_id)}"
                   data-selected="${state.selectedImpactId === imp.impact_id}">
                <div class="impact-target">→ ${esc(imp.target)}</div>
                <div class="impact-note">${esc(imp.note)}</div>
                <button class="copy-ref" type="button" data-ref="${esc(imp.from_hunk_ref_full)}"
                        data-copied="${state.copiedRef === imp.from_hunk_ref_full}"
                        title="Copy the source hunk's reference for Claude Code"
                  >${state.copiedRef === imp.from_hunk_ref_full
                    ? '✓ copied'
                    : `from ${esc(imp.from_hunk_ref_short)}`}</button>
              </div>`
          )
          .join('')}

    <div class="panel-caption panel-caption-structure">Structure</div>
    ${graphSvg(p.graph)}
    <div>
      ${(p.graph?.rels ?? [])
        .map(
          (r) => html`<div class="rel-row" data-dashed="${!!r.dashed}">
            <span class="rel-node">${esc(r.from_label)}</span>
            <span class="rel-label">${esc(r.label)}${r.dashed ? ' (indirect)' : ''}</span>
            <span class="rel-node">${esc(r.to_label)}</span>
          </div>`
        )
        .join('')}
    </div>`;
}

/**
 * Defect (a) — THE MISSING RENDERER.
 *
 * The original computed node positions and edge endpoints and then bound none of them:
 * zero <svg> elements in 804 lines. The core hands us finished geometry
 * (w/h/cx/cy/r/label_y and x1,y1,x2,y2,dashed); drawing it is pure presentation.
 * Colors come from .g-node[data-group] / .g-edge in style.css — none from here.
 */
function graphSvg(g) {
  if (!g || !(g.nodes ?? []).length) return '';
  const edges = (g.edges ?? [])
    .map(
      (e) => html`<line class="g-edge" data-dashed="${!!e.dashed}"
        x1="${e.x1}" y1="${e.y1}" x2="${e.x2}" y2="${e.y2}"><title>${esc(e.label ?? '')}</title></line>`
    )
    .join('');
  const nodes = (g.nodes ?? [])
    .map(
      (n) => html`<g class="g-node" data-group="${esc(n.group)}">
        <circle class="g-dot" data-group="${esc(n.group)}" cx="${n.cx}" cy="${n.cy}" r="${n.r}">
          <title>${esc(n.label)}${n.path ? ` · ${esc(n.path)}` : ''}</title>
        </circle>
        <text class="g-label" data-group="${esc(n.group)}" x="${n.cx}" y="${n.label_y}"
          text-anchor="middle">${esc(n.label)}</text>
      </g>`
    )
    .join('');
  // two bare <g> wrappers, for paint order only: every edge is drawn under every node.
  return html`<svg class="structure-graph" viewBox="0 0 ${g.w} ${g.h}"
    width="100%" role="img" aria-label="Structure graph of the files this PR touches">
    <g>${edges}</g><g>${nodes}</g></svg>`;
}

// R20 — Flags tab
function renderFlagsPanel(p) {
  $('panel-flags').innerHTML = html`
    <div class="panel-caption">Review signals</div>
    ${(p.flags ?? []).length
      ? p.flags
          .map(
            (f) => html`<div class="flag-card" data-kind="${esc(f.kind)}">
              <div class="flag-card-head">
                <i class="flag-dot" data-kind="${esc(f.kind)}"></i>
                <span class="flag-label" data-kind="${esc(f.kind)}">${esc(f.label)}</span>
                <span class="flag-kind" data-kind="${esc(f.kind)}">${esc(f.kind)}</span>
              </div>
              <div class="flag-note">${esc(f.note)}</div>
            </div>`
          )
          .join('')
      : html`<p class="impact-empty">No review signals on this PR.</p>`}`;
}

// R21 — Notes tab: composer + thread. The note's home is notes.jsonl ON DISK.
function renderNotesPanel(p) {
  const c = state.composer;
  $('panel-notes').innerHTML = html`
    ${c
      ? html`<div class="composer" data-saving="${state.saving}">
          <div class="composer-caption">Adding note · ${esc(c.label)}</div>
          <textarea id="composer-text" class="composer-text" rows="4"
            placeholder="What does this remind you to check?"
            ${state.saving ? 'disabled' : ''}>${esc(state.composerText)}</textarea>
          ${state.composerError
            ? html`<div class="composer-error" role="alert">${esc(state.composerError)}</div>`
            : ''}
          <div class="composer-actions">
            <button id="composer-save" class="btn-save" type="button" ${state.saving ? 'disabled' : ''}
              >${state.saving ? 'saving…' : 'Save note'}</button>
            <button id="composer-cancel" class="btn-cancel" type="button" ${state.saving ? 'disabled' : ''}
              >Cancel</button>
          </div>
        </div>`
      : html`<div class="composer-idle">
          Click <span class="mono">＋ note</span> on the PR, a file, or a hunk to attach a reminder here.
        </div>`}

    <div class="panel-caption">Your notes on this PR</div>
    ${p.thread_empty
      ? html`<p class="thread-empty">No notes yet.</p>`
      : (p.thread ?? [])
          .map(
            (t) => html`<div class="thread-item" data-note-id="${esc(t.id)}"
                 data-status="${esc(t.status)}" ${t.stale ? 'data-stale="true"' : ''}>
              <div class="thread-head">
                <span class="scope" data-scope="${esc(t.scope)}">${esc(t.scope)}</span>
                <span class="thread-target">${esc(t.target)}</span>
                <span class="thread-ts">${esc(fmtTs(t.ts))}</span>
                <span class="spacer"></span>
                <button class="btn-delete" type="button" data-delete-note="${esc(t.id)}"
                        title="Delete this note">✕</button>
              </div>
              ${t.status && t.status !== 'open'
                ? html`<div class="thread-status" data-status="${esc(t.status)}">${esc(t.status)}${
                    t.acted_note ? html` · ${esc(t.acted_note)}` : ''
                  }</div>`
                : ''}
              <div class="thread-text">${esc(t.text)}</div>
            </div>`
          )
          .join('')}
    <div id="thread-error" class="thread-error" role="alert" hidden></div>`;
}

// --------------------------------------------------------------------------
// handlers (UI-SPEC §2.2)
// --------------------------------------------------------------------------
function selectPr(id) {
  // L389: selecting a PR resets the composer, collapses intent, and returns to Impact.
  state.selId = id;
  state.composer = null;
  state.composerText = '';
  state.composerError = null;
  state.showIntent = false;
  state.tab = 'impact';
  state.selectedImpactId = null;
  render();
}

function openComposer(scope, { path = null, hunk = null, label }) {
  // L390–392: opening any composer force-switches the right rail to Notes.
  const p = sel();
  state.composer = { scope, prId: p.id, path, hunk, label };
  state.composerText = '';
  state.composerError = null;
  state.tab = 'notes';
  render(['right']);
  $('composer-text')?.focus();
}

function composerLabel(scope, f, h) {
  const p = sel();
  if (scope === 'pr') return `${p.repo}#${p.number}`;
  if (scope === 'file') return f.basename;
  return `${f.basename} · ${h.header}`;
}

/** defect (c) — the chip now carries the impact's document-unique id. */
function showImpact(impactId) {
  state.tab = 'impact';
  state.selectedImpactId = impactId;
  render(['right']); // renderRightRail scrolls the selected card into view
}

async function copyRef(ref) {
  try {
    await navigator.clipboard.writeText(ref);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = ref;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand('copy');
    } catch {
      /* clipboard unavailable; the button simply will not flash */
    }
    ta.remove();
  }
  state.copiedRef = ref;
  render(['diff', 'right']);
  setTimeout(() => {
    if (state.copiedRef !== ref) return;
    state.copiedRef = null;
    render(['diff', 'right']);
  }, COPIED_MS);
}

// --------------------------------------------------------------------------
// THE RETURN LEG — a note reaches a durable file on disk, or it does not exist.
// Never the browser's own storage. A failed POST must never look like a saved note.
// --------------------------------------------------------------------------
async function saveComposer() {
  const c = state.composer;
  const text = state.composerText.trim();
  if (!c || !text) {
    // empty text cancels silently (L393-400)
    state.composer = null;
    state.composerText = '';
    render(['right']);
    return;
  }

  state.saving = true;
  state.composerError = null;
  render(['right']);

  const payload = { pr: c.prId, scope: c.scope, text };
  if (c.path) payload.path = c.path;
  if (c.hunk) payload.hunk = c.hunk;

  let res, body;
  try {
    res = await fetch(NOTES_API, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    });
    body = await res.json().catch(() => ({}));
  } catch (e) {
    state.saving = false;
    state.composerError = `Not saved — the note never reached disk (${e.message}). Your text is still here; try again.`;
    render(['right']);
    return;
  }

  if (!res.ok || !body?.note) {
    state.saving = false;
    state.composerError =
      (body && body.error) ||
      `Not saved — the server refused the note (HTTP ${res.status}). Your text is still here.`;
    render(['right']);
    return;
  }

  // 201: it is on disk. The ONLY way the new note enters this client's model is by
  // re-reading the core's document — the fold, the counts, the thread order and the
  // note's placement are all the CORE's answer. This client never splices, never
  // counts, never orders. If the re-read fails we say so; we do not invent a model.
  const fresh = await reload();

  state.saving = false;
  state.composer = null;
  state.composerText = '';
  state.composerError = null;
  state.tab = 'notes';
  render();
  if (!fresh) {
    threadError('Saved to disk — but the view could not be re-read. Reload the page to see it.');
  }
}

/**
 * Re-read view.json. The server recomputes it from the core on every GET, so this is how
 * (and the only way) a write becomes visible. Returns false if the document did not come
 * back; the caller must then tell the truth rather than fake the update locally.
 */
async function reload() {
  try {
    const res = await fetch(`${VIEW_URL}?t=${Date.now()}`, { cache: 'no-store' });
    if (!res.ok) return false;
    const doc = await res.json();
    if (!(doc.prs ?? []).some((x) => x.id === state.selId)) return false;
    state.doc = doc;
    renderOverview();
    return true;
  } catch {
    return false;
  }
}

/** Surface a message on the thread. Presentation only. */
function threadError(msg) {
  const err = $('thread-error');
  if (!err) return;
  err.hidden = false;
  err.textContent = msg;
}

async function deleteNote(id) {
  try {
    const res = await fetch(`${NOTES_API}/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `HTTP ${res.status}`);
    }
  } catch (e) {
    // The note stays visible: the disk still has it.
    threadError(`Not deleted — the log on disk is unchanged (${e.message}).`);
    return;
  }
  const fresh = await reload();
  render();
  if (!fresh) {
    threadError('Deleted from the log — but the view could not be re-read. Reload the page.');
  }
}

// --------------------------------------------------------------------------
// event wiring — one delegated listener per rail, plus the static controls
// --------------------------------------------------------------------------
function wire() {
  // R2 search
  $('search').addEventListener('input', (e) => {
    state.search = e.target.value;
    renderLeftRail();
  });

  // R3 repo chips + flagged
  $('repo-chips').addEventListener('click', (e) => {
    const b = e.target.closest('[data-repo-filter]');
    if (!b) return;
    state.filterRepo = b.dataset.repoFilter;
    renderLeftRail();
  });
  $('flagged-toggle').addEventListener('click', () => {
    state.flaggedOnly = !state.flaggedOnly;
    renderLeftRail();
  });

  // R4 PR cards
  $('pr-list').addEventListener('click', (e) => {
    const b = e.target.closest('[data-pr]');
    if (b) selectPr(b.dataset.pr);
  });

  // R5 / R7 header controls
  $('pr-header').addEventListener('click', (e) => {
    if (e.target.closest('[data-toggle-intent]')) {
      state.showIntent = !state.showIntent;
      renderPrHeader();
      return;
    }
    if (e.target.closest('[data-note-scope="pr"]')) {
      openComposer('pr', { label: composerLabel('pr') });
    }
  });

  // R9 toolbar — pure client state, no refetch
  $('btn-split').addEventListener('click', () => {
    state.diffMode = 'split';
    renderToolbar();
  });
  $('btn-unified').addEventListener('click', () => {
    state.diffMode = 'unified';
    renderToolbar();
  });

  // R10–R16 diff body (delegated)
  $('diff-body').addEventListener('click', (e) => {
    const p = sel();
    const copy = e.target.closest('.copy-ref');
    if (copy) return void copyRef(copy.dataset.ref);

    const chip = e.target.closest('[data-impact]');
    if (chip) return showImpact(chip.dataset.impact); // defect (c)

    const note = e.target.closest('[data-note-scope]');
    if (!note) return;
    const scope = note.dataset.noteScope;
    const f = (p.files ?? []).find((x) => x.path === note.dataset.path);
    if (!f) return;
    const h = scope === 'hunk' ? (f.hunks ?? []).find((x) => x.id === note.dataset.hunk) : null;
    if (scope === 'hunk' && !h) return;
    openComposer(scope, {
      path: f.path,
      hunk: h?.id ?? null,
      label: composerLabel(scope, f, h),
    });
  });

  // R18 tab bar
  document.querySelector('.tabbar').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-tab]');
    if (!b) return;
    state.tab = b.dataset.tab;
    render(['right']);
  });

  // R19–R21 right rail (delegated)
  $('right-rail').addEventListener('click', (e) => {
    const copy = e.target.closest('.copy-ref');
    if (copy) return void copyRef(copy.dataset.ref);
    const del = e.target.closest('[data-delete-note]');
    if (del) return void deleteNote(del.dataset.deleteNote);
    if (e.target.closest('#composer-save')) return void saveComposer();
    if (e.target.closest('#composer-cancel')) {
      state.composer = null;
      state.composerText = '';
      state.composerError = null;
      return render(['right']);
    }
  });
  $('right-rail').addEventListener('input', (e) => {
    if (e.target.id === 'composer-text') state.composerText = e.target.value; // no re-render while typing
  });
  $('right-rail').addEventListener('keydown', (e) => {
    if (e.target.id !== 'composer-text') return;
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') saveComposer();
    if (e.key === 'Escape') {
      state.composer = null;
      state.composerText = '';
      render(['right']);
    }
  });
}

// --------------------------------------------------------------------------
// boot
// --------------------------------------------------------------------------
async function main() {
  document.documentElement.dataset.density = PROPS.density;
  document.documentElement.dataset.nums = String(PROPS.showLineNumbers);

  let doc;
  try {
    const res = await fetch(VIEW_URL, { cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    doc = await res.json();
  } catch (e) {
    $('diff-body').innerHTML = html`<div class="load-error" role="alert">
      Could not load <code>view.json</code> (${esc(e.message)}). Run
      <code>ad build &lt;bundle&gt; -o clients/web/view.json</code> and serve this directory.
    </div>`;
    return;
  }

  state.doc = doc;
  state.selId = doc.prs?.[0]?.id ?? null;
  renderOverview();
  wire();
  render();
}

main();
