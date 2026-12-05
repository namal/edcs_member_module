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
    for (const width of [320, 375, 390, 768, 1280]) {
      await call('Emulation.setDeviceMetricsOverride', {
        width,
        height: 844,
        deviceScaleFactor: 1,
        mobile: width < 640,
      });
      await delay(30);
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
        const dates = [...root.querySelectorAll('input[type=date]')].filter(visible).map(el => ({ id: el.id, width: el.getBoundingClientRect().width, container: el.parentElement.getBoundingClientRect().width }));
        return { issues, dates };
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
      if (
        width === 375 &&
        ['member_create', 'access_user_create', 'member_migration_edit'].includes(
          page.route,
        )
      ) {
        const shot = await call('Page.captureScreenshot', {
          captureBeyondViewport: true,
        });
        fs.writeFileSync(
          `${config.report}/${page.route}.png`,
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
