(() => {
  const query = document.getElementById('project-query');
  const group = document.getElementById('project-group');
  const status = document.getElementById('project-status');
  const count = document.getElementById('project-count');
  const productGrid = document.getElementById('product-grid');
  const researchSection = document.getElementById('research-section');
  const es = document.documentElement.lang === 'es';
  const fold = s => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim();
  const entries = [...document.querySelectorAll('.work')].map(card => ({
    card, text: fold([card.dataset.key, card.dataset.aliases, card.textContent].join(' '))
  }));
  function restore() {
    const initial = new URLSearchParams(location.search);
    query.value = initial.get('q') || '';
    group.value = initial.get('topic') || '';
    status.value = initial.get('type') || '';
    show();
  }
  function show() {
    let shown = 0, shownProducts = 0, shownResearch = 0;
    const term = fold(query.value);
    for (const {card, text} of entries) {
      card.hidden = !text.includes(term) || (group.value && card.dataset.group !== group.value)
        || (status.value && card.dataset.status !== status.value);
      if (!card.hidden) {
        shown++;
        if (card.classList.contains('research-row')) shownResearch++;
        else shownProducts++;
      }
    }
    if (productGrid) productGrid.hidden = shownProducts === 0;
    if (researchSection) researchSection.hidden = shownResearch === 0;
    count.textContent = shown
      ? (es ? shown + ' de ' : shown + ' of ') + entries.length
      : (es ? 'Sin resultados. Prueba otro nombre o tema.' : 'No matches. Try another name or topic.');
    const url = new URL(location.href);
    for (const [key, value] of [['topic', group.value], ['type', status.value], ['q', query.value]]) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    history.replaceState(null, '', url);
    document.querySelectorAll('.language-link').forEach(link => { link.search = url.search; });
  }
  document.querySelector('.filters').hidden = false;
  query.addEventListener('input', show);
  group.addEventListener('change', show);
  status.addEventListener('change', show);
  document.getElementById('clear-filters').addEventListener('click', () => {
    query.value = group.value = status.value = '';
    show();
    query.focus();
  });
  window.addEventListener('pageshow', restore);
  window.addEventListener('popstate', restore);
  restore();
})();
