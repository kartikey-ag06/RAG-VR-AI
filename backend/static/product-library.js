export function mountLibrary(root) {
  const el = id => root.querySelector('#library-' + id);
  const credential = el('credential');
  const product = el('product');
  const doc = el('doc');
  const page = el('page');
  const preview = el('preview');
  let generation = 0;
  let activeRequest;

  function message(text, error = false) {
    const status = el('status');
    status.textContent = text;
    status.classList.toggle('error', error);
  }

  function resetSelect(select, placeholder) {
    select.replaceChildren(new Option(placeholder, ''));
    select.disabled = true;
  }

  async function get(path, signal) {
    const response = await fetch(path, {
      headers: {'X-VR-Token': credential.value.trim()},
      cache: 'no-store',
      signal,
    });
    if (response.status === 401) throw new Error('Access denied. Check your member credential and try again.');
    if (response.status === 403) throw new Error('Your credential does not have access to this library item.');
    if (response.status === 404) throw new Error('This item is no longer available. Reopen the library to refresh your access.');
    if (!response.ok) throw new Error('Could not load the library. Try again.');
    return response.json();
  }

  async function open(level) {
    const run = ++generation;
    activeRequest?.abort();
    activeRequest = new AbortController();
    const {signal} = activeRequest;
    preview.hidden = true;
    el('content').textContent = '';
    page.disabled = true;
    if (level < 2) resetSelect(doc, 'Select a document');
    if (level === 0) resetSelect(product, 'Select a product');
    message(level === 3 ? 'Loading page…' : 'Loading library…');

    try {
      if (level === 0) {
        const products = await get('/api/my-products', signal);
        if (run !== generation) return;
        if (!products.length) return message('No products are assigned to your credential.');
        product.replaceChildren(...products.map(item => new Option(item.name, item.id)));
        product.disabled = false;
      }
      const base = '/api/products/' + encodeURIComponent(product.value) + '/documents';
      if (level < 2) {
        const docs = await get(base, signal);
        if (run !== generation) return;
        if (!docs.length) return message('No documents are available for this product.');
        doc.replaceChildren(...docs.map(item => {
          const option = new Option(item.title || item.name, item.uid);
          option.dataset.pages = item.pages;
          return option;
        }));
        doc.disabled = false;
      }
      const selection = doc.selectedOptions[0];
      const total = Number(selection.dataset.pages);
      page.max = Math.max(1, total || 1);
      if (level < 3) page.value = 1;
      if (!total) {
        page.value = 1;
        return message('This document has no readable pages yet.');
      }
      page.value = Math.min(total, Math.max(1, Math.trunc(page.valueAsNumber || 1)));
      const result = await get(base + '/' + encodeURIComponent(doc.value) + '/pages/' + page.value, signal);
      if (run !== generation) return;
      el('document-title').textContent = selection.textContent;
      el('page-caption').textContent = 'Page ' + page.value + ' of ' + total;
      el('content').textContent = result.text || 'No text on this page.';
      preview.hidden = false;
      message('');
    } catch (error) {
      if (run === generation) message(error.message, true);
    } finally {
      if (run === generation) page.disabled = !(Number(doc.selectedOptions[0]?.dataset.pages) > 1);
    }
  }

  el('login').addEventListener('submit', event => { event.preventDefault(); open(0); });
  credential.addEventListener('input', () => {
    ++generation;
    activeRequest?.abort();
    resetSelect(product, 'Select a product');
    resetSelect(doc, 'Select a document');
    page.value = 1;
    page.max = 1;
    page.disabled = true;
    preview.hidden = true;
    el('content').textContent = '';
    message('Enter your member credential to load the library.');
  });
  product.addEventListener('change', () => open(1));
  doc.addEventListener('change', () => open(2));
  page.addEventListener('change', () => open(3));
}
