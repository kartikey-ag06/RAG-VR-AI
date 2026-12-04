// vr-shell.js - shared top navigation for the VR_RAG web pages + a live server status pill + window.vrToast().
(function () {
  const productUI = document.body.classList.contains('product-ui');
  const documentsPath = '/product-library';
  const here = location.pathname.replace(/\/$/, '') || '/';
  const PAGES = [
    ['/workspace', '🗂', 'Workspaces'],
    [productUI ? documentsPath : '/upload', '📄', 'Documents'],
    ...(productUI ? [['/upload', '↑', 'Upload']] : []),
    ['/procops', '📈', productUI ? 'Field Ops' : 'ProcOps'],
    ['/expert', '🎧', 'Expert'],
    ['/admin', '⚙', 'Admin'],
  ];
  const logo = '<svg width="30" height="18" viewBox="0 0 60 36" fill="none"><defs><linearGradient id="vrg" x1="0" x2="1">' +
    '<stop offset="0" stop-color="#4fb3ff"/><stop offset="1" stop-color="#8b6cff"/></linearGradient></defs>' +
    '<rect x="3" y="6" width="22" height="20" rx="8" stroke="url(#vrg)" stroke-width="4"/>' +
    '<rect x="35" y="6" width="22" height="20" rx="8" stroke="url(#vrg)" stroke-width="4"/>' +
    '<path d="M25 14h10" stroke="url(#vrg)" stroke-width="4" stroke-linecap="round"/></svg>';
  const nav = document.createElement('nav');
  nav.className = 'vr-nav';
  nav.setAttribute('aria-label', 'Main navigation');
  nav.innerHTML = `<a class="vr-brand" href="${productUI ? '/workspace' : '/upload'}">${logo}<span>VR_RAG <small>· AI glasses console</small></span></a>
    <div class="vr-links">${PAGES.map(([u, i, t]) => `<a href="${u}"${here === u ? ' class="on" aria-current="page"' : ''}>${i} ${t}</a>`).join('')}</div>
    <span class="vr-status" title="Server status"><i class="vr-dot"></i><span id="vr-st">connecting…</span></span>
    <a class="btn primary vr-launch" href="/" target="_blank" rel="noopener">🥽 Open glasses</a>`;
  document.body.prepend(nav);

  if (productUI && !document.body.classList.contains('workflow-ui') && here !== documentsPath) {
    const original = document.querySelector('body > main');
    if (original) enableLibraryNavigation(original);
  }

  function enableLibraryNavigation(original) {
    const originalTitle = document.title;
    let library = null;
    let pending = false;
    let navigation = 0;
    let returnFocus = null;
    let returnScroll = 0;
    let libraryTitle = '';

    function markCurrent(path) {
      for (const link of nav.querySelectorAll('.vr-links a')) {
        const current = new URL(link.href).pathname === path;
        link.classList.toggle('on', current);
        if (current) link.setAttribute('aria-current', 'page');
        else link.removeAttribute('aria-current');
      }
    }

    async function showLibrary(push) {
      if (pending) return;
      const attempt = ++navigation;
      if (!library) {
        pending = true;
        try {
          const [response, {mountLibrary}] = await Promise.all([
            fetch(documentsPath, {headers: {Accept: 'text/html'}}),
            import('/theme/product-library.js'),
          ]);
          if (!response.ok) throw new Error('Library request failed.');
          const page = new DOMParser().parseFromString(await response.text(), 'text/html');
          const content = page.querySelector('main.document-library');
          if (!content) throw new Error('Library content unavailable.');
          if (attempt !== navigation) return;
          library = document.importNode(content, true);
          library.hidden = true;
          original.after(library);
          mountLibrary(library);
          libraryTitle = page.title;
        } catch {
          if (attempt === navigation) {
            window.vrToast('Could not open Documents. Select Documents to try again.', 'bad');
          }
          return;
        } finally {
          if (attempt === navigation) pending = false;
        }
      }
      if (!original.hidden) returnScroll = window.scrollY;
      if (push && location.pathname !== documentsPath) history.pushState(null, '', documentsPath);
      original.hidden = true;
      library.hidden = false;
      document.title = libraryTitle;
      markCurrent(documentsPath);
      window.scrollTo(0, 0);
      library.querySelector('h1').focus({preventScroll: true});
    }

    function restoreOriginal(focus) {
      if (!library || library.hidden) return;
      library.hidden = true;
      original.hidden = false;
      document.title = originalTitle;
      markCurrent(here);
      window.scrollTo(0, returnScroll);
      focus?.focus({preventScroll: true});
    }

    document.addEventListener('click', event => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target.closest('a[href]');
      if (!link || link.target || link.hasAttribute('download') || link.origin !== location.origin ||
          link.search || link.hash) return;
      if (link.pathname === documentsPath) {
        event.preventDefault();
        if (library && !library.hidden) return;
        returnFocus = link;
        void showLibrary(true);
      } else if (link.pathname === here && library && !library.hidden && nav.contains(link)) {
        event.preventDefault();
        history.pushState(null, '', link.href);
        restoreOriginal(link);
      }
    });

    window.addEventListener('popstate', () => {
      if (location.pathname === documentsPath) {
        void showLibrary(false);
        return;
      }
      ++navigation;
      pending = false;
      restoreOriginal(returnFocus);
    });
  }

  async function status() {
    const dot = nav.querySelector('.vr-dot'), el = nav.querySelector('#vr-st');
    try {
      const s = await (await fetch('/api/grok/status', { cache: 'no-store' })).json();
      dot.classList.remove('off');
      el.textContent = `${s.docs} docs · ${s.provider || 'no AI'}${s.model ? ' ' + s.model.split('/').pop() : ''} · ${s.storage === 'postgres+pgvector' ? 'Neon pgvector' : 'local'} · ${s.search}`;
    } catch { dot.classList.add('off'); el.textContent = 'server offline'; }
  }
  status(); setInterval(() => { if (!document.hidden) status(); }, 60000);

  let box;
  window.vrToast = function (text, kind = 'info', ms = 3500) {
    if (!box) { box = document.createElement('div'); box.className = 'vr-toasts'; document.body.appendChild(box); }
    const d = document.createElement('div'); d.className = 'vr-toast ' + kind; d.textContent = text;
    box.appendChild(d); setTimeout(() => d.remove(), ms);
  };
})();
