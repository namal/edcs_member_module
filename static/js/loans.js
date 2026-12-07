(() => {
  const form = document.getElementById('loan-form');
  if (!form) return;
  const pairs = [
    ['outstanding_total', 'outstanding_principal', 'outstanding_interest'],
    ['monthly_payment', 'monthly_principal', 'monthly_interest'],
  ];
  const cents = (raw) => {
    raw = Currency.raw(raw);
    if (!/^\d*(?:\.\d{0,2})?$/.test(raw)) return null;
    const [whole, fraction = ''] = raw.split('.');
    return BigInt(whole || '0') * 100n + BigInt((fraction + '00').slice(0, 2));
  };
  function openingTotals() {
    for (const [name, left, right] of pairs) {
      const total = form.elements.namedItem(name);
      if (!total) continue;
      const a = cents(form.elements.namedItem(left).value),
        b = cents(form.elements.namedItem(right).value);
      if (a === null || b === null) {
        total.value = '';
        continue;
      }
      const amount = a + b;
      total.value = `${amount / 100n}.${String(amount % 100n).padStart(2, '0')}`;
      Currency.refresh(total);
    }
  }
  form.addEventListener('input', openingTotals);
  openingTotals();
  if (!form.dataset.calculator) return;
  const preview = document.getElementById('loan-preview');
  const productData = document.getElementById('loan-products');
  const products = productData ? JSON.parse(productData.textContent) : [];
  let timeout, controller;
  async function calculate() {
    if (controller) controller.abort();
    controller = new AbortController();
    const query = new URLSearchParams();
    for (const key of [
      'product',
      'amount',
      'period_months',
      'interest_rate',
      'rate_frequency',
      'calculation_method',
    ]) {
      const field = form.elements.namedItem(key);
      if (field && field.value) query.set(key, Currency.raw(field.value));
    }
    try {
      const response = await fetch(`${form.dataset.calculator}?${query}`, {
        signal: controller.signal,
      });
      const result = await response.json();
      if (!response.ok) {
        preview.textContent = result.error || 'Enter valid loan terms.';
        return;
      }
      preview.textContent = `First monthly principal: LKR ${Currency.format(result.monthly_principal)} · Interest: LKR ${Currency.format(result.monthly_interest)} · Total: LKR ${Currency.format(result.monthly_payment)} · Total interest: LKR ${Currency.format(result.total_interest)} · Total repayment: LKR ${Currency.format(result.total_repayment)}`;
    } catch (error) {
      if (error.name !== 'AbortError')
        preview.textContent =
          'Preview unavailable. Check the loan terms before saving.';
    }
  }
  form.addEventListener('input', () => {
    clearTimeout(timeout);
    timeout = setTimeout(calculate, 250);
  });
  form.elements.namedItem('product')?.addEventListener('change', (event) => {
    const product = products.find((value) => String(value.id) === event.target.value);
    if (product)
      for (const key of ['amount', 'period_months', 'interest_rate']) {
        const field = form.elements.namedItem(key);
        if (field) {
          field.value = product[key];
          Currency.refresh(field);
        }
      }
    calculate();
  });
  calculate();
})();
