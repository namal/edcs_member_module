const assert = require('node:assert/strict');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');

const config = JSON.parse(fs.readFileSync(0, 'utf8'));
const profile = fs.mkdtempSync('/tmp/edcs-responsive-');
const chrome = spawn(
  '/usr/bin/google-chrome',
  [
    '--headless=new',
    '--no-sandbox',
    '--disable-dev-shm-usage',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--remote-debugging-port=0',
    `--user-data-dir=${profile}`,
    'about:blank',
  ],
  { stdio: 'ignore' },
);
let socket;

async function main() {
  const portFile = `${profile}/DevToolsActivePort`;
  for (let i = 0; !fs.existsSync(portFile) && i < 100; i++) await delay(75);
  const port = fs.readFileSync(portFile, 'utf8').split('\n')[0];
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket = new WebSocket(
    targets.find((target) => target.type === 'page').webSocketDebuggerUrl,
  );
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true });
    socket.addEventListener('error', reject, { once: true });
  });
  let next = 0;
  const pending = new Map();
  socket.addEventListener('message', (event) => {
    const result = JSON.parse(event.data);
    const item = pending.get(result.id);
    if (!item) return;
    pending.delete(result.id);
    clearTimeout(item.timer);
    if (result.error) item.reject(new Error(JSON.stringify(result.error)));
    else item.resolve(result.result);
  });
  const call = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++next;
      const timer = setTimeout(() => reject(new Error(method)), 15000);
      pending.set(id, { resolve, reject, timer });
      socket.send(JSON.stringify({ id, method, params }));
    });
  const evaluate = async (expression) => {
    const result = await call('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails)
      throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  await call('Page.enable');
  await call('Emulation.setEmulatedMedia', {
    features: [{ name: 'prefers-reduced-motion', value: 'reduce' }],
  });
  fs.mkdirSync(config.report, { recursive: true });
  const report = {
    pages: config.pages,
    skipped: config.skipped,
    issues: [],
    checks: 0,
    dateFields: [],
  };
  for (const [index, page] of config.pages.entries()) {
    if (page.anonymous)
      await call('Network.deleteCookies', {
        name: config.cookie.name,
        url: config.base,
      });
    else await call('Network.setCookie', { ...config.cookie, url: config.base });
    await call('Page.navigate', { url: config.base + page.path });
    for (let attempt = 0; attempt < 100; attempt++) {
      if (
        await evaluate(
          `document.readyState === 'complete' && location.pathname === ${JSON.stringify(page.path.split('?')[0])}`,
        )
      )
        break;
      await delay(50);
    }
    await evaluate(
      `document.querySelectorAll('#main-content details').forEach(details => details.open = true); window.scrollTo(0, 0)`,
    );
    if (page.route === 'member_create') {
      const dates = await evaluate(`(() => {
        const birth = document.getElementById('id_date_of_birth');
        birth.value = '1980-04-15'; birth.dispatchEvent(new Event('input', { bubbles: true }));
        const expected = document.getElementById('id_expected_retirement_date').value;
        const pension = document.getElementById('id_pension_date');
        pension.value = '2038-09-01'; pension.dispatchEvent(new Event('change', { bubbles: true }));
        return { expected, retirement: document.getElementById('id_retirement_date').value,
          count: document.querySelectorAll('#member-form input[type=date]').length };
      })()`);
      assert.equal(dates.expected, '2040-04-15');
      assert.equal(dates.retirement, '2038-09-01');
      assert.equal(dates.count, 6);
    }
    for (const width of [320, 375, 390, 640, 768, 1024, 1280, 1600]) {
      await call('Emulation.setDeviceMetricsOverride', {
        width,
        height: 844,
        deviceScaleFactor: 1,
        mobile: width < 640,
      });
      await delay(60);
      const audit = await evaluate(`(() => {
        const issues = [];
        const root = document.querySelector('#main-content') || document.querySelector('main');
        if (!root) return { issues: [{ kind: 'missing-content' }], dates: [] };
        const visible = el => {
          const style = getComputedStyle(el), box = el.getBoundingClientRect();
          return box.width > 0 && box.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
        };
        const name = el => el.id || el.name || el.textContent.trim().replace(/\\s+/g, ' ').slice(0, 80);
        if (document.documentElement.scrollWidth > innerWidth + 2)
          issues.push({ kind: 'page-overflow', actual: document.documentElement.scrollWidth, viewport: innerWidth });
        for (const el of root.querySelectorAll('input:not([type=hidden]),select,textarea,.btn,.field-label,.field-help,.field-error')) {
          if (!visible(el)) continue;
          let inScrollableTable = false;
          if (el.closest('td,th')) {
            for (let parent = el.parentElement; parent && parent !== root; parent = parent.parentElement) {
              if (['auto', 'scroll'].includes(getComputedStyle(parent).overflowX)) { inScrollableTable = true; break; }
            }
          }
          if (inScrollableTable) continue;
          const box = el.getBoundingClientRect();
          if (box.left < -1 || box.right > innerWidth + 1)
            issues.push({ kind: 'outside-viewport', element: name(el), left: box.left, right: box.right });
          for (let parent = el.parentElement; parent && parent !== root; parent = parent.parentElement) {
            const style = getComputedStyle(parent), bounds = parent.getBoundingClientRect();
            const bordered = parseFloat(style.borderLeftWidth) > 0 && parseFloat(style.borderRightWidth) > 0;
            if ((bordered || ['hidden', 'clip'].includes(style.overflowX)) && (box.left < bounds.left - 1 || box.right > bounds.right + 1)) {
              issues.push({ kind: 'clipped-control', element: name(el), parent: parent.className });
              break;
            }
          }
          if (el.matches('.btn') && (el.scrollWidth > el.clientWidth + 2 || el.scrollHeight > el.clientHeight + 2))
            issues.push({ kind: 'clipped-button-text', element: name(el) });
          if (el.matches('.btn') && box.height < 44)
            issues.push({ kind: 'small-button-target', element: name(el), actual: box.height });
          if (el.matches('.field-input') && parseFloat(getComputedStyle(el).fontSize) < 16)
            issues.push({ kind: 'small-input-text', element: name(el) });
          if (innerWidth < 640 && el.matches('.field-input') && box.width < 160)
            issues.push({ kind: 'narrow-input', element: name(el), actual: box.width });
        }
        for (const container of root.querySelectorAll('form, form div')) {
          if (getComputedStyle(container).display !== 'flex') continue;
          const controls = [...container.children].flatMap(child => {
            if (child.matches('.btn,.field-input') && visible(child)) return [child];
            const inputs = [...child.querySelectorAll('.field-input')].filter(visible);
            return inputs.length === 1 ? inputs : [];
          });
          for (let first = 0; first < controls.length; first++) {
            for (let second = first + 1; second < controls.length; second++) {
              const a = controls[first], b = controls[second];
              if (!a.matches('.field-input') && !b.matches('.field-input')) continue;
              const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
              const sameRow = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top) > 8;
              if (sameRow && Math.abs(ra.bottom - rb.bottom) > 2)
                issues.push({ kind: 'row-control-alignment', elements: [name(a),name(b)], bottoms: [ra.bottom,rb.bottom] });
              if (sameRow && a.matches('.btn') !== b.matches('.btn') && Math.abs(ra.height - rb.height) > 2)
                issues.push({ kind: 'row-control-height', elements: [name(a),name(b)], heights: [ra.height,rb.height] });
            }
          }
        }
        for (const grid of root.querySelectorAll('.grid,.form-grid')) {
          if (getComputedStyle(grid).display !== 'grid') continue;
          const rows = new Map();
          for (const field of grid.children) {
            if (!field.matches('.form-field,label') || !visible(field)) continue;
            const input = [...field.querySelectorAll('.field-input')].find(visible);
            if (!input) continue;
            const row = Math.round(field.getBoundingClientRect().top);
            if (!rows.has(row)) rows.set(row, []);
            rows.get(row).push(input);
          }
          for (const inputs of rows.values()) {
            if (inputs.length < 2) continue;
            const tops = inputs.map(input => input.getBoundingClientRect().top);
            if (Math.max(...tops) - Math.min(...tops) > 2)
              issues.push({ kind: 'field-label-alignment', elements: inputs.map(name), tops });
          }
        }
        const buttons = [];
        for (const button of root.querySelectorAll('.btn')) {
          if (!visible(button)) continue;
          const box = button.getBoundingClientRect(), style = getComputedStyle(button);
          const lineHeight = parseFloat(style.lineHeight);
          const lines = [];
          const walker = document.createTreeWalker(button, NodeFilter.SHOW_TEXT);
          for (let text = walker.nextNode(); text; text = walker.nextNode()) {
            if (!text.textContent.trim()) continue;
            const range = document.createRange(); range.selectNodeContents(text);
            for (const rect of range.getClientRects()) {
              const center = (rect.top + rect.bottom) / 2;
              if (!lines.some(line => Math.abs(line - center) < lineHeight / 2)) lines.push(center);
            }
          }
          const natural = Math.max(parseFloat(style.minHeight), Math.max(1,lines.length) * lineHeight +
            parseFloat(style.paddingTop) + parseFloat(style.paddingBottom) +
            parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth));
          if (box.height > natural + 2)
            issues.push({ kind: 'stretched-button', element: name(button), actual: box.height, expected: natural });
          buttons.push({ label: name(button), height: box.height, expected: natural });
        }
        const dates = [...root.querySelectorAll('input[type=date]')].filter(visible).map(el => ({ id: el.id, width: el.getBoundingClientRect().width, container: el.parentElement.getBoundingClientRect().width }));
        return { issues, dates, buttons };
      })()`);
      report.checks++;
      report.issues.push(
        ...audit.issues.map((issue) => ({
          route: page.route,
          path: page.path,
          width,
          ...issue,
        })),
      );
      if (page.route === 'member_create')
        report.dateFields.push({ width, fields: audit.dates });
      if (page.route === 'member_transfer_list') {
        report.transferButtons ??= [];
        report.transferButtons.push({ width, buttons: audit.buttons });
      }
      if (
        [375, 768, 1600].includes(width) &&
        [
          'member_create',
          'access_user_create',
          'csv_import_list',
          'member_transfer_list',
        ].includes(page.route)
      ) {
        const shot = await call('Page.captureScreenshot', {
          captureBeyondViewport: true,
        });
        fs.writeFileSync(
          `${config.report}/${page.route}-${width}.png`,
          Buffer.from(shot.data, 'base64'),
        );
      }
    }
    if ((index + 1) % 20 === 0)
      process.stdout.write(`Checked ${index + 1}/${config.pages.length} pages.\n`);
  }
  fs.writeFileSync(`${config.report}/report.json`, JSON.stringify(report, null, 2));
  process.stdout.write(
    `${report.checks} viewport checks across ${config.pages.length} pages: ${report.issues.length} issues.\n`,
  );
  for (const issue of report.issues.slice(0, 15))
    process.stdout.write(JSON.stringify(issue) + '\n');
  if (!config.auditOnly)
    assert.equal(report.issues.length, 0, `See ${config.report}/report.json`);
}

main()
  .catch((error) => {
    process.stderr.write(error.stack + '\n');
    process.exitCode = 1;
  })
  .finally(() => {
    socket?.close();
    chrome.kill();
  });
