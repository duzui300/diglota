import { $, $$, announce, escapeHtml } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { runFocusPreservingAction } from '../lib/busy-action.js';
import { emitWordSaved } from '../lib/events.js';
import { createRouteFetchGuard } from '../lib/route-fetch.js';
import {
  STAGE_ORDER,
  refreshDuePill,
  setActiveTab,
} from '../lib/state.js';
import { getLanguagePair, targetName, targetTextAttrs } from '../lib/language.js';
import { closeModal, openModal } from '../components/overlays.js';

const statsFetch = createRouteFetchGuard();

function activityChartHtml(series) {
  const days = Array.isArray(series) ? series : [];
  const totalReads = days.reduce((sum, d) => sum + Number(d.reads || 0), 0);
  const totalReviews = days.reduce((sum, d) => sum + Number(d.reviews || 0), 0);
  if (!days.length || (totalReads === 0 && totalReviews === 0)) {
    return `<div class="empty progress-empty">
      <p>No reading or review activity in the last 30 days yet.</p>
      <p><a class="btn primary sm" href="#/library">Open a lesson</a></p>
    </div>`;
  }

  const peak = Math.max(1, ...days.map((d) => Number(d.reads || 0) + Number(d.reviews || 0)));
  const firstDay = days[0]?.day ? days[0].day.slice(5) : '';
  const chartSummary = `30-day activity chart: ${totalReads} reading session${totalReads === 1 ? '' : 's'} and ${totalReviews} card review${totalReviews === 1 ? '' : 's'}. Expand the activity table below for daily counts.`;

  return `
    <p class="panel-sub">${totalReads} reading session${totalReads === 1 ? '' : 's'} and ${totalReviews} card review${totalReviews === 1 ? '' : 's'} over the last 30 days.</p>
    <div class="chart activity-chart" id="activity-chart" role="img" aria-label="${escapeHtml(chartSummary)}">
      ${days.map((d) => {
        const reads = Number(d.reads || 0);
        const reviews = Number(d.reviews || 0);
        const total = reads + reviews;
        const totalPct = total ? Math.max(6, Math.round((total / peak) * 100)) : 0;
        const readPct = total ? Math.round((reads / total) * 100) : 0;
        const revPct = total ? 100 - readPct : 0;
        const tip = `${d.day}: ${reads} read${reads === 1 ? '' : 's'}, ${reviews} review${reviews === 1 ? '' : 's'}`;
        return `<div class="col ${total ? '' : 'zero'}" title="${escapeHtml(tip)}" aria-hidden="true">
          ${total
            ? `<div class="bar-stack" style="height:${totalPct}%">
                ${reads ? `<span class="seg-read" style="height:${readPct}%"></span>` : ''}
                ${reviews ? `<span class="seg-review" style="height:${revPct}%"></span>` : ''}
              </div>`
            : '<i></i>'}
        </div>`;
      }).join('')}
    </div>
    <div class="chart-axis">
      <span>${escapeHtml(firstDay)}</span>
      <span class="chart-legend">
        <span class="legend-dot seg-read" aria-hidden="true"></span>Reading
        <span class="legend-dot seg-review" aria-hidden="true"></span>Reviews
      </span>
      <span>today</span>
    </div>
    <details class="chart-data-details">
      <summary>View 30-day activity table</summary>
      <div class="chart-data-wrap">
        <table class="chart-data-table">
          <caption>Daily reading sessions and card reviews over the last 30 days</caption>
          <thead>
            <tr>
              <th scope="col">Date</th>
              <th scope="col">Reading sessions</th>
              <th scope="col">Card reviews</th>
              <th scope="col">Total</th>
            </tr>
          </thead>
          <tbody>
            ${days.map((d) => {
              const reads = Number(d.reads || 0);
              const reviews = Number(d.reviews || 0);
              return `<tr>
                <th scope="row">${escapeHtml(d.day || '')}</th>
                <td>${reads}</td>
                <td>${reviews}</td>
                <td>${reads + reviews}</td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>
    </details>`;
}

function readingHistoryHtml(articles, langLabel) {
  if (!articles.length) {
    return `<p class="small muted">Articles you start or finish will appear here. <a class="inline-link" href="#/library">Browse your library</a>.</p>`;
  }
  return `<div class="history-list">
    ${articles.map((art) => {
      const pct = Math.round((art.scroll_pct || 0) * 100);
      return `<a class="history-row" href="#/read/${encodeURIComponent(art.slug)}">
        <span class="history-title">${escapeHtml(art.title)}</span>
        <span class="history-meta">${Number(art.target_words || 0).toLocaleString()} ${escapeHtml(langLabel)} words</span>
        <span class="history-status">
          ${art.completed
            ? '<span class="chip ok">Finished</span>'
            : `<span class="history-pct">${pct}%<span class="sr-only"> read</span></span><span class="bar thin history-bar" aria-hidden="true"><i style="width:${pct}%"></i></span>`}
        </span>
      </a>`;
    }).join('')}
  </div>`;
}

function lookupsHtml(lookups) {
  if (!lookups.length) return '';
  return `<section class="panel">
    <h2>Words you keep looking up</h2>
    <p class="panel-sub">Looked up more than once and not yet in your review deck.</p>
    <div class="lookup-list">
      ${lookups.map((item) => `
        <div class="lookup-row">
          <div class="lookup-main">
            <span class="lookup-term" ${targetTextAttrs()}>${escapeHtml(item.term || item.lemma)}</span>
            ${item.gloss ? `<span class="lookup-gloss">${escapeHtml(item.gloss)}</span>` : ''}
            <span class="chip">${Number(item.times || 0)}×</span>
          </div>
          <button type="button" class="btn sm" data-save-lookup="${escapeHtml(item.lemma || item.term)}"
                  aria-label="Save ${escapeHtml(item.term || item.lemma)} to your deck"
                  data-term="${escapeHtml(item.term || item.lemma)}"
                  data-gloss="${escapeHtml(item.gloss || '')}"
                  data-slug="${escapeHtml(item.article_slug || '')}"
                  data-context="${escapeHtml(item.context || '')}">+ Save</button>
        </div>`).join('')}
    </div>
  </section>`;
}

function openReset(stats) {
  openModal('Reset study data?', `
    <p style="margin-top:0">This clears your study history across the app:</p>
    <ul class="reset-list">
      <li>saved words and spaced review progress (${Number(stats.words_saved || 0)} cards in this pair)</li>
      <li>reading positions, finished status, and streak history</li>
      <li>word lookup history</li>
    </ul>
    <p><strong>Your lessons stay untouched.</strong> A backup copy is saved automatically before clearing.</p>
    <div class="row" style="margin-top:16px">
      <button type="button" class="btn danger" id="reset-go">Reset study data</button>
      <button type="button" class="btn ghost" id="reset-cancel">Cancel</button>
    </div>`);
  $('#reset-cancel').addEventListener('click', closeModal);
  $('#reset-go').addEventListener('click', () => {
    const button = $('#reset-go');
    runFocusPreservingAction(button, async () => {
      button.innerHTML = '<span class="spinner" aria-hidden="true"></span> resetting';
      try {
        const result = await api('/api/reset', { method: 'POST' });
        closeModal();
        toast(`Cleared ${result.cleared.words} words and ${result.cleared.reviews} reviews. Your lessons are untouched.`, 'ok');
        refreshDuePill();
        viewStats();
      } catch (err) {
        button.textContent = 'Reset study data';
        toast(err.message, 'err');
      }
    });
  });
}

export async function viewStats() {
  setActiveTab('stats');
  $('#reader-bar').hidden = true;
  const view = $('#view');
  view.className = 'view';
  view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading progress…</span></div>';
  announce('Loading progress…');

  const result = await statsFetch.run(
    ({ signal }) => api('/api/stats', signal ? { signal } : {}),
    { busyEl: view, registerCleanup: true },
  );
  if (result.aborted) return;
  const stats = result.value;
  const langLabel = targetName();
  const stages = stats.stages || { new: 0, learning: 0, young: 0, mature: 0 };
  const stageSum = STAGE_ORDER.reduce((sum, [key]) => sum + Number(stages[key] || 0), 0);
  const stageTotal = Math.max(1, stageSum);

  const finished = Number(stats.articles_finished ?? stats.articles_completed ?? 0);
  const totalArticles = Number(stats.articles_total ?? 0);
  const started = Number(stats.articles_started ?? 0);
  const targetWordsRead = Number(stats.target_words_read ?? 0);
  const wordsSaved = Number(stats.words_saved ?? stats.words ?? 0);
  const dueToday = Number(stats.due_today ?? stats.due ?? 0);
  const streakDays = Number(stats.streak_days ?? stats.streak?.current ?? 0);
  const bestStreak = Number(stats.streak?.longest ?? 0);
  const activity = stats.activity_30d || stats.activity || [];
  const frequentLookups = stats.frequent_lookups || [];
  const articles = stats.articles || [];

  const articlesSub = started > 0
    ? `of ${totalArticles} in library · ${started} in progress`
    : `of ${totalArticles} in library`;
  const wordsSub = dueToday > 0
    ? `<a class="inline-link" href="#/review">${dueToday} due for review</a>`
    : `${Number(stages.mature || 0)} mature`;
  const streakSub = bestStreak > streakDays
    ? `day${streakDays === 1 ? '' : 's'} · best ${bestStreak}`
    : `day${streakDays === 1 ? '' : 's'}`;

  view.innerHTML = `
    <div class="page-head">
      <h1>Progress</h1>
      <p>Your reading momentum and vocabulary growth in ${escapeHtml(langLabel)}.</p>
    </div>

    <div class="tiles progress-hero">
      <div class="tile">
        <div class="k">Articles finished</div>
        <div class="v">${finished}</div>
        <div class="sub">${escapeHtml(articlesSub)}</div>
      </div>
      <div class="tile">
        <div class="k">${escapeHtml(langLabel)} words read</div>
        <div class="v">${targetWordsRead.toLocaleString()}</div>
        <div class="sub">across finished &amp; active lessons</div>
      </div>
      <div class="tile">
        <div class="k">Words saved</div>
        <div class="v">${wordsSaved}</div>
        <div class="sub">${wordsSub}</div>
      </div>
      <div class="tile">
        <div class="k">Reading streak</div>
        <div class="v">${streakDays}</div>
        <div class="sub">${escapeHtml(streakSub)}</div>
      </div>
    </div>

    <section class="panel">
      <div class="panel-head-row">
        <div>
          <h2>Vocabulary mastery</h2>
          <p class="panel-sub">Words graduate to <em>Mature</em> once you remember them for three weeks or longer.</p>
        </div>
        <div class="row">
          <a class="btn ghost sm" href="#/cards">Saved words</a>
          <a class="btn ghost sm" href="/api/export.csv">Export for Anki</a>
        </div>
      </div>
      <div class="stack">
        ${STAGE_ORDER.map(([key, , color]) => Number(stages[key] || 0)
          ? `<span style="background:${color};width:${(Number(stages[key]) / stageTotal * 100).toFixed(1)}%"
                   title="${escapeHtml(key)}: ${Number(stages[key])}"></span>` : '').join('')}
      </div>
      <div class="legend">
        ${STAGE_ORDER.map(([key, label, color]) => `<span class="item">
          <span class="swatch" style="background:${color}"></span>${escapeHtml(label)}
          <span class="n">${Number(stages[key] || 0)}</span></span>`).join('')}
      </div>
    </section>

    <section class="panel">
      <h2>30-day activity</h2>
      ${activityChartHtml(activity)}
    </section>

    <section class="panel">
      <h2>Reading history</h2>
      <p class="panel-sub">Finished and in-progress lessons in ${escapeHtml(langLabel)}.</p>
      ${readingHistoryHtml(articles, langLabel)}
    </section>

    ${lookupsHtml(frequentLookups)}

    <section class="panel danger-zone">
      <h2>Reset study data</h2>
      <p class="panel-sub">Clears saved words, review schedules, reading progress, and lookup history. <strong>Your lessons stay untouched.</strong></p>
      <div class="row">
        <button type="button" class="btn ghost sm danger-hover" id="btn-reset">Reset study data</button>
        <span class="small muted">An automatic backup is saved first.</span>
      </div>
    </section>`;

  $$('[data-save-lookup]', view).forEach((button) => button.addEventListener('click', () => {
    let saved = false;
    runFocusPreservingAction(button, async () => {
      try {
        const term = button.dataset.term || button.dataset.saveLookup;
        const result = await api('/api/word/save', {
          method: 'POST',
          body: {
            term,
            lemma: button.dataset.saveLookup,
            gloss: button.dataset.gloss || null,
            article_slug: button.dataset.slug || null,
            context: button.dataset.context || null,
          },
        });
        saved = true;
        button.textContent = 'Saved';
        button.classList.add('ghost');
        emitWordSaved({
          term,
          lemma: button.dataset.saveLookup,
          word: term,
          gloss: button.dataset.gloss || null,
          slug: button.dataset.slug || null,
          pair: getLanguagePair(),
          stage: 'new',
          source: 'stats',
        });
        toast(`Saved “${term}”. Deck now holds ${result.total} words.`, 'ok');
        refreshDuePill();
      } catch (err) {
        toast(err.message, 'err');
      }
    }, { keepDisabled: () => saved });
  }));

  $('#btn-reset').addEventListener('click', () => openReset(stats));
}
