(function (root) {
  const parse = (value) => {
    const text = String(value ?? '').trim();
    if (!/^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+|)(?:\.\d*)?$/.test(text) || !/\d/.test(text))
      return null;
    return text.replaceAll(',', '');
  };
  const raw = (value) => parse(value) ?? String(value ?? '');
  const format = (value) => {
    const text = parse(value);
    if (text === null) return '—';
    const negative = text.startsWith('-');
    const [whole, fraction = ''] = text.replace(/^[+-]/, '').split('.');
    let cents = BigInt(whole || '0') * 100n + BigInt((fraction + '00').slice(0, 2));
    if ((fraction[2] || '0') >= '5') cents += 1n;
    const groups = String(cents / 100n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    return `${negative ? '-' : ''}${groups}.${String(cents % 100n).padStart(2, '0')}`;
  };
  const minor = (value) => {
    const text = parse(value);
    if (text === null || (text.split('.')[1] || '').length > 2) return null;
    const negative = text.startsWith('-');
    const [whole, fraction = ''] = text.replace(/^[+-]/, '').split('.');
    return (
      (negative ? -1n : 1n) *
      (BigInt(whole || '0') * 100n + BigInt((fraction + '00').slice(0, 2)))
    );
  };
  const refresh = (input) => {
    if (
      input?.dataset.currencyInput &&
      input.value &&
      document.activeElement !== input &&
      minor(input.value) !== null
    )
      input.value = format(input.value);
  };
  const api = { raw, format, minor, refresh };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Currency = api;
  if (typeof document === 'undefined') return;
  const adminCurrency = document.currentScript?.dataset.currencyAdmin === 'true';
  const excludedName = (name) =>
    /rate|percent|ratio/.test(name) ||
    /(?:^|[-_])(count|months|days|years|age|number|id|position|interval|date|name|type)(?:[-_]|$)/.test(
      name,
    );
  const moneyName = (name) =>
    !excludedName(name) &&
    /(?:^|[-_])(amount|salary|principal|interest|debit|credit|balance|payment|installment|instalment|allocation|total|charges)(?:[-_]|$)/.test(
      name,
    );

  const forms = new WeakSet();
  const initialize = (input) => {
    if (input.dataset.currencyInput || input.type !== 'number') return;
    const name = input.name.toLowerCase();
    if (excludedName(name) || (!moneyName(name) && input.step !== '0.01')) return;
    input.dataset.currencyInput = 'true';
    input.type = 'text';
    input.inputMode = 'decimal';
    input.pattern =
      '(?:\\+|-)?(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\\.[0-9]{0,2})?|\\.[0-9]{1,2})';
    let ownError = '';
    const validate = () => {
      if (input.validity.customError && input.validationMessage !== ownError) return;
      const amount = minor(input.value);
      let error = '';
      if (input.value.trim() && amount === null)
        error =
          'Enter a valid amount with up to two decimal places, for example 1,000.00.';
      else if (amount !== null) {
        const minimum = minor(input.min),
          maximum = minor(input.max);
        if (minimum !== null && amount < minimum)
          error = `Amount must be at least ${format(input.min)}.`;
        if (maximum !== null && amount > maximum)
          error = `Amount must be no more than ${format(input.max)}.`;
      }
      ownError = error;
      input.setCustomValidity(error);
    };
    input.addEventListener('focus', () => {
      input.value = raw(input.value);
    });
    input.addEventListener('blur', () => {
      validate();
      refresh(input);
    });
    input.addEventListener('input', validate);
    new MutationObserver(validate).observe(input, {
      attributes: true,
      attributeFilter: ['min', 'max'],
    });
    validate();
    refresh(input);
    if (input.form && !forms.has(input.form)) {
      const form = input.form;
      forms.add(form);
      form.addEventListener('formdata', (event) => {
        for (const field of form.querySelectorAll('[data-currency-input]'))
          if (field.name && !field.disabled && event.formData.has(field.name))
            event.formData.set(field.name, raw(field.value));
      });
      form.addEventListener('reset', () =>
        setTimeout(() => {
          for (const field of form.querySelectorAll('[data-currency-input]')) {
            field.setCustomValidity('');
            refresh(field);
          }
        }, 0),
      );
    }
  };
  const scan = (node) => {
    if (node.matches?.('input[type="number"]')) initialize(node);
    node.querySelectorAll?.('input[type="number"]').forEach(initialize);
    if (adminCurrency)
      node
        .querySelectorAll?.('td[class*="field-"], .form-row .readonly')
        .forEach((cell) => {
          const row = cell.closest('.form-row') || cell;
          const field = [...row.classList]
            .find((name) => name.startsWith('field-'))
            ?.slice(6);
          if (
            field &&
            moneyName(field) &&
            !cell.childElementCount &&
            parse(cell.textContent) !== null
          )
            cell.textContent = format(cell.textContent);
        });
  };
  scan(document);
  new MutationObserver((mutations) => {
    for (const mutation of mutations)
      for (const node of mutation.addedNodes) scan(node);
  }).observe(document.body, { childList: true, subtree: true });
})(typeof window === 'undefined' ? globalThis : window);
