(() => {
  document.querySelectorAll('[data-debit-credit-loans]').forEach((form) => {
    const member = form.elements.member;
    const account = form.elements.payment_type;
    const day = form.elements.transaction_date;
    const debit = form.elements.debit;
    const credit = form.elements.credit;
    const hash = form.elements.loan_review_hash;
    const confirmed = form.elements.loan_confirmed;
    const panel = form.querySelector('[data-entry-loan-preview]');
    const details = panel.querySelector('[data-contribution-loan-details]');
    const status = panel.querySelector('[data-entry-loan-status]');
    const save = form.querySelector('button[data-submit-label]');
    const originalDateMax = day.getAttribute('max');
    let timer;
    let previewRequest;
    let accountsRequest;
    let ready = false;
    let reviewed = '';
    const isLoan = () => account.value.startsWith('loan:');
    const signature = () =>
      `${member.value}|${account.value}|${day.value}|${Currency.minor(credit.value)?.toString() ?? Currency.raw(credit.value)}`;
    const invalidate = () => {
      clearTimeout(timer);
      previewRequest?.abort();
      ready = false;
      hash.value = '';
      confirmed.checked = false;
      confirmed.disabled = true;
      details.hidden = true;
      save.disabled = isLoan();
    };
    const sync = () => {
      const loan = isLoan();
      panel.hidden = !loan;
      form.querySelector('[data-deposit-interest]').hidden = loan;
      debit.readOnly = loan;
      confirmed.required = loan;
      if (loan) {
        debit.value = '0.00';
        day.max = form.dataset.loanToday;
      } else if (originalDateMax === null) day.removeAttribute('max');
      else day.max = originalDateMax;
      return loan;
    };
    const refresh = async () => {
      invalidate();
      if (!sync()) return;
      if (!member.value || !day.value || !day.checkValidity()) {
        status.textContent =
          'Select a member and a transaction date on or before today.';
        return;
      }
      const requested = signature();
      const pending = new AbortController();
      previewRequest = pending;
      const url = new URL(form.dataset.loanPreviewUrl, location.origin);
      url.search = new URLSearchParams({
        member: member.value,
        loan: account.value.slice(5),
        received_on: day.value,
        amount: Currency.raw(credit.value),
      });
      status.textContent = 'Calculating loan repayment allocation…';
      try {
        const response = await fetch(url, {
          signal: pending.signal,
          cache: 'no-store',
          headers: { Accept: 'application/json' },
        });
        const data = await response.json();
        if (pending.signal.aborted || requested !== signature()) return;
        if (!response.ok)
          throw new Error(data.error || 'Unable to calculate this loan repayment.');
        panel.querySelectorAll('[data-loan-text]').forEach((output) => {
          output.textContent = data[output.dataset.loanText] || '—';
        });
        panel.querySelectorAll('[data-loan-money]').forEach((output) => {
          output.textContent = `LKR ${Currency.format(data[output.dataset.loanMoney])}`;
        });
        details.hidden = false;
        const amount = Currency.minor(credit.value);
        ready = amount !== null && amount > 0n;
        reviewed = requested;
        hash.value = data.fingerprint;
        confirmed.disabled = !ready;
        save.disabled = !ready;
        status.textContent = ready
          ? 'Review this allocation, confirm the repayment, then save the credit.'
          : 'Enter a positive credit amount to repay this loan.';
      } catch (error) {
        if (!pending.signal.aborted)
          status.textContent =
            error.message || 'Loan repayment preview is unavailable. Try again.';
      }
    };
    const changed = () => {
      invalidate();
      sync();
      if (isLoan()) {
        status.textContent = 'Calculating loan repayment allocation…';
        timer = setTimeout(refresh, 200);
      }
    };
    [account, day, credit].forEach((input) => {
      input.addEventListener('input', changed);
      input.addEventListener('change', changed);
    });
    [form.elements.reference, form.elements.description].forEach((input) => {
      input.addEventListener('input', () => {
        if (isLoan()) confirmed.checked = false;
      });
    });
    member.addEventListener('change', async () => {
      accountsRequest?.abort();
      const pending = new AbortController();
      accountsRequest = pending;
      const selected = account.value;
      const group =
        account.querySelector('optgroup[label="Member loans"]') ||
        account.appendChild(
          Object.assign(document.createElement('optgroup'), { label: 'Member loans' }),
        );
      group.replaceChildren();
      if (selected.startsWith('loan:')) account.value = '';
      account.dispatchEvent(new Event('change', { bubbles: true }));
      if (!member.value) return;
      const url = new URL(form.dataset.loanAccountsUrl, location.origin);
      url.searchParams.set('member', member.value);
      try {
        const response = await fetch(url, {
          signal: pending.signal,
          cache: 'no-store',
          headers: { Accept: 'application/json' },
        });
        if (!response.ok) throw new Error('Loan accounts unavailable');
        const data = await response.json();
        if (pending.signal.aborted) return;
        group.replaceChildren(
          ...data.accounts.map((item) => new Option(item.label, `loan:${item.id}`)),
        );
        account.dispatchEvent(new Event('change', { bubbles: true }));
      } catch {
        if (!pending.signal.aborted)
          status.textContent =
            'Loan accounts could not be loaded. Reload the entry form to try again.';
      }
    });
    form.addEventListener('submit', (event) => {
      if (!isLoan()) return;
      if (!ready || reviewed !== signature()) {
        event.preventDefault();
        refresh();
      }
    });
    refresh();
    form.dataset.loanEntryReady = 'true';
  });
})();
