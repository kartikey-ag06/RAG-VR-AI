(() => {
  const form = document.getElementById('work-sign-in');
  const list = document.getElementById('work-list');
  const status = document.getElementById('work-status');
  const paths = {
    cold_chain: ['/cold-chain/capture','Cold-Chain Receiving'],
    qsr_opening: ['/qsr-opening','QSR Opening'],
    warehouse_qc: ['/warehouse','Warehouse QC'],
    healthcare_sop: ['/healthcare','Healthcare SOP'],
    industrial_field_ops: ['/procops','Industrial Field Ops'],
    safety_simulator: ['/safety-simulator','VR Safety Simulator'],
  };
  const filter = document.getElementById('work-filter');
  let refresh = null;
  let generation = 0;
  async function request(token, path, options = {}) {
    const res = await fetch(path, {...options, cache:'no-store', headers:{
      'X-VR-Token':token, 'Content-Type':'application/json',
    }});
    if (!res.ok) throw new Error(res.status === 401 ? 'Enter a valid member access token.' : 'Could not load or update assignments.');
    return res.json();
  }
  function render(rows, token, turn) {
    list.replaceChildren();
    rows.sort((a,b) => Number(a.done)-Number(b.done)
      || (a.due ? Date.parse(a.due) : Infinity) - (b.due ? Date.parse(b.due) : Infinity));
    const now = Date.now();
    const cutoff = now + 7 * 24 * 60 * 60 * 1000;
    const visible = rows.filter(row => {
      if (filter.value === 'all') return true;
      if (row.done || !row.due) return false;
      const due = Date.parse(row.due);
      return filter.value === 'overdue' ? due < now : due >= now && due <= cutoff;
    });
    if (!visible.length && rows.length) status.textContent = 'No assignments match this filter.';
    for (const row of visible) {
      const item = document.createElement('tr');
      const title = document.createElement('strong');
      title.textContent = row.title;
      const product = paths[row.product];
      const link = document.createElement('a');
      if (product) { link.href = product[0]; link.textContent = product[1]; }
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = row.done ? 'Reopen' : 'Mark done';
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          const updated = await request(token, '/api/my-work/' + encodeURIComponent(row.id),
            {method:'PATCH', body:JSON.stringify({done:!row.done})});
          if (turn !== generation) return;
          Object.assign(row, updated);
          render(rows, token, turn);
          status.textContent = updated.done ? 'Assignment completed.' : 'Assignment reopened.';
        } catch (error) {
          if (turn === generation) { button.disabled = false; status.textContent = error.message; }
        }
      });
      const state = document.createElement('span');
      state.className = row.done ? 'queue-pill is-done' : 'queue-pill';
      state.textContent = row.done ? 'Done' : 'Open';
      const priority = document.createElement('span');
      priority.className = row.priority === 'high' ? 'queue-pill is-high' : 'queue-pill';
      priority.textContent = row.priority || 'normal';
      for (const value of [title, product ? link : row.product, priority,
        row.due ? new Date(row.due).toLocaleString() : 'No due date', state, button]) {
        item.insertCell().append(value);
      }
      list.append(item);
    }
  }
  filter.addEventListener('change', () => refresh?.());
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const token = form.elements.credential.value.trim();
    refresh = null;
    filter.disabled = true;
    filter.value = 'all';
    form.elements.credential.value = '';
    const turn = ++generation;
    list.replaceChildren();
    status.textContent = 'Loading assignments…';
    try {
      const rows = await request(token, '/api/my-work');
      if (turn !== generation) return;
      refresh = () => {
        status.textContent = rows.length ? rows.length + ' assigned tasks' : 'No assignments.';
        render(rows, token, turn);
      };
      filter.disabled = false;
      refresh();
    } catch (error) {
      if (turn === generation) status.textContent = error.message;
    }
  });
})();
