(() => {
  document.querySelectorAll('[data-repayment-form]').forEach((form) => {
    const amount = form.elements.amount;
    const day = form.elements.day;
    const action = form.elements.action;
    const confirmed = form.elements.confirmed;
    const message = form.querySelector('[data-preview-message]');
    const breakdown = form.querySelector('[data-preview-breakdown]');
    const buttons = form.querySelectorAll('button[type="submit"], button:not([type])');
    let timer;
    let controller;
    let ready = false;
    const signature = () =>
      `${Currency.raw(amount.value)}|${day.value}|${action.value}`;
    let reviewed = '';
    const invalidate = () => {
      clearTimeout(timer);
      controller?.abort();
      ready = false;
      confirmed.checked = false;
      confirmed.disabled = true;
      breakdown.hidden = true;
      buttons.forEach((button) => (button.disabled = true));
    };
    const refresh = async () => {
      invalidate();
      if (!amount.value || !day.value) {
        message.textContent =
          'Enter the received amount and date to review the repayment allocation.';
        return;
      }
      if (!day.checkValidity()) {
        message.textContent =
          'Choose today or any past date. Future received dates are not allowed.';
        return;
      }
      const requested = signature();
      const pending = new AbortController();
      controller = pending;
      message.textContent = 'Calculating repayment allocation…';
      const params = new URLSearchParams({
        amount: Currency.raw(amount.value),
        day: day.value,
        action: action.value,
      });
      try {
        const response = await fetch(`${form.dataset.previewUrl}?${params}`, {
          signal: pending.signal,
          headers: { Accept: 'application/json' },
          cache: 'no-store',
        });
        const data = await response.json();
        if (requested !== signature() || pending.signal.aborted) return;
        if (!response.ok)
          throw new Error(data.error || 'Unable to calculate the repayment.');
        form.querySelectorAll('[data-preview-value]').forEach((value) => {
          value.textContent = `LKR ${Currency.format(data[value.dataset.previewValue])}`;
        });
        breakdown.hidden = false;
        message.textContent = data.later_receipts_recalculated
          ? `Review this allocation. ${data.later_receipts_recalculated} later receipt(s) will be recalculated in received-date order.`
          : 'Review this allocation, then confirm the payment was received and reconciled.';
        confirmed.disabled = false;
        ready = true;
        reviewed = requested;
        buttons.forEach((button) => (button.disabled = false));
      } catch (error) {
        if (pending.signal.aborted) return;
        message.textContent =
          error.message || 'Unable to calculate the repayment. Try again.';
      }
    };
    [amount, day, action].forEach((input) => {
      input.addEventListener('input', () => {
        invalidate();
        message.textContent = 'Calculating repayment allocation…';
        timer = setTimeout(refresh, 200);
      });
      input.addEventListener('change', refresh);
    });
    form.addEventListener('submit', (event) => {
      if (!ready || reviewed !== signature()) {
        event.preventDefault();
        refresh();
      }
    });
    refresh();
  });
})();
