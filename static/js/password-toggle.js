(() => {
  document.querySelectorAll('[data-password-toggle]').forEach((button) => {
    const input = document.getElementById(button.getAttribute('aria-controls'));
    if (!input || input.type !== 'password') return;

    button.classList.remove('hidden');
    button.addEventListener('click', () => {
      const visible = input.type === 'password';
      input.type = visible ? 'text' : 'password';
      button
        .querySelector('[data-password-slash]')
        .classList.toggle('hidden', !visible);
      button.setAttribute('aria-pressed', String(visible));
      button.setAttribute(
        'aria-label',
        `${visible ? 'Hide' : 'Show'} ${button.dataset.passwordLabel}`,
      );
    });
  });
})();
