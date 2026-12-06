(() => {
  const months = Array.from({ length: 12 }, (_, month) =>
    new Intl.DateTimeFormat('en', { month: 'long' }).format(new Date(2000, month, 1)),
  );
  const parse = (value) => {
    const numeric = /^(\d{4})-(\d{2})(?:-\d{2})?$/.exec(value.trim());
    const named = /^([a-z]+)\s+(\d{1,4})$/i.exec(value.trim());
    const year = Number(numeric?.[1] || named?.[2]);
    const month = numeric
      ? Number(numeric[2])
      : months.findIndex((name) =>
          [name.toLowerCase(), name.slice(0, 3).toLowerCase()].includes(
            named?.[1].toLowerCase(),
          ),
        ) + 1;
    return year >= 1 && year <= 9999 && month >= 1 && month <= 12
      ? `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}`
      : '';
  };
  const format = (value) => {
    const [year, month] = value.split('-').map(Number);
    return `${months[month - 1]} ${year}`;
  };

  document.querySelectorAll('[data-month-picker]').forEach((wrapper) => {
    const input = wrapper.querySelector('input');
    // Browsers with a native month selector retain their built-in calendar.
    if (input.type === 'month') return;
    const button = wrapper.querySelector('[data-month-toggle]');
    const panel = wrapper.querySelector('[data-month-panel]');
    const year = panel.querySelector('[data-month-year]');
    const options = panel.querySelector('[data-month-options]');
    const minimum = input.getAttribute('min') || '0001-01';
    const maximum = input.getAttribute('max') || '9999-12';
    year.min = String(Number(minimum.slice(0, 4)));
    year.max = String(Number(maximum.slice(0, 4)));
    const value = parse(input.value || input.getAttribute('value') || '');
    const display = input.cloneNode();
    display.type = 'text';
    display.removeAttribute('name');
    display.removeAttribute('min');
    display.removeAttribute('max');
    display.id = `${input.id}_display`;
    display.placeholder = 'Select month and year';
    display.autocomplete = 'off';
    display.value = value ? format(value) : input.value;
    display.classList.add('month-display');
    document.querySelectorAll('label').forEach((label) => {
      if (label.htmlFor === input.id) label.htmlFor = display.id;
    });
    input.type = 'hidden';
    input.required = false;
    input.value = value;
    wrapper.insertBefore(display, button);
    button.classList.remove('hidden');
    document.body.append(panel);

    const position = () => {
      const rect = display.getBoundingClientRect();
      panel.style.width = `${Math.min(300, window.innerWidth - 16)}px`;
      panel.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - panel.offsetWidth - 8))}px`;
      const below = rect.bottom + 8;
      panel.style.top = `${below + panel.offsetHeight <= window.innerHeight - 8 ? below : Math.max(8, rect.top - panel.offsetHeight - 8)}px`;
    };
    const close = () => {
      panel.hidden = true;
      button.setAttribute('aria-expanded', 'false');
    };
    const render = () => {
      const validYear = year.value !== '' && year.validity.valid;
      [...options.children].forEach((choice, month) => {
        const candidate = `${String(year.value).padStart(4, '0')}-${String(month + 1).padStart(2, '0')}`;
        choice.disabled = !validYear || candidate < minimum || candidate > maximum;
        choice.setAttribute('aria-pressed', String(candidate === input.value));
      });
    };
    months.forEach((name, index) => {
      const choice = document.createElement('button');
      choice.type = 'button';
      choice.className = 'month-option';
      choice.textContent = name.slice(0, 3);
      choice.setAttribute('aria-label', name);
      choice.addEventListener('click', () => {
        input.value = `${String(year.value).padStart(4, '0')}-${String(index + 1).padStart(2, '0')}`;
        display.value = format(input.value);
        display.setCustomValidity('');
        input.dispatchEvent(new Event('change', { bubbles: true }));
        close();
        display.focus();
      });
      options.append(choice);
    });
    button.addEventListener('click', () => {
      if (!panel.hidden) return close();
      const current = parse(display.value) || new Date().toISOString().slice(0, 7);
      year.value = String(Number(current.slice(0, 4)));
      panel.hidden = false;
      button.setAttribute('aria-expanded', 'true');
      render();
      position();
      year.focus();
    });
    year.addEventListener('input', render);
    display.addEventListener('input', () => {
      const selected = parse(display.value);
      input.value = selected;
      display.setCustomValidity(
        selected && selected >= minimum && selected <= maximum
          ? ''
          : 'Choose a valid month and year.',
      );
    });
    document.addEventListener('pointerdown', (event) => {
      if (!wrapper.contains(event.target) && !panel.contains(event.target)) close();
    });
    panel.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        close();
        button.focus();
      }
      if (event.key === 'Enter' && event.target === year) event.preventDefault();
    });
    window.addEventListener('resize', () => {
      if (!panel.hidden) position();
    });
    window.addEventListener(
      'scroll',
      () => {
        if (!panel.hidden) position();
      },
      true,
    );
  });
})();
