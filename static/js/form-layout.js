(() => {
  const root = document.getElementById('main-content');
  if (!root) return;

  let frame = 0;
  const observed = new WeakSet();
  const schedule = () => {
    if (!frame) frame = requestAnimationFrame(alignFields);
  };
  const observer = new ResizeObserver(schedule);

  function alignFields() {
    frame = 0;
    const grids = [...root.querySelectorAll('.grid, .form-grid')];
    const groups = grids.map((grid) => {
      if (!observed.has(grid)) {
        observer.observe(grid);
        observed.add(grid);
      }
      return {
        grid,
        fields: [...grid.children].flatMap((field) => {
          const label = field.matches('.form-field')
            ? field.querySelector(':scope > .field-label')
            : null;
          const inputs = label
            ? field.querySelectorAll('.field-input')
            : field.matches('label')
              ? field.querySelectorAll(':scope > .field-input')
              : [];
          const input = [...inputs].find((control) => {
            const box = control.getBoundingClientRect();
            return box.width > 0 && box.height > 0;
          });
          if (!input) return [];
          if (label) label.style.removeProperty('min-height');
          else input.style.removeProperty('margin-top');
          return [{ field, label, input }];
        }),
      };
    });

    // Match control positions only within the same visible grid row. Single
    // column forms keep their natural label height and spacing.
    for (const { grid, fields } of groups) {
      if (!getComputedStyle(grid).display.includes('grid')) continue;
      const rows = new Map();
      for (const item of fields) {
        const box = item.field.getBoundingClientRect();
        if (!box.width || !box.height) continue;
        const top = Math.round(box.top);
        item.offset = item.input.getBoundingClientRect().top - box.top;
        item.height = item.label?.getBoundingClientRect().height;
        item.margin = parseFloat(getComputedStyle(item.input).marginTop) || 0;
        if (!rows.has(top)) rows.set(top, []);
        rows.get(top).push(item);
      }
      for (const row of rows.values()) {
        const offset = Math.max(...row.map((item) => item.offset));
        for (const item of row) {
          const difference = offset - item.offset;
          if (difference < 1) continue;
          if (item.label) item.label.style.minHeight = `${item.height + difference}px`;
          else item.input.style.marginTop = `${item.margin + difference}px`;
        }
      }
    }
  }

  new MutationObserver(schedule).observe(root, { childList: true, subtree: true });
  window.addEventListener('resize', schedule);
  document.fonts.ready.then(schedule);
  schedule();
})();
