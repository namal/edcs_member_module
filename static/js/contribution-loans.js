(() => {
  document
    .querySelectorAll('[data-contribution-form][data-loan-accounts-url]')
    .forEach((form) => {
      const member = form.elements.member;
      const day = form.elements.received_on;
      const rows = form.querySelector('[data-remaining-rows]');
      const template = form.querySelector('[data-remaining-template]');
      const requests = new WeakMap();
      let accountsRequest;
      let timer;
      const activeRows = () =>
        [...rows.querySelectorAll('[data-remaining-row]')].filter(
          (row) => !row.querySelector('[name$="-DELETE"]').checked,
        );
      const updateRow = async (row) => {
        const account = row.querySelector('[data-remaining-account]');
        const amount = row.querySelector('[data-remaining-amount]');
        const panel = row.querySelector('[data-contribution-loan-preview]');
        const details = panel.querySelector('[data-contribution-loan-details]');
        const status = panel.querySelector('[data-loan-status]');
        const loanId = account.value.startsWith('loan:') ? account.value.slice(5) : '';
        panel.hidden = !loanId;
        panel.querySelector('[data-loan-remaining]').textContent = row.querySelector(
          '[data-remaining-row-balance]',
        ).textContent;
        const signature = `${member.value}|${loanId}|${day.value}|${Currency.raw(amount.value)}`;
        const previous = requests.get(row);
        if (previous?.signature === signature && !previous.controller.signal.aborted)
          return;
        previous?.controller.abort();
        details.hidden = true;
        if (!loanId || !member.value || !day.value) return;
        if (!day.checkValidity()) {
          status.textContent = 'Choose today or a past received date.';
          return;
        }
        const controller = new AbortController();
        requests.set(row, { signature, controller });
        status.textContent = 'Calculating loan repayment…';
        const url = new URL(form.dataset.loanPreviewUrl, location.origin);
        url.search = new URLSearchParams({
          member: member.value,
          loan: loanId,
          received_on: day.value,
          amount: Currency.raw(amount.value),
        });
        try {
          const response = await fetch(url, {
            signal: controller.signal,
            cache: 'no-store',
            headers: { Accept: 'application/json' },
          });
          const data = await response.json();
          if (controller.signal.aborted) return;
          if (!response.ok)
            throw new Error(data.error || 'Unable to preview this loan repayment.');
          panel.querySelectorAll('[data-loan-text]').forEach((output) => {
            output.textContent = data[output.dataset.loanText] || '—';
          });
          panel.querySelectorAll('[data-loan-money]').forEach((output) => {
            output.textContent = `LKR ${Currency.format(data[output.dataset.loanMoney])}`;
          });
          details.hidden = false;
          status.textContent = amount.value
            ? 'Review this repayment. Save contribution will post it with the other allocations.'
            : 'Enter the allocated amount to calculate the interest and principal paid.';
        } catch (error) {
          if (controller.signal.aborted) return;
          requests.delete(row);
          status.textContent =
            error.message ||
            'Loan repayment preview is unavailable. Preview the contribution to try again.';
        }
      };
      const update = () => {
        activeRows().forEach(updateRow);
        rows.querySelectorAll('[data-remaining-row]').forEach((row) => {
          if (row.querySelector('[name$="-DELETE"]').checked)
            requests.get(row)?.controller.abort();
        });
      };
      const queue = () => {
        clearTimeout(timer);
        timer = setTimeout(update, 200);
      };
      const replaceLoans = (accounts, clear = false) => {
        const selects = [
          ...rows.querySelectorAll('[data-remaining-account]'),
          ...template.content.querySelectorAll('[data-remaining-account]'),
        ];
        selects.forEach((select) => {
          const selected = select.value;
          const group =
            select.querySelector('optgroup[label="Member loans"]') ||
            select.appendChild(
              Object.assign(document.createElement('optgroup'), {
                label: 'Member loans',
              }),
            );
          group.replaceChildren(
            ...accounts.map(
              (account) => new Option(account.label, `loan:${account.id}`),
            ),
          );
          if (!clear && [...select.options].some((option) => option.value === selected))
            select.value = selected;
          else if (selected.startsWith('loan:')) {
            select.value = '';
            const row = select.closest('[data-remaining-row]');
            if (row) row.querySelector('[data-remaining-amount]').value = '';
          }
        });
        form.dispatchEvent(new Event('change', { bubbles: true }));
      };
      member.addEventListener('change', async () => {
        accountsRequest?.abort();
        const pending = new AbortController();
        accountsRequest = pending;
        replaceLoans([], true);
        if (!member.value) return;
        const url = new URL(form.dataset.loanAccountsUrl, location.origin);
        url.searchParams.set('member', member.value);
        try {
          const response = await fetch(url, {
            signal: pending.signal,
            cache: 'no-store',
            headers: { Accept: 'application/json' },
          });
          if (!response.ok) throw new Error('Unable to load loans');
          const data = await response.json();
          if (!pending.signal.aborted) replaceLoans(data.accounts);
        } catch {
          if (!pending.signal.aborted)
            form.querySelector('[data-remaining-status]').textContent =
              'Loan accounts could not be loaded. Preview the contribution to reload them.';
        }
      });
      form.addEventListener('input', queue);
      form.addEventListener('change', queue);
      form.addEventListener('click', (event) => {
        if (event.target.closest('[data-add-remaining], [data-remove-remaining]'))
          queue();
      });
      update();
      form.dataset.loanAllocationReady = 'true';
    });
})();
