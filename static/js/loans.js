(() => {
  const form = document.getElementById('loan-form');
  if (!form) return;
  const department = form.dataset.department === 'true';
  const productData = document.getElementById('loan-products');
  const products = productData ? JSON.parse(productData.textContent) : [];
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
      if (department && name === 'monthly_payment') continue;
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
  if (department) {
    const field = (name) => form.elements.namedItem(name);
    const interest = field('monthly_interest');
    const principalField = field('monthly_principal');
    const frequency = field('rate_frequency');
    const preview = document.getElementById('department-interest-preview');
    const reset = document.getElementById('use-calculated-interest');
    const resetPrincipal = document.getElementById('use-calculated-principal');
    const label = form.querySelector(`label[for="${interest.id}"]`);
    const help = document.getElementById(`${interest.id}_helptext`);
    let manual = form.dataset.interestEntered?.trim() === 'true';
    let manualPrincipal = form.dataset.principalEntered?.trim() === 'true';
    let previousFrequency = frequency.value;
    const roundDivide = (value, divisor) => (value + divisor / 2n) / divisor;
    const decimal = (value) =>
      `${value / 100n}.${String(value % 100n).padStart(2, '0')}`;
    function calculateTerms(fill = true) {
      const annual = frequency.value === 'annual';
      label.firstChild.textContent = annual ? 'Yearly interest ' : 'Monthly interest ';
      help.textContent =
        'Calculated from the Loan Master rate. You can edit this amount or leave it blank to calculate automatically.' +
        (annual
          ? ' The yearly amount is divided by 12 for monthly repayments.'
          : ' Monthly interest = (approved loan amount × Loan Master rate ÷ 100) ÷ 12.');
      const product = products.find(
        (item) => String(item.id) === field('loan_name').value,
      );
      const amount = field('amount').value.trim() ? cents(field('amount').value) : null;
      const months = Number(field('period_months').value);
      const automaticPrincipal =
        amount !== null &&
        amount > 0n &&
        Number.isInteger(months) &&
        months >= 1 &&
        months <= 1200
          ? roundDivide(amount, BigInt(months))
          : null;
      resetPrincipal.disabled = automaticPrincipal === null;
      if (!manualPrincipal && fill) {
        principalField.value =
          automaticPrincipal === null ? '' : decimal(automaticPrincipal);
        principalField.dispatchEvent(new Event('input', { bubbles: true }));
        Currency.refresh(principalField);
      }
      let automatic = null;
      if (product && amount !== null && amount > 0n) {
        const [whole, fraction = ''] = String(product.interest_rate).split('.');
        const rate = BigInt(whole) * 10000n + BigInt((fraction + '0000').slice(0, 4));
        automatic = roundDivide(amount * rate, 1000000n * (annual ? 1n : 12n));
      }
      reset.disabled = automatic === null;
      if (!manual && fill) {
        interest.value = automatic === null ? '' : decimal(automatic);
        interest.dispatchEvent(new Event('input', { bubbles: true }));
        Currency.refresh(interest);
      }
      const entered = interest.value.trim() ? cents(interest.value) : automatic;
      const monthly =
        entered === null ? null : annual ? roundDivide(entered, 12n) : entered;
      const principal = principalField.value.trim()
        ? cents(principalField.value)
        : automaticPrincipal;
      const total = monthly === null || principal === null ? null : monthly + principal;
      const firstPrincipal = field('first_installment').value.trim()
        ? cents(field('first_installment').value)
        : months === 1
          ? amount
          : principal;
      const firstInterest = field('first_interest').value.trim()
        ? cents(field('first_interest').value)
        : monthly;
      const firstTotal =
        firstPrincipal === null || firstInterest === null
          ? null
          : firstPrincipal + firstInterest;
      field('monthly_payment').value = total === null ? '' : decimal(total);
      Currency.refresh(field('monthly_payment'));
      const messages = [];
      if (automaticPrincipal !== null)
        messages.push(
          `Calculated monthly principal: LKR ${Currency.format(decimal(automaticPrincipal))} (${Currency.format(decimal(amount))} ÷ ${months} months).`,
        );
      if (automatic !== null)
        messages.push(
          `Calculated ${annual ? 'yearly' : 'monthly'} interest: LKR ${Currency.format(decimal(automatic))} (${Currency.format(decimal(amount))} × ${product.interest_rate} ÷ 100${annual ? '' : ' ÷ 12'}).`,
        );
      if (monthly !== null)
        messages.push(
          `${manual ? 'Manual' : 'Calculated'} monthly interest used: LKR ${Currency.format(decimal(monthly))}${annual ? ' (yearly interest ÷ 12)' : ''}.`,
        );
      if (firstTotal !== null)
        messages.push(
          `First month payment: LKR ${Currency.format(decimal(firstTotal))} (First installment + First interest).`,
        );
      if (total !== null)
        messages.push(
          `From the second month: LKR ${Currency.format(decimal(total))} per month.`,
        );
      if (
        amount !== null &&
        principal !== null &&
        firstPrincipal !== null &&
        Number.isInteger(months) &&
        months >= 1 &&
        months <= 1200
      ) {
        const finalPrincipal =
          months === 1
            ? amount
            : amount - firstPrincipal - principal * BigInt(months - 2);
        messages.push(
          months === 1 && firstPrincipal !== amount
            ? 'For a one-month loan, First installment must equal the approved amount.'
            : finalPrincipal > 0n
              ? `Final principal instalment: LKR ${Currency.format(decimal(finalPrincipal))}.`
              : 'Reduce the monthly principal or the repayment period to leave principal for the final instalment.',
        );
      }
      preview.textContent =
        messages.join(' ') ||
        'Select a loan and enter the approved amount to calculate interest.';
    }
    let updating = false;
    function update(fill = true) {
      if (updating) return;
      updating = true;
      try {
        calculateTerms(fill);
      } finally {
        updating = false;
      }
    }
    form.addEventListener('input', (event) => {
      if (updating) return;
      if (event.target === interest) {
        manual = interest.value.trim() !== '';
        update(false);
      } else if (event.target === principalField) {
        manualPrincipal = principalField.value.trim() !== '';
        update(false);
      } else update();
    });
    form.addEventListener('change', (event) => {
      if (event.target === frequency && frequency.value !== previousFrequency) {
        const entered = cents(interest.value);
        if (manual && entered !== null) {
          interest.value = decimal(
            frequency.value === 'annual' ? entered * 12n : roundDivide(entered, 12n),
          );
          Currency.refresh(interest);
        }
        previousFrequency = frequency.value;
      }
      update();
    });
    reset.addEventListener('click', () => {
      manual = false;
      update();
    });
    resetPrincipal.addEventListener('click', () => {
      manualPrincipal = false;
      update();
    });
    update();
  }
  if (!form.dataset.calculator) return;
  const preview = document.getElementById('loan-preview');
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
