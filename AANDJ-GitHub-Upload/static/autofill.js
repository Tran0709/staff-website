/* Auto-fill: upload a POS report / receipt, the server reads it and the form fills itself.
   Markup: <div class="scan" data-kind="sales|expense" data-target="pos_photo|receipt" data-shop="ID" data-date-url="..."> with
   an <input type="file" class="scan-file"> and a <div class="scan-status">. Filled fields get the .autofilled highlight. */
(function () {
  const csrf = document.querySelector('input[name=_csrf]')?.value;

  function setField(form, name, value) {
    const els = form.querySelectorAll(`[name="${name}"]`);
    if (!els.length) return false;
    const el = els[0];
    if (el.type === 'radio') {
      els.forEach(r => { r.checked = r.value === value; });
      const lab = form.querySelector(`[name="${name}"][value="${value}"]`)?.closest('label');
      if (lab) lab.classList.add('autofilled');
      return true;
    }
    if (el.tagName === 'SELECT' && ![...el.options].some(o => o.value === String(value))) return false;
    el.value = typeof value === 'number' ? String(value) : value;
    el.classList.add('autofilled');
    el.dataset.touched = '1';
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
  }

  document.querySelectorAll('.scan').forEach(box => {
    const form = box.closest('form');
    const input = box.querySelector('.scan-file');
    const status = box.querySelector('.scan-status');
    const target = form.querySelector(`input[type=file][name="${box.dataset.target}"]`);
    input.addEventListener('change', async () => {
      const file = input.files[0];
      if (!file) return;
      box.classList.add('busy');
      status.className = 'scan-status';
      status.textContent = 'Reading ' + file.name + '…';
      const fd = new FormData();
      fd.append('file', file); fd.append('kind', box.dataset.kind); fd.append('shop', box.dataset.shop || ''); fd.append('_csrf', csrf);
      try {
        const res = await fetch('/api/scan', {method: 'POST', body: fd, credentials: 'same-origin'});
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Upload failed');
        // the scanned file becomes the attachment: no need to choose it again
        let tok = form.querySelector(`input[name="${box.dataset.target}_token"]`);
        if (!tok) { tok = document.createElement('input'); tok.type = 'hidden'; tok.name = box.dataset.target + '_token'; form.appendChild(tok); }
        tok.value = data.token;
        if (target) { target.required = false; target.closest('.attach')?.classList.add('done'); }
        const filled = [];
        const f = data.fields || {};
        for (const [k, v] of Object.entries(f)) {
          if (k === 'date') continue;
          if (setField(form, k, v)) filled.push(k);
        }
        box.classList.add('ok');
        status.className = 'scan-status ' + (filled.length ? 'good' : 'warn');
        status.innerHTML = '';
        status.append(data.note + ' ');
        const a = document.createElement('a'); a.href = data.url; a.target = '_blank'; a.textContent = 'View file';
        status.append(a);
        if (f.date && box.dataset.date && f.date !== box.dataset.date) {
          const wrap = document.createElement('div');
          wrap.className = 'scan-date';
          wrap.append('The file is dated ' + f.date + '. ');
          const dateInput = form.querySelector('input[name=date]');
          if (dateInput && dateInput.type === 'date') {
            const b = document.createElement('button'); b.type = 'button'; b.className = 'small secondary'; b.textContent = 'Use that date';
            b.onclick = () => { dateInput.value = f.date; dateInput.classList.add('autofilled'); wrap.remove(); };
            wrap.append(b);
          } else {
            wrap.append('This form is for ' + box.dataset.date + ' – change the date above if needed.');
          }
          status.append(wrap);
        }
        form.dispatchEvent(new Event('input'));
      } catch (e) {
        status.className = 'scan-status warn';
        status.textContent = e.message + ' – you can still type the figures.';
      } finally {
        box.classList.remove('busy');
      }
    });
  });

  // anything the user edits by hand is no longer "auto"
  document.addEventListener('input', e => {
    if (e.isTrusted && e.target.matches('input,select,textarea')) { e.target.dataset.touched = '1'; e.target.classList.remove('autofilled'); }
  });
})();
