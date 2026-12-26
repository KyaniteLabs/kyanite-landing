const spanish = document.documentElement.lang === 'es';
for (const form of document.querySelectorAll('.forms-pair form')) {
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('button');
    const status = form.querySelector('output');
    if (button.disabled) return;
    button.disabled = true;
    status.textContent = spanish ? 'Enviando…' : 'Sending…';
    try {
      const response = await fetch(form.action, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(Object.fromEntries(new FormData(form)))
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error();
      const refSuffix = result.ref ? ` (Ref: ${result.ref})` : '';
      if (form.id === 'newsletter-form') {
        status.textContent = spanish ? 'Te has suscrito a Build Notes.' : 'You’re subscribed to Build Notes.';
      } else if (result.delivery === 'email') {
        status.textContent = (spanish ? 'Mensaje enviado.' : 'Message sent.') + refSuffix;
      } else {
        status.textContent = (spanish
          ? 'Guardamos tu consulta, pero el correo falló. Escribe a info@kyanitelabs.tech.'
          : 'Your request was saved, but email delivery failed. Please contact info@kyanitelabs.tech.') + refSuffix;
        return;
      }
      form.reset();
    } catch {
      status.textContent = spanish
        ? 'No se pudo confirmar el envío. Revisa los datos o escribe a info@kyanitelabs.tech.'
        : 'Unable to confirm delivery. Check your details or email info@kyanitelabs.tech.';
    } finally {
      button.disabled = false;
    }
  });
}
