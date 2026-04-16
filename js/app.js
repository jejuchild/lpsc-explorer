/* ===== LPSC Talks Explorer — Main App ===== */

(function () {
  'use strict';

  // State
  let allTalks = [];
  let allTags = [];
  let filteredTalks = [];
  let activeTags = new Set();
  let searchQuery = '';
  let fuse = null;
  let currentSort = 'session';
  let talkCache = {};

  // DOM refs
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => document.querySelectorAll(sel);

  const listView = $('#list-view');
  const detailView = $('#detail-view');
  const searchInput = $('#search-input');
  const searchClear = $('#search-clear');
  const tagFilters = $('#tag-filters');
  const talkGrid = $('#talk-grid');
  const resultCount = $('#result-count');
  const emptyState = $('#empty-state');
  const sortSelect = $('#sort-select');
  const statsLine = $('#stats-line');

  // ===== Init =====
  async function init() {
    showSkeletons();
    let talks, tags;
    try {
      [talks, tags] = await Promise.all([
        fetch('data/talks.json').then(r => { if (!r.ok) throw new Error('Failed to load talks'); return r.json(); }),
        fetch('data/tags.json').then(r => { if (!r.ok) throw new Error('Failed to load tags'); return r.json(); })
      ]);
    } catch (e) {
      talkGrid.innerHTML = '<p style="text-align:center;padding:2rem;color:#e53e3e;">Failed to load data. Please try refreshing.</p>';
      console.error(e);
      return;
    }

    allTalks = talks;
    allTags = tags;

    // Init Fuse.js search
    fuse = new Fuse(allTalks, {
      keys: [
        { name: 'title', weight: 3 },
        { name: 'speaker', weight: 2 },
        { name: 'tags', weight: 1.5 },
        { name: 'summary', weight: 1 },
        { name: 'key_takeaways', weight: 0.8 }
      ],
      threshold: 0.35,
      includeMatches: true,
      minMatchCharLength: 2
    });

    statsLine.textContent = `${allTalks.length} talks from ${new Set(allTalks.map(t => t.session_id)).size} sessions`;

    renderTags();
    bindEvents();
    applyFilters();

    // Handle initial hash route
    handleRoute();
  }

  // ===== Skeleton Loading =====
  function showSkeletons() {
    let html = '';
    for (let i = 0; i < 9; i++) {
      html += `
        <div class="skeleton-card">
          <div class="skeleton skeleton-line short"></div>
          <div class="skeleton skeleton-line title"></div>
          <div class="skeleton skeleton-line medium" style="margin-top:12px"></div>
          <div class="skeleton skeleton-line long"></div>
          <div class="skeleton skeleton-line long"></div>
          <div class="skeleton skeleton-line medium" style="margin-top:16px"></div>
        </div>`;
    }
    talkGrid.innerHTML = html;
  }

  // ===== Tags =====
  function renderTags() {
    tagFilters.innerHTML = allTags.map(tag =>
      `<button class="tag-chip" data-tag="${escapeHtml(tag.name)}" role="checkbox" aria-checked="false">
        ${escapeHtml(tag.name)}<span class="tag-count">${tag.count}</span>
      </button>`
    ).join('');
  }

  // ===== Events =====
  function bindEvents() {
    // Search
    let debounce;
    searchInput.addEventListener('input', () => {
      clearTimeout(debounce);
      debounce = setTimeout(() => {
        searchQuery = searchInput.value.trim();
        searchClear.hidden = !searchQuery;
        applyFilters();
      }, 300);
    });

    searchClear.addEventListener('click', () => {
      searchInput.value = '';
      searchQuery = '';
      searchClear.hidden = true;
      applyFilters();
    });

    // Tags
    tagFilters.addEventListener('click', (e) => {
      const chip = e.target.closest('.tag-chip');
      if (!chip) return;
      const tag = chip.dataset.tag;
      if (activeTags.has(tag)) {
        activeTags.delete(tag);
        chip.classList.remove('active');
        chip.setAttribute('aria-checked', 'false');
      } else {
        activeTags.add(tag);
        chip.classList.add('active');
        chip.setAttribute('aria-checked', 'true');
      }
      applyFilters();
    });

    // Sort
    sortSelect.addEventListener('change', () => {
      currentSort = sortSelect.value;
      applyFilters();
    });

    // Card clicks (delegated)
    talkGrid.addEventListener('click', (e) => {
      const card = e.target.closest('.talk-card');
      if (!card) return;
      window.location.hash = `/talk/${card.dataset.id}`;
    });

    // Hash routing
    window.addEventListener('hashchange', handleRoute);

    // Back link
    $('#back-link').addEventListener('click', (e) => {
      e.preventDefault();
      window.location.hash = '';
    });

    // Keyboard: Enter on card
    talkGrid.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        const card = e.target.closest('.talk-card');
        if (card) window.location.hash = `/talk/${card.dataset.id}`;
      }
    });
  }

  // ===== Filtering & Sorting =====
  function applyFilters() {
    let results;

    if (searchQuery) {
      results = fuse.search(searchQuery).map(r => ({ ...r.item, _matches: r.matches }));
    } else {
      results = [...allTalks];
    }

    // Tag filter
    if (activeTags.size > 0) {
      results = results.filter(talk =>
        [...activeTags].some(tag => talk.tags && talk.tags.includes(tag))
      );
    }

    // Sort
    results.sort((a, b) => {
      if (currentSort === 'speaker') return (a.speaker || '').localeCompare(b.speaker || '');
      if (currentSort === 'duration') return (b.estimated_duration_min || 0) - (a.estimated_duration_min || 0);
      return (a.session_id + a.id).localeCompare(b.session_id + b.id); // session order
    });

    filteredTalks = results;
    renderGrid();
  }

  // ===== Render Grid (with progressive loading) =====
  const PAGE_SIZE = 30;
  let renderedCount = 0;
  let loadMoreObserver = null;

  function renderGrid() {
    resultCount.textContent = `${filteredTalks.length} talk${filteredTalks.length !== 1 ? 's' : ''}`;

    if (filteredTalks.length === 0) {
      talkGrid.innerHTML = '';
      emptyState.hidden = false;
      if (loadMoreObserver) loadMoreObserver.disconnect();
      return;
    }

    emptyState.hidden = true;
    renderedCount = 0;
    talkGrid.innerHTML = '';
    renderMoreCards();
    setupInfiniteScroll();
  }

  function renderMoreCards() {
    const batch = filteredTalks.slice(renderedCount, renderedCount + PAGE_SIZE);
    if (batch.length === 0) return;

    const html = batch.map(talk => {
      const tagsHtml = (talk.tags || []).slice(0, 4).map(t =>
        `<span class="card-tag">${escapeHtml(t)}</span>`
      ).join('');

      const summary = talk.summary || (talk.key_takeaways && talk.key_takeaways[0]) || '';
      const duration = talk.estimated_duration_min ? `~${talk.estimated_duration_min} min` : '';

      return `
        <article class="talk-card" data-id="${talk.id}" tabindex="0" role="link">
          <div class="card-session">Session ${talk.session_id}</div>
          <div class="card-title">${highlightText(talk.title, searchQuery)}</div>
          <div class="card-speaker">${highlightText(talk.speaker || 'Unknown Speaker', searchQuery)}</div>
          <div class="card-summary">${highlightText(summary, searchQuery)}</div>
          <div class="card-footer">
            <div class="card-tags">${tagsHtml}</div>
            <span class="card-duration">${duration}</span>
          </div>
        </article>`;
    }).join('');

    talkGrid.insertAdjacentHTML('beforeend', html);
    renderedCount += batch.length;
  }

  function setupInfiniteScroll() {
    if (loadMoreObserver) loadMoreObserver.disconnect();
    if (!('IntersectionObserver' in window)) return;

    const sentinel = document.createElement('div');
    sentinel.id = 'scroll-sentinel';
    sentinel.style.height = '1px';

    loadMoreObserver = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting && renderedCount < filteredTalks.length) {
        renderMoreCards();
        // Re-attach sentinel
        const old = document.getElementById('scroll-sentinel');
        if (old) old.remove();
        if (renderedCount < filteredTalks.length) {
          talkGrid.parentNode.appendChild(sentinel);
        }
      }
    }, { rootMargin: '200px' });

    talkGrid.parentNode.appendChild(sentinel);
    loadMoreObserver.observe(sentinel);
  }

  // ===== Text Utilities =====
  function escapeHtml(text) {
    if (!text) return '';
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
  }

  function highlightText(text, query) {
    if (!text) return '';
    const safe = escapeHtml(text);
    if (!query) return safe;
    const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const regex = new RegExp(`(${escaped})`, 'gi');
    return safe.replace(regex, '<mark>$1</mark>');
  }

  // ===== Routing =====
  function handleRoute() {
    const hash = window.location.hash;
    const match = hash.match(/^#\/talk\/(.+)$/);

    if (match) {
      showDetail(match[1]);
    } else {
      showList();
    }
  }

  function showList() {
    listView.hidden = false;
    detailView.hidden = true;
    window.scrollTo(0, 0);
  }

  async function showDetail(talkId) {
    listView.hidden = true;
    detailView.hidden = false;
    window.scrollTo(0, 0);

    // Validate talk ID (prevent path traversal)
    if (!/^[\w-]+$/.test(talkId)) {
      showList();
      return;
    }

    // Load full talk data
    let talk;
    if (talkCache[talkId]) {
      talk = talkCache[talkId];
    } else {
      try {
        const resp = await fetch(`data/talks/${talkId}.json`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        talk = await resp.json();
        talkCache[talkId] = talk;
      } catch (e) {
        console.error('Failed to load talk:', e);
        showList();
        return;
      }
    }

    // Header
    $('#detail-title').textContent = talk.title;
    $('#detail-meta').innerHTML = `
      <span class="speaker-name">${escapeHtml(talk.speaker || 'Unknown Speaker')}</span>
      &middot; Session ${escapeHtml(talk.session_id)}
      ${talk.estimated_duration_min ? `&middot; ~${talk.estimated_duration_min} min` : ''}
      &middot; ${talk.word_count.toLocaleString()} words
    `;

    // Tags
    $('#detail-tags').innerHTML = (talk.tags || []).map(t =>
      `<span class="tag-chip">${escapeHtml(t)}</span>`
    ).join('');

    // Summary
    const summarySection = $('#detail-summary-section');
    if (talk.summary) {
      summarySection.hidden = false;
      $('#detail-summary').textContent = talk.summary;
    } else {
      summarySection.hidden = true;
    }

    // Takeaways
    const takeawaysSection = $('#detail-takeaways-section');
    if (talk.key_takeaways && talk.key_takeaways.length > 0) {
      takeawaysSection.hidden = false;
      $('#detail-takeaways').innerHTML = talk.key_takeaways.map(t =>
        `<li>${escapeHtml(t)}</li>`
      ).join('');
    } else {
      takeawaysSection.hidden = true;
    }

    // Transcript
    renderTranscript(talk, 'cleaned');

    // View toggle
    $$('.toggle-btn').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.view === 'cleaned');
      btn.onclick = () => {
        $$('.toggle-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        renderTranscript(talk, btn.dataset.view);
      };
    });

    // Expand button
    const transcriptBody = $('#transcript-body');
    const expandBtn = $('#expand-btn');
    // Defer so layout settles
    requestAnimationFrame(() => {
      if (transcriptBody.scrollHeight > 600) {
        transcriptBody.classList.add('collapsed');
        expandBtn.hidden = false;
        expandBtn.onclick = () => {
          transcriptBody.classList.remove('collapsed');
          expandBtn.hidden = true;
        };
      } else {
        transcriptBody.classList.remove('collapsed');
        expandBtn.hidden = true;
      }
    });

    // Session navigation
    renderSessionNav(talk);

    // Related talks
    renderRelated(talk);
  }

  function renderTranscript(talk, view) {
    const content = $('#transcript-content');

    if (view === 'cleaned') {
      const paragraphs = talk.paragraphs || [talk.transcript_cleaned];
      let html = '';

      for (const para of paragraphs) {
        const safe = escapeHtml(para);
        const isQA = /(?:question|Q&amp;A|any questions)/i.test(safe);
        if (isQA) {
          html += `<div class="qa-block"><div class="qa-label">Q&A Discussion</div><p>${safe}</p></div>`;
        } else {
          html += `<p>${safe}</p>`;
        }
      }
      content.innerHTML = html;
    } else {
      const text = talk.transcript_original || talk.transcript_cleaned;
      const chunks = text.match(/.{1,1000}(?:\s|$)/g) || [text];
      content.innerHTML = chunks.map(c => `<p>${escapeHtml(c)}</p>`).join('');
    }
  }

  function renderSessionNav(talk) {
    const sessionTalks = allTalks.filter(t => t.session_id === talk.session_id);
    const idx = sessionTalks.findIndex(t => t.id === talk.id);

    let html = `Session ${escapeHtml(talk.session_id)}`;
    if (idx > 0) {
      html = `<a href="#/talk/${escapeHtml(sessionTalks[idx - 1].id)}">&larr; Prev</a> ${html}`;
    }
    if (idx < sessionTalks.length - 1) {
      html += ` <a href="#/talk/${escapeHtml(sessionTalks[idx + 1].id)}">Next &rarr;</a>`;
    }
    $('#session-nav').innerHTML = html;
  }

  function renderRelated(talk) {
    const relatedSection = $('#related-section');
    const relatedGrid = $('#related-grid');

    const relatedIds = talk.related_talk_ids || [];
    if (relatedIds.length === 0) {
      relatedSection.hidden = true;
      return;
    }

    relatedSection.hidden = false;
    const related = relatedIds.slice(0, 4).map(id => allTalks.find(t => t.id === id)).filter(Boolean);

    relatedGrid.innerHTML = related.map(t => `
      <div class="related-card" data-id="${escapeHtml(t.id)}" tabindex="0" role="link">
        <div class="card-title">${escapeHtml(t.title)}</div>
        <div class="card-speaker">${escapeHtml(t.speaker || 'Unknown Speaker')}</div>
      </div>
    `).join('');

    // Bind clicks on related cards (no inline onclick)
    relatedGrid.querySelectorAll('.related-card').forEach(card => {
      card.addEventListener('click', () => {
        window.location.hash = `/talk/${card.dataset.id}`;
      });
    });
  }

  // ===== Boot =====
  init();
})();
