(() => {
  const form = document.querySelector('[data-account-transfer-form]');
  if (form) {
    const member = form.elements.member,
      day = form.elements.transfer_date;
    const source = form.elements.from_account,
      target = form.elements.to_target;
    const status = form.querySelector('[data-transfer-status]');
    const panel = form.querySelector('[data-transfer-loan-panel]');
    let accountsRequest, previewRequest, timer, accounts;
    const showAvailable = () => {
      const item = accounts?.sources.find((item) => String(item.id) === source.value);
      form.querySelector('[data-transfer-available]').textContent = item
        ? `LKR ${Currency.format(item.available)}`
        : '—';
      const destination = accounts?.destinations.find(
        (item) => item.value === target.value,
      );
      form.querySelector('[data-transfer-loan-outstanding]').textContent =
        destination?.outstanding
          ? `LKR ${Currency.format(destination.outstanding)}`
          : '—';
    };
    const preview = async () => {
      previewRequest?.abort();
      showAvailable();
      panel.hidden = true;
      form.querySelector('[data-transfer-summary]').hidden = true;
      if (
        !member.value ||
        !day.value ||
        !day.checkValidity() ||
        !source.value ||
        !target.value ||
        !form.elements.amount.value
      )
        return;
      const pending = new AbortController();
      previewRequest = pending;
      const params = new URLSearchParams({
        member: member.value,
        transfer_date: day.value,
        from_account: source.value,
        to_target: target.value,
        amount: Currency.raw(form.elements.amount.value),
      });
      if (form.elements.initiated_by_edcs.checked)
        params.set('initiated_by_edcs', 'on');
      status.textContent = 'Reviewing internal account transfer…';
      try {
        const response = await fetch(`${form.dataset.previewUrl}?${params}`, {
          signal: pending.signal,
          cache: 'no-store',
          headers: { Accept: 'application/json' },
        });
        const data = await response.json();
        if (pending.signal.aborted) return;
        if (!response.ok)
          throw new Error(data.error || 'Unable to preview the transfer.');
        form.querySelector('[data-transfer-closing]').textContent = Currency.format(
          data.source_closing_balance,
        );
        form.querySelector('[data-transfer-summary]').hidden = false;
        if (data.loan) {
          panel.hidden = false;
          panel.querySelector('[data-contribution-loan-details]').hidden = false;
          panel
            .querySelectorAll('[data-loan-text]')
            .forEach(
              (node) => (node.textContent = data.loan[node.dataset.loanText] || '—'),
            );
          panel
            .querySelectorAll('[data-loan-money]')
            .forEach(
              (node) =>
                (node.textContent = `LKR ${Currency.format(data.loan[node.dataset.loanMoney])}`),
            );
        }
        status.textContent =
          'Preview complete. Saving creates a draft for approval.' +
          (data.documents_required
            ? ' This account policy requires supporting documents.'
            : '');
      } catch (error) {
        if (!pending.signal.aborted)
          status.textContent = error.message || 'Transfer preview unavailable.';
      }
    };
    const load = async () => {
      accountsRequest?.abort();
      previewRequest?.abort();
      const pending = new AbortController();
      accountsRequest = pending;
      const oldSource = source.value,
        oldTarget = target.value;
      source.replaceChildren(new Option('Select a source', ''));
      target.replaceChildren(new Option('Select a destination', ''));
      accounts = null;
      showAvailable();
      panel.hidden = true;
      form.querySelector('[data-transfer-summary]').hidden = true;
      form.querySelector('[data-transfer-member-number]').textContent = '—';
      form.querySelector('[data-transfer-ledger]').textContent = '—';
      if (!member.value || !day.value || !day.checkValidity()) return;
      try {
        const params = new URLSearchParams({ member: member.value, date: day.value });
        const response = await fetch(`${form.dataset.accountsUrl}?${params}`, {
          signal: pending.signal,
          cache: 'no-store',
          headers: { Accept: 'application/json' },
        });
        const data = await response.json();
        if (pending.signal.aborted) return;
        if (!response.ok)
          throw new Error(data.error || 'Unable to load member accounts.');
        accounts = data;
        form.querySelector('[data-transfer-member-number]').textContent =
          data.member_no;
        form.querySelector('[data-transfer-ledger]').textContent = data.ledger;
        source.replaceChildren(
          new Option('Select a source', ''),
          ...data.sources.map((item) => new Option(item.label, String(item.id))),
        );
        target.replaceChildren(
          new Option('Select a destination', ''),
          ...data.destinations.map((item) => new Option(item.label, item.value)),
        );
        if ([...source.options].some((item) => item.value === oldSource))
          source.value = oldSource;
        if ([...target.options].some((item) => item.value === oldTarget))
          target.value = oldTarget;
        preview();
      } catch (error) {
        if (!pending.signal.aborted)
          status.textContent = error.message || 'Accounts unavailable.';
      }
    };
    member.addEventListener('change', () => {
      source.value = '';
      target.value = '';
      load();
    });
    day.addEventListener('change', load);
    [source, target, form.elements.amount, form.elements.initiated_by_edcs].forEach(
      (input) => {
        input.addEventListener('input', () => {
          clearTimeout(timer);
          previewRequest?.abort();
          timer = setTimeout(preview, 200);
        });
        input.addEventListener('change', preview);
      },
    );
    load();
    form.dataset.transferReady = 'true';
  }
  const levels = document.querySelector('[data-transfer-levels]');
  levels?.querySelector('[data-level-add]').addEventListener('click', () => {
    const count = levels.querySelector('[name=levels-TOTAL_FORMS]');
    const index = Number(count.value);
    if (index >= 20) return;
    const template = document.createElement('template');
    template.innerHTML = levels
      .querySelector('[data-level-template]')
      .innerHTML.replaceAll('__prefix__', String(index));
    levels.querySelector('[data-level-rows]').append(template.content.cloneNode(true));
    count.value = String(index + 1);
  });
})();
