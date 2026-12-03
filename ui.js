/* Progressive enhancement. Every operation also works without JavaScript. */
'use strict';
document.documentElement.classList.add('js');
document.querySelectorAll('nav a.active').forEach(a => a.setAttribute('aria-current', 'page'));
document.querySelectorAll('[data-date-query]').forEach(form => {
  const date = form.elements.fecha;
  const status = document.getElementById('date-hint');
  const initial = date.value;
  const calendar = document.getElementById('query-calendar');
  calendar.addEventListener('change', () => {
    if (calendar.value) {
      const [y,m,d] = calendar.value.split('-');
      date.value = `${d}/${m}/${y}`;
      date.dispatchEvent(new Event('input', {bubbles:true}));
      date.focus();
    }
  });
  date.addEventListener('input', () => {
    const dirty = date.value !== initial;
    status.classList.toggle('dirty', dirty);
    status.textContent = dirty ? 'Fecha modificada. Pulse Consultar mora para actualizar todos los resultados.' : 'La fecha coincide con los resultados mostrados.';
  });
  form.addEventListener('submit', () => {
    if (form.checkValidity()) {
      status.textContent = 'Consultando la cuenta a la fecha seleccionada…';
      form.setAttribute('aria-busy', 'true');
    }
  });
});
document.querySelectorAll('form[method="post"]').forEach(form => {
  form.addEventListener('submit', event => {
    if (form.dataset.submitting === 'true') { event.preventDefault(); return; }
    if (!form.checkValidity()) return;
    form.dataset.submitting = 'true';
    form.setAttribute('aria-busy', 'true');
    // Preserve the submit payload; only disable after the submit event finishes.
    setTimeout(() => form.querySelectorAll('button[type="submit"]').forEach(b => { b.dataset.originalLabel = b.textContent; b.disabled = true; b.textContent = 'Procesando…'; }), 0);
  });
});
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form[data-submitting]').forEach(form => { form.dataset.submitting = 'false'; form.removeAttribute('aria-busy'); });
  document.querySelectorAll('button[data-original-label]').forEach(b => { b.disabled = false; b.textContent = b.dataset.originalLabel; });
});
document.querySelectorAll('form[action="/venta"]').forEach(form => {
  const mode = form.elements.modalidad;
  const months = form.elements.meses;
  const update = () => {
    const single = mode.value === 'FIN_DE_MES';
    months.disabled = single;
    months.required = !single;
    months.closest('label').classList.toggle('field-muted', single);
  };
  mode.addEventListener('change', update); update();
});
