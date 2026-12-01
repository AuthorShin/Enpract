// Lexicon — local vocabulary trainer UI
import { idbGet, idbSet } from './idb.js';

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

const store = {
  get(key, fallback) {
    try { return JSON.parse(localStorage.getItem(`lexicon.${key}`)) ?? fallback; }
    catch { return fallback; }
  },
  set(key, value) { localStorage.setItem(`lexicon.${key}`, JSON.stringify(value)); },
};

const state = {
  snapshot: null,
  preview: null,
  definitions: store.get('definitions', {}),
  webDefinitions: {},
  overrides: store.get('overrides', {}),
  editingId: null,
  audioById: {},
  audioCounter: 0,
  progress: store.get('progress', {}),
  history: store.get('history', []),
  settings: (() => {
    const saved = store.get('settings', {});
    return {
      sessionSize: saved.sessionSize || saved.dailyLimit || 20,
      newCards: saved.newCards ?? 10,
      theme: saved.theme || 'light',
      modes: saved.modes || ['flashcard', 'type', 'choice', 'blank'],
    };
  })(),
  session: [],
  sessionIndex: 0,
};

function toast(message) {
  const node = $('#toast');
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 3200);
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

function entries() {
  return (state.snapshot?.entries ?? []).map((entry) => {
    const override = state.overrides[entry.id];
    return override ? { ...entry, ...override } : entry;
  });
}
function isFlagged(entry) { return Boolean(entry.flags?.length || entry.flag_reason); }
function today() { return new Date().toISOString().slice(0, 10); }
function allDefinitions(entry) {
  const result = [];
  if (state.definitions[entry.id]) {
    result.push({ source: 'My meaning', pos: '', definition: state.definitions[entry.id], examples: [] });
  }
  const web = state.webDefinitions[entry.key];
  if (web) {
    for (const sense of web.mw || []) result.push({ ...sense, source: 'Merriam-Webster' });
    for (const sense of web.cambridge || []) result.push({ ...sense, source: 'Cambridge' });
  }
  return result;
}

function primaryMeaning(entry) {
  return allDefinitions(entry)[0]?.definition || entry.context || '';
}
function pronunciationHtml(entry) {
  const web = state.webDefinitions[entry.key];
  if (!web) return '';
  const seen = new Set();
  const items = (web.phonetics || []).filter((item) => {
    const region = (item.region || (item.source === 'Merriam-Webster' ? 'us' : 'uk')).toLowerCase();
    const key = `${item.source}:${region}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 3).map((item) => {
    const id = `a${state.audioCounter += 1}`;
    if (item.audio) state.audioById[id] = item.audio;
    const region = (item.region || (item.source === 'Merriam-Webster' ? 'US' : 'UK')).toUpperCase();
    const label = item.source === 'Merriam-Webster' ? 'MW · US' : `${item.source} · ${region}`;
    const ipa = item.ipa ? `/${escapeHtml(item.ipa)}/` : '';
    const button = item.audio ? `<button class="audio-button" data-audio="${id}" title="Play ${escapeHtml(label)} pronunciation">▶</button>` : '';
    return `<span class="phonetic">${ipa}${button}<small>${escapeHtml(label)}</small></span>`;
  }).join('');
  if (!items) return '';
  return `<div class="pronunciation">${items}</div>`;
}

document.addEventListener('click', (event) => {
  const button = event.target.closest('[data-audio]');
  if (!button) return;
  const source = state.audioById[button.dataset.audio];
  if (source) new Audio(source).play();
});

function reasonText(reason) {
  return ({
    no_offline_definition: 'No offline dictionary could define this. Add a meaning you trust.',
    definition_needs_check: 'A meaning was suggested by another source — please verify it.',
  }[reason] || reason || 'Needs review');
}

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  state.settings.theme = theme;
  store.set('settings', state.settings);
}
setTheme(state.settings.theme || 'light');

function switchView(name) {
  $$('.view').forEach((view) => view.classList.toggle('is-active', view.id === `view-${name}`));
  $$('.nav-item').forEach((item) => item.classList.toggle('is-active', item.dataset.view === name));
}

$('#nav').addEventListener('click', (event) => {
  const button = event.target.closest('[data-view]');
  if (button) switchView(button.dataset.view);
});
$('#theme-toggle').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
$('#theme-light').addEventListener('click', () => setTheme('light'));
$('#theme-dark').addEventListener('click', () => setTheme('dark'));
$('#leave-session').addEventListener('click', () => switchView('dashboard'));

$('#mode-chips').addEventListener('click', (event) => {
  const chip = event.target.closest('.chip');
  if (!chip) return;
  if (chip.dataset.mode === 'read') { switchView('reading'); renderReading(); return; }
  chip.classList.toggle('is-on');
  const modes = $$('.chip.is-on').map((item) => item.dataset.mode);
  state.settings.modes = modes;
  store.set('settings', state.settings);
});

function streak() {
  const dates = new Set(state.history);
  let count = 0;
  const cursor = new Date(today() + 'T00:00:00');
  while (dates.has(cursor.toISOString().slice(0, 10))) {
    count += 1;
    cursor.setDate(cursor.getDate() - 1);
  }
  return count;
}

function addDays(dateString, days) {
  const date = new Date(`${dateString}T00:00:00`);
  date.setDate(date.getDate() + days);
  return date.toISOString().slice(0, 10);
}

function buildQueue() {
  const date = today();
  const overdue = [];
  const fresh = [];
  for (const entry of entries()) {
    const progress = state.progress[entry.id];
    if (!progress) { fresh.push(entry); continue; }
    if ((progress.due || progress.last || '0000-00-00') <= date) overdue.push(entry);
  }
  const size = Math.max(1, state.settings.sessionSize || 20);
  const newCap = Math.max(0, Math.min(state.settings.newCards ?? 10, size));
  const queue = [...overdue.slice(0, size - newCap), ...fresh.slice(0, newCap)];
  const used = new Set(queue.map((entry) => entry.id));
  for (const entry of [...overdue, ...fresh]) {
    if (queue.length >= size) break;
    if (!used.has(entry.id)) { queue.push(entry); used.add(entry.id); }
  }
  const selected = (state.settings.modes || []).filter((mode) => mode !== 'read');
  const modes = selected.length ? selected : ['flashcard'];
  return queue.map((entry, index) => ({
    entry,
    mode: modes[index % modes.length],
    revealed: false,
    answer: '',
    checked: false,
    correct: false,
    options: [],
  }));
}

function dueEntries() {
  return buildQueue().map((card) => card.entry);
}

function renderDashboard() {
  const now = new Date();
  $('#today-date').textContent = now.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
  $('#greeting').textContent = now.getHours() < 12 ? 'Good morning.' : now.getHours() < 18 ? 'Good afternoon.' : 'Good evening.';
  const target = state.settings.sessionSize || 20;
  const queue = buildQueue();
  const reviewCount = queue.filter((card) => Boolean(state.progress[card.entry.id])).length;
  const newCount = queue.length - reviewCount;
  $('#goal-number').textContent = queue.length;
  $('#goal-target').textContent = target;
  $('#goal-ring').style.setProperty('--p', Math.round((queue.length / target) * 100));
  $('#goal-ring').closest('.hero-card').querySelector('#hero-status').textContent = entries().length
    ? `${reviewCount} reviews + ${newCount} new — ${queue.length} of ${target} cards for today.`
    : 'No notes loaded yet. Import a note to begin.';
  $('#start-session').disabled = !entries().length;
  $('#streak-value').textContent = streak();
  $('#entry-count').textContent = entries().length;
  const familyCount = new Set(entries().map((entry) => entry.family)).size;
  $('#family-count').textContent = `${familyCount} families · ${entries().filter(isFlagged).length} flagged`;
  $('#nav-flag-count').textContent = entries().filter(isFlagged).length;

  const cells = [];
  for (let i = 13; i >= 0; i -= 1) {
    const date = new Date(now);
    date.setDate(date.getDate() - i);
    cells.push(`<span class="${state.history.includes(date.toISOString().slice(0, 10)) ? 'on' : ''}" title="${date.toISOString().slice(0, 10)}"></span>`);
  }
  $('#heatmap').innerHTML = cells.join('');
}

function renderLibrary() {
  const query = $('#library-search').value.trim().toLowerCase();
  const filter = $('#library-filter').value;
  const rows = entries().filter((entry) => {
    if (filter === 'flagged' && !isFlagged(entry)) return false;
    if (filter === 'multiword' && entry.word_count <= 1) return false;
    if (filter === 'context' && !entry.context) return false;
    if (!query) return true;
    const meaning = primaryMeaning(entry);
    return `${entry.head} ${entry.family} ${entry.context} ${meaning}`.toLowerCase().includes(query);
  });
  $('#library-body').innerHTML = rows.length
    ? rows.slice(0, 400).map((entry) => {
        const meaning = primaryMeaning(entry);
        const web = state.webDefinitions[entry.key];
        const status = isFlagged(entry)
          ? `<span class="tag warn">flagged</span>`
          : web ? `<span class="tag">web</span>` : `<span class="tag">self-rating</span>`;
        const extras = [
          entry.occurrences > 1 ? `${entry.occurrences}× in notes` : '',
          meaning ? escapeHtml(meaning) : '',
          entry.context ? `“${escapeHtml(entry.context)}”` : '',
        ].filter(Boolean).join(' · ');
        return `<tr><td class="word">${escapeHtml(entry.head)}<div class="stat-note">${extras}</div>${pronunciationHtml(entry)}</td><td>${escapeHtml(entry.family)}</td><td>${escapeHtml(entry.source_note || '')} · line ${entry.source_line}</td><td>${status} <button class="edit-button" data-edit="${escapeHtml(entry.id)}">Edit</button></td></tr>`;
      }).join('')
    : '<tr><td colspan="4" class="empty">No matching entries.</td></tr>';
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
}

function renderFlagged() {
  const flagged = entries().filter(isFlagged);
  $('#flagged-list').innerHTML = flagged.length
    ? flagged.map((entry) => {
        const reason = reasonText(entry.flag_reason || (entry.flags || []).join(', ').replaceAll('_', ' '));
        const first = allDefinitions(entry)[0];
        const suggestion = first
          ? `<p><em>${escapeHtml(first.definition)}</em> — ${escapeHtml(first.source)}</p>`
          : '';
        return `<div class="card flagged-row">
          <div><div class="word">${escapeHtml(entry.head)}</div><p>${escapeHtml(reason)} · ${escapeHtml(entry.family)}</p>${suggestion}${pronunciationHtml(entry)}</div>
          <input data-define="${escapeHtml(entry.id)}" value="${escapeHtml(state.definitions[entry.id] || '')}" placeholder="Add a meaning you trust (optional)">
          <button class="ghost-button" data-save="${escapeHtml(entry.id)}">Save</button>
        </div>`;
      }).join('')
    : '<div class="card"><p class="hint">Nothing flagged. Words that need a human check will show up here.</p></div>';
}

function renderPreview() {
  if (!state.preview) return;
  const { stats, largest_families, review_entries, sample } = state.preview;
  const tiles = [
    ['Lines', stats.nonempty_lines], ['Unique', stats.unique_entries],
    ['Duplicates', stats.exact_duplicates], ['Phrases', stats.multiword_entries],
    ['With context', stats.with_context], ['Families', stats.families],
    ['Grouped', stats.grouped_entries], ['To review', stats.review_flags],
    ['Ignored', stats.ignored_lines],
  ];
  $('#preview-content').innerHTML = `
    <div class="preview-section"><h3>What was found</h3><div class="stat-grid">${tiles.map(([label, value]) => `<div class="stat-tile"><strong>${value}</strong><span>${label}</span></div>`).join('')}</div>
      <p class="hint">${(() => {
        const known = new Set(entries().map((item) => item.id));
        const fresh = state.preview.entries.filter((item) => !known.has(item.id)).length;
        const updated = state.preview.entries.length - fresh;
        return `Merging into your library: ${fresh} new, ${updated} already known, ${entries().length + fresh} total after import.`;
      })()}</p>
    </div>
    <div class="preview-section"><h3>Families detected</h3><ul class="family-list">${largest_families.map((family) => `<li><b>${escapeHtml(family.label)}</b> — <span>${family.members.map(escapeHtml).join(' · ')}</span></li>`).join('') || '<li>None</li>'}</ul></div>
    <div class="preview-section"><h3>Flagged for review</h3><ul class="review-list">${review_entries.map((entry) => `<li><code>${escapeHtml(entry.head)}</code> <span>line ${entry.line} · ${entry.flags.join(', ').replaceAll('_', ' ')}</span></li>`).join('') || '<li>None</li>'}</ul></div>
    <div class="preview-section"><h3>First entries</h3><ul class="review-list">${sample.slice(0, 8).map((entry) => `<li><code>${escapeHtml(entry.head)}</code> <span>${escapeHtml(entry.family)}${entry.context ? ` · “${escapeHtml(entry.context)}”` : ''}</span></li>`).join('')}</ul></div>
    <button class="primary-button" id="commit-import">Save ${stats.unique_entries} entries <span>→</span></button>`;
  $('#preview-empty').hidden = true;
  $('#preview-content').hidden = false;
  $('#commit-import').addEventListener('click', commitImport);
}

async function analyze() {
  const message = $('#import-message');
  message.textContent = 'Analyzing…';
  try {
    const result = await api('/api/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: $('#note-text').value, note_name: $('#note-name').value || 'Imported note' }),
    });
    state.preview = { ...result.preview, entries: result.entries };
    renderPreview();
    message.textContent = 'Preview ready. Nothing has been saved yet.';
  } catch (error) {
    message.textContent = `Could not analyze: ${error.message}`;
  }
}

async function commitImport() {
  try {
    const meta = await api('/api/commit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ entries: state.preview.entries, sources: [{ name: $('#note-name').value }] }),
    });
    await loadSnapshot();
    toast(`Added ${meta.added ?? 0}, updated ${meta.updated ?? 0}. ${meta.entry_count} entries total.`);
    switchView('dashboard');
  } catch (error) { toast(`Could not save: ${error.message}`); }
}

function startSession() {
  state.session = buildQueue();
  state.sessionIndex = 0;
  if (!state.session.length) { toast('Everything is due tomorrow. Come back then.'); return; }
  switchView('session');
  renderSession();
}

function normalizedAnswer(value) {
  return String(value || '').trim().toLowerCase()
    .replace(/[’`]/g, "'").replace(/[.,;!?]/g, '').replace(/\s+/g, ' ');
}

function escapeRegex(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function shuffle(items) {
  const result = [...items];
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

function acceptAnswers(entry) {
  return new Set([entry.key, normalizedAnswer(entry.head)]);
}

function sourceClass(source) {
  if (source === 'Merriam-Webster') return 'mw';
  if (source === 'Cambridge') return 'cam';
  return 'manual';
}

function answerRoots(entry) {
  const roots = new Set([entry.head, entry.key].filter((value) => value && value.length >= 4));
  const key = entry.key;
  for (const suffix of ['ly', 'ness', 'ing', 'ed', 'er', 'or', 'ion', 's']) {
    if (key.length - suffix.length >= 4 && key.endsWith(suffix)) roots.add(key.slice(0, -suffix.length));
  }
  return [...roots];
}

function maskedText(text, entry) {
  let result = String(text);
  for (const root of answerRoots(entry)) {
    result = result.replace(new RegExp(`\\b${escapeRegex(root)}\\w*\\b`, 'gi'), '________');
  }
  return result;
}

function definitionSection(item, entry = null) {
  const definition = entry ? maskedText(item.definition, entry) : item.definition;
  const examples = (item.examples || []).length
    ? `<ul class="sense-examples">${item.examples.map((example) => `<li>${escapeHtml(entry ? maskedText(example, entry) : example)}</li>`).join('')}</ul>`
    : '';
  const cefr = item.cefr ? `<span class="cefr-badge">${escapeHtml(item.cefr)}</span>` : '';
  return `<div class="definition-block ${sourceClass(item.source)}">
    <div class="definition-head">
      <span class="source-badge ${sourceClass(item.source)}">${escapeHtml(item.source)}</span>
      ${item.pos ? `<span class="pos-badge">${escapeHtml(item.pos)}</span>` : ''}
      ${cefr}
    </div>
    <p class="definition-text">${escapeHtml(definition)}</p>
    ${examples}
  </div>`;
}

function meaningHtml(entry, mask = false) {
  const definitions = allDefinitions(entry).slice(0, 2);
  if (!definitions.length) return '<p class="hint">No definition imported — recall it yourself.</p>';
  return `<div class="definition-list">${definitions.map((item) => definitionSection(item, mask ? entry : null)).join('')}</div>`;
}

function flashcardFrontHtml(entry) {
  const candidates = allDefinitions(entry).flatMap((item) => item.examples || []);
  const pattern = new RegExp(`\\b${escapeRegex(entry.head)}\\b`, 'i');
  const example = candidates.find((text) => pattern.test(text)) || candidates[0] || entry.context || '';
  if (!example) return '<div class="flashcard-example hint">No example available — reveal the definitions.</div>';
  return `<div class="flashcard-example">${highlightWords(example, [entry.head])}</div>`;
}

function flashcardBackHtml(entry) {
  const definitions = allDefinitions(entry);
  if (!definitions.length) return '<p class="hint">No definition imported — rate from memory.</p>';
  const byPos = new Map();
  for (const item of definitions) {
    const key = (item.pos || 'other').toLowerCase();
    if (!byPos.has(key)) byPos.set(key, []);
    byPos.get(key).push(item);
  }
  return `<div class="flashcard-back">${[...byPos].map(([pos, items]) => {
    const bySource = new Map();
    for (const item of items) {
      if (!bySource.has(item.source)) bySource.set(item.source, []);
      bySource.get(item.source).push(item);
    }
    return `<div class="pos-group"><h4>${pos === 'other' ? 'General' : escapeHtml(pos)}</h4>
      ${[...bySource].map(([source, senses]) => `<div class="source-group">
        <div class="source-title source-badge ${sourceClass(source)}">${escapeHtml(source)}</div>
        <ul class="sense-list">${senses.map((sense) => `<li>${sense.cefr ? `<span class="cefr-badge">${escapeHtml(sense.cefr)}</span>` : ''}<span class="sense-definition">${escapeHtml(sense.definition)}</span>${(sense.examples || []).length ? `<ul class="sense-examples">${sense.examples.map((example) => `<li>${escapeHtml(example)}</li>`).join('')}</ul>` : ''}</li>`).join('')}</ul>
      </div>`).join('')}
    </div>`;
  }).join('')}</div>`;
}

function familyHtml(entry) {
  const related = entries().filter((item) => item.family === entry.family && item.id !== entry.id).map((item) => item.head);
  return related.length ? `<div class="stat-note" style="margin-top:18px">Family: ${related.map(escapeHtml).join(' · ')}</div>` : '';
}

function gradeButtons() {
  return `<div class="session-actions">
    <button class="ghost-button" data-grade="0">Again</button>
    <button class="ghost-button" data-grade="1">Hard</button>
    <button class="primary-button" data-grade="2">Good</button>
    <button class="ghost-button" data-grade="3">Easy</button>
  </div><p class="hint" style="margin-top:20px">Keys 1–4 grade the card.</p>`;
}

function makeChoices(entry) {
  const pool = entries().filter((item) => item.id !== entry.id
    && item.family !== entry.family
    && (allDefinitions(item).length > 0 || item.context));
  const pos = allDefinitions(entry)[0]?.pos;
  const samePos = pool.filter((item) => allDefinitions(item)[0]?.pos === pos);
  const source = samePos.length >= 3 ? samePos : pool;
  return shuffle([entry.head, ...shuffle(source).slice(0, 3).map((item) => item.head)]);
}

function exampleWithBlank(entry) {
  const candidates = [entry.context, ...allDefinitions(entry).flatMap((item) => item.examples || [])].filter(Boolean);
  for (const text of candidates) {
    const masked = maskedText(text, entry);
    if (masked !== text) return masked;
  }
  return '';
}

function renderSession() {
  const card = state.session[state.sessionIndex];
  $('#session-progress').textContent = card ? `${state.sessionIndex + 1} of ${state.session.length} · ${card.mode}` : '';
  if (!card) {
    $('#session-card').innerHTML = `<div><h2>Session complete</h2><p class="lede">Nice work. Your streak is ${streak()} days.</p><div class="session-actions"><button class="primary-button" id="finish-session">Back to today</button></div></div>`;
    $('#finish-session').addEventListener('click', () => switchView('dashboard'));
    return;
  }
  const entry = card.entry;
  const hasMeaning = allDefinitions(entry).length > 0 || Boolean(entry.context);
  const mode = hasMeaning ? card.mode : 'flashcard';
  const showWord = mode === 'flashcard';
  let body = '';

  if (mode === 'flashcard') {
    body = `${flashcardFrontHtml(entry)}
      <div class="session-answer${card.revealed ? '' : ' is-hidden'}">${flashcardBackHtml(entry)}</div>
      ${card.revealed ? gradeButtons() : '<div class="session-actions"><button class="primary-button" data-action="reveal">Reveal meaning</button></div>'}
      ${familyHtml(entry)}`;
  } else if (mode === 'type') {
    body = `<div class="session-prompt">${meaningHtml(entry, true)}</div>
      <input class="session-input" id="answer-input" placeholder="Type the word or phrase" autocomplete="off" value="${escapeHtml(card.answer)}" ${card.checked ? 'disabled' : ''}>
      ${card.checked ? `<p class="session-feedback ${card.correct ? 'ok' : 'bad'}">${card.correct ? 'Correct.' : `Answer: ${escapeHtml(entry.head)}`}</p>${gradeButtons()}${familyHtml(entry)}` : '<div class="session-actions"><button class="primary-button" data-action="check">Check</button></div>'}`;
  } else if (mode === 'choice') {
    if (!card.options.length) card.options = makeChoices(entry);
    body = `<div class="session-prompt">${meaningHtml(entry, true)}</div>
      <div class="choice-grid">${card.options.map((option, index) => `<button class="choice ${card.checked && option === entry.head ? 'is-correct' : ''} ${card.checked && option !== entry.head && option === card.answer ? 'is-wrong' : ''}" data-choice="${escapeHtml(option)}" ${card.checked ? 'disabled' : ''}>${String.fromCharCode(65 + index)}. ${escapeHtml(option)}</button>`).join('')}</div>
      ${card.checked ? `<p class="session-feedback ${card.correct ? 'ok' : 'bad'}">${card.correct ? 'Correct.' : `Answer: ${escapeHtml(entry.head)}`}</p>${gradeButtons()}${familyHtml(entry)}` : ''}`;
  } else if (mode === 'blank') {
    const sentence = exampleWithBlank(entry);
    body = sentence
      ? `<p class="session-prompt">${escapeHtml(sentence)}</p>
         <input class="session-input" id="answer-input" placeholder="Fill in the blank" autocomplete="off" value="${escapeHtml(card.answer)}" ${card.checked ? 'disabled' : ''}>
         ${card.checked ? `<p class="session-feedback ${card.correct ? 'ok' : 'bad'}">${card.correct ? 'Correct.' : `Answer: ${escapeHtml(entry.head)}`}</p>${gradeButtons()}${familyHtml(entry)}` : '<div class="session-actions"><button class="primary-button" data-action="check">Check</button></div>'}`
      : `<div class="session-answer${card.revealed ? '' : ' is-hidden'}">${meaningHtml(entry)}</div>${card.revealed ? gradeButtons() : '<div class="session-actions"><button class="primary-button" data-action="reveal">Reveal meaning</button></div>'}`;
  }

  $('#session-card').innerHTML = `
    <div class="session-pos">${showWord ? `${isFlagged(entry) ? 'needs review · ' : ''}${escapeHtml(entry.family)} · ` : ''}${mode}</div>
    ${showWord ? `<div class="session-word">${escapeHtml(entry.head)}</div>` : ''}
    ${showWord ? `<div class="session-pron">${pronunciationHtml(entry)}</div>` : ''}
    ${body}`;
  bindSessionEvents(card);
}

function checkAnswer(card) {
  card.checked = true;
  card.correct = acceptAnswers(card.entry).has(normalizedAnswer(card.answer));
  renderSession();
}

function bindSessionEvents(card) {
  const root = $('#session-card');
  root.querySelectorAll('[data-grade]').forEach((button) => button.addEventListener('click', () => grade(Number(button.dataset.grade))));
  const reveal = root.querySelector('[data-action="reveal"]');
  if (reveal) reveal.addEventListener('click', () => { card.revealed = true; renderSession(); });
  const check = root.querySelector('[data-action="check"]');
  if (check) check.addEventListener('click', () => checkAnswer(card));
  root.querySelectorAll('[data-choice]').forEach((button) => button.addEventListener('click', () => {
    card.answer = button.dataset.choice;
    card.checked = true;
    card.correct = card.answer === card.entry.head;
    renderSession();
  }));
  const input = root.querySelector('#answer-input');
  if (input) {
    input.addEventListener('input', (event) => { card.answer = event.target.value; });
    input.focus();
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); checkAnswer(card); }
    });
  }
}

function grade(quality) {
  const card = state.session[state.sessionIndex];
  if (!card) return;
  const progress = state.progress[card.entry.id] || { ease: 2.5, interval: 0, reps: 0, lapses: 0 };
  if (quality === 0) {
    progress.reps = 0;
    progress.lapses += 1;
    progress.interval = 1;
    progress.ease = Math.max(1.3, progress.ease - 0.2);
  } else {
    progress.reps += 1;
    if (progress.reps === 1) progress.interval = 1;
    else if (progress.reps === 2) progress.interval = 6;
    else {
      const factor = quality === 1 ? 1.2 : quality === 3 ? 1.3 : 1;
      progress.interval = Math.max(1, Math.round(progress.interval * progress.ease * factor));
    }
    progress.ease = Math.max(1.3, Math.min(3, progress.ease + 0.1 - (3 - quality) * 0.08));
  }
  progress.last = today();
  progress.due = addDays(today(), progress.interval);
  state.progress[card.entry.id] = progress;
  store.set('progress', state.progress);
  if (!state.history.includes(today())) {
    state.history.push(today());
    store.set('history', state.history);
  }
  state.sessionIndex += 1;
  renderSession();
}

document.addEventListener('keydown', (event) => {
  if (!$('#view-session').classList.contains('is-active')) return;
  const card = state.session[state.sessionIndex];
  if (!card) return;
  if (event.key === ' ' && !card.revealed && card.mode === 'flashcard' && ((card.entry.senses || []).length || card.entry.context)) {
    event.preventDefault();
    card.revealed = true;
    renderSession();
  }
  if (['1', '2', '3', '4'].includes(event.key) && (card.revealed || card.checked)) grade(Number(event.key) - 1);
});

function exportJson(filename, payload) {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function loadSnapshot() {
  try {
    const response = await fetch('data/snapshot.json', { cache: 'no-store' });
    state.snapshot = response.ok ? await response.json() : null;
  } catch { state.snapshot = null; }
  renderDashboard();
  renderLibrary();
  renderFlagged();
  const webCount = Object.keys(state.webDefinitions).length;
  $('#dictionary-info').textContent = `Meanings come from your imported Merriam-Webster / Cambridge definitions. ${webCount} definitions stored locally.`;
}

$('#analyze').addEventListener('click', analyze);
$('#start-session').addEventListener('click', startSession);
$('#library-body').addEventListener('click', (event) => {
  const button = event.target.closest('[data-edit]');
  if (!button) return;
  const entry = entries().find((item) => item.id === button.dataset.edit);
  if (!entry) return;
  state.editingId = entry.id;
  $('#edit-id').textContent = `${entry.source_note || 'Note'} · line ${entry.source_line}`;
  $('#edit-head').value = entry.head;
  $('#edit-context').value = entry.context || '';
  $('#edit-meaning').value = state.definitions[entry.id] || '';
  $('#edit-family').value = entry.family;
  $('#edit-modal').hidden = false;
});
$('#edit-cancel').addEventListener('click', () => { $('#edit-modal').hidden = true; state.editingId = null; });
$('#edit-save').addEventListener('click', () => {
  if (!state.editingId) return;
  const id = state.editingId;
  state.overrides[id] = {
    head: $('#edit-head').value.trim(),
    context: $('#edit-context').value.trim(),
    family: $('#edit-family').value.trim(),
  };
  const meaning = $('#edit-meaning').value.trim();
  if (meaning) state.definitions[id] = meaning;
  else delete state.definitions[id];
  store.set('overrides', state.overrides);
  store.set('definitions', state.definitions);
  $('#edit-modal').hidden = true;
  state.editingId = null;
  renderLibrary();
  renderFlagged();
  renderDashboard();
  toast('Entry updated on this device.');
});
$('#library-search').addEventListener('input', renderLibrary);
$('#library-filter').addEventListener('change', renderLibrary);
$('#flagged-list').addEventListener('click', (event) => {
  const button = event.target.closest('[data-save]');
  if (!button) return;
  const id = button.dataset.save;
  state.definitions[id] = $(`[data-define="${CSS.escape(id)}"]`).value.trim();
  store.set('definitions', state.definitions);
  renderLibrary();
  toast('Meaning saved locally.');
});
$('#export-flags').addEventListener('click', () => {
  const flagged = entries().filter(isFlagged).map((entry) => ({ ...entry, my_meaning: state.definitions[entry.id] || '' }));
  exportJson('lexicon-flagged.json', flagged);
});
function updateCountSettings() {
  state.settings.sessionSize = Math.max(1, Number($('#session-size').value) || 20);
  state.settings.newCards = Math.max(0, Math.min(Number($('#new-cards').value) || 0, state.settings.sessionSize));
  $('#new-cards').value = state.settings.newCards;
  store.set('settings', state.settings);
  renderDashboard();
}
$('#session-size').addEventListener('change', updateCountSettings);
$('#new-cards').addEventListener('change', updateCountSettings);
$('#session-size').value = state.settings.sessionSize;
$('#new-cards').value = state.settings.newCards;
$('#backup-export').addEventListener('click', () => exportJson('lexicon-backup.json', {
  snapshot: state.snapshot, definitions: state.definitions, webDefinitions: state.webDefinitions, overrides: state.overrides,
  progress: state.progress, history: state.history, settings: state.settings,
}));
$('#backup-import').addEventListener('change', async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    const data = JSON.parse(await file.text());
    if (!data.snapshot) throw new Error('not a Lexicon backup');
    state.snapshot = data.snapshot;
    state.definitions = data.definitions || {};
    state.webDefinitions = data.webDefinitions || {};
    state.overrides = data.overrides || {};
    state.progress = data.progress || {};
    state.history = data.history || [];
    state.settings = data.settings || state.settings;
    store.set('definitions', state.definitions);
    store.set('overrides', state.overrides);
    await idbSet('webDefinitions', state.webDefinitions);
    store.set('progress', state.progress);
    store.set('history', state.history);
    store.set('settings', state.settings);
    await api('/api/commit', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data.snapshot) });
    await loadSnapshot();
    toast('Backup restored.');
  } catch (error) { toast(`Restore failed: ${error.message}`); }
});

$('#definitions-file').addEventListener('change', async (event) => {
  const file = event.target.files[0];
  const status = $('#definitions-status');
  if (!file) return;
  try {
    const data = JSON.parse(await file.text());
    const words = data.words || data;
    if (!words || typeof words !== 'object') throw new Error('not a definitions file');
    state.webDefinitions = words;
    await idbSet('webDefinitions', words);
    status.textContent = `Loaded ${Object.keys(words).length} definitions locally.`;
    renderLibrary();
    renderFlagged();
    toast('Definitions imported on this device.');
  } catch (error) {
    status.textContent = `Could not read definitions: ${error.message}`;
  }
});

$('#note-file').addEventListener('change', async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  $('#note-text').value = await file.text();
  if (!$('#note-name').value || $('#note-name').value === 'My vocabulary note') $('#note-name').value = file.name;
});

function highlightWords(text, words) {
  const ordered = [...words].sort((a, b) => b.length - a.length);
  const pattern = new RegExp(`\\b(${ordered.map(escapeRegex).join('|')})\\b`, 'gi');
  let output = '';
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    output += escapeHtml(text.slice(last, match.index));
    output += `<mark>${escapeHtml(match[0])}</mark>`;
    last = match.index + match[0].length;
  }
  return output + escapeHtml(text.slice(last));
}

const READING_INTROS = {
  report: 'The following report gathers a working set of terms from the notebook. It does not attempt a complete account of each one; it offers a starting point for reading.',
  academic: 'This short paper treats the selected vocabulary as a small corpus. Meaning is approached through the glosses recorded in the notes, and through the contexts in which each term has appeared.',
  narrative: 'The passage below follows a thread through the notebook rather than a list. Each term is a place the reading stopped for a moment.',
  opinion: 'There is a case for learning words in company rather than alone. A word kept beside other words is easier to recall than one kept in isolation.',
  observation: 'Field notes, arranged loosely around the day’s selection. The emphasis is on noticing rather than concluding.',
};
const READING_OUTROS = {
  report: 'The report closes here. Each highlighted term can be revisited tomorrow.',
  academic: 'The argument is deliberately modest: repeated exposure, rather than a single definition, is what fixes a word.',
  narrative: 'By the end, the thread has doubled back on itself, which is often how reading works.',
  opinion: 'That is why these passages exist: to make the words keep each other company.',
  observation: 'End of entry.',
};

function generateReading() {
  const count = Number($('#reading-count').value);
  const style = $('#reading-style').value;
  let pool = buildQueue().map((card) => card.entry)
    .filter((entry) => (entry.senses || []).length || state.definitions[entry.id] || entry.context);
  if (pool.length < count) {
    const extra = entries().filter((entry) => !pool.includes(entry)
      && ((entry.senses || []).length || state.definitions[entry.id] || entry.context));
    pool = [...pool, ...shuffle(extra)];
  }
  const chosen = shuffle(pool).slice(0, count);
  if (!chosen.length) {
    $('#reading-text').innerHTML = '<p class="hint">No entries with meanings yet. Import and build the dictionary first.</p>';
    return;
  }

  const words = chosen.map((entry) => entry.head);
  const frames = [
    (entry, definition) => `We begin with ${entry.head}, which the notes define as “${definition}”.`,
    (entry, definition) => `A related term is ${entry.head}: “${definition}”.`,
    (entry, definition) => `${entry.head} deserves separate attention. In this context it means “${definition}”.`,
    (entry, definition) => `Consider ${entry.head}, best read here as “${definition}”.`,
  ];
  const paragraphs = [READING_INTROS[style] || READING_INTROS.report];
  let current = [];
  chosen.forEach((entry, index) => {
    const definition = state.definitions[entry.id] || primaryMeaning(entry).replace(/^\w+\.\s*/, '');
    let sentence = frames[index % frames.length](entry, definition);
    const example = entry.context || entry.senses?.[0]?.examples?.[0];
    if (example) sentence += ` The notes give the example “${example.replace(/[“”]/g, '')}”.`;
    current.push(sentence);
    if (current.length === 3) { paragraphs.push(current.join(' ')); current = []; }
  });
  if (current.length) paragraphs.push(current.join(' '));
  paragraphs.push(READING_OUTROS[style] || READING_OUTROS.report);

  const html = paragraphs.map((paragraph) => `<p>${highlightWords(paragraph, words)}</p>`).join('');
  const glossaryHtml = chosen.map((entry) => {
    const first = allDefinitions(entry)[0];
    return `<div><b>${escapeHtml(entry.head)}</b>${first?.pos ? ` <span class="tag">${escapeHtml(first.pos)}</span>` : ''}<div>${escapeHtml(first?.definition || entry.context || '')}</div>${first?.source ? `<div class="stat-note">${escapeHtml(first.source)}</div>` : ''}${pronunciationHtml(entry)}</div>`;
  }).join('');
  $('#reading-text').innerHTML = html;
  $('#reading-glossary').innerHTML = glossaryHtml;
  store.set('reading', { html, glossaryHtml, style, words });
  toast('Passage generated.');
}

function renderReading() {
  const saved = store.get('reading', null);
  if (saved?.html) {
    $('#reading-text').innerHTML = saved.html;
    $('#reading-glossary').innerHTML = saved.glossaryHtml || '';
    $('#reading-style').value = saved.style || 'report';
  }
}

let speaking = false;
$('#reading-new').addEventListener('click', generateReading);
$('#reading-count').addEventListener('input', (event) => { $('#reading-count-value').textContent = event.target.value; });
$('#reading-style').addEventListener('change', generateReading);
$('#reading-save').addEventListener('click', () => {
  store.set('reading', {
    html: $('#reading-text').innerHTML,
    glossaryHtml: $('#reading-glossary').innerHTML,
    style: $('#reading-style').value,
  });
  toast('Passage saved on this device.');
});
$('#read-aloud').addEventListener('click', () => {
  if (speaking) {
    speechSynthesis.cancel();
    speaking = false;
    $('#read-aloud').textContent = 'Read aloud';
    return;
  }
  const text = $('#reading-text').innerText.trim();
  if (!text) return;
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.onend = () => { speaking = false; $('#read-aloud').textContent = 'Read aloud'; };
  speechSynthesis.speak(utterance);
  speaking = true;
  $('#read-aloud').textContent = 'Stop reading';
});

async function init() {
  state.webDefinitions = await idbGet('webDefinitions', {});
  $('#definitions-status').textContent = `Loaded ${Object.keys(state.webDefinitions).length} web definitions locally.`;
  const savedModes = state.settings.modes || ['flashcard', 'type', 'choice', 'blank'];
  $$('.chip[data-mode]').forEach((chip) => chip.classList.toggle('is-on', savedModes.includes(chip.dataset.mode)));
  await loadSnapshot();
}
init();
