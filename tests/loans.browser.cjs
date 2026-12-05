const assert = require('node:assert/strict');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');

const config = JSON.parse(fs.readFileSync(0, 'utf8'));
const profile = fs.mkdtempSync('/tmp/edcs-loans-ui-');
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
const sockets = [];

async function waitFor(callback, label) {
  for (let i = 0; i < 120; i++) {
    try {
      if (await callback()) return;
    } catch {}
    await delay(75);
  }
  throw new Error(`Timed out: ${label}`);
}

async function connect(target) {
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  sockets.push(socket);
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
    clearTimeout(item.timer);
    pending.delete(result.id);
    if (result.error) item.reject(new Error(JSON.stringify(result.error)));
    else item.resolve(result.result);
  });
  const call = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++next;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(method));
      }, 5000);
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
  return { call, evaluate };
}

async function main() {
  const portFile = `${profile}/DevToolsActivePort`;
  await waitFor(() => fs.existsSync(portFile), 'Chrome start');
  const port = fs.readFileSync(portFile, 'utf8').split('\n')[0];
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const page = await connect(targets.find((item) => item.type === 'page'));
  await page.call('Network.setCookie', { ...config.cookie, url: config.base });
  await page.call('Emulation.setDeviceMetricsOverride', {
    width: 1366,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  const navigate = async (path) => {
    await page.call('Page.navigate', { url: config.base + path });
    await waitFor(
      () => page.evaluate("document.readyState==='complete'"),
      'page loaded',
    );
  };
  await navigate('/loans/new/');
  await waitFor(
    () =>
      page.evaluate(
        "document.querySelector('#loan-preview')?.textContent.includes('18666.67')",
      ),
    'default calculation',
  );
  await page.evaluate(`(() => {
    const form=document.querySelector('#loan-form');
    form.elements.member.value='${config.member}';
    form.elements.amount.value='200000';form.elements.period_months.value='24';
    form.elements.first_repayment_date.value='${config.today}';
    form.elements.amount.dispatchEvent(new Event('input',{bubbles:true}));
  })()`);
  await waitFor(
    () =>
      page.evaluate(
        "document.querySelector('#loan-preview').textContent.includes('9666.66')",
      ),
    'rounded component preview',
  );
  await page.evaluate("document.querySelector('#loan-form').requestSubmit()");
  await waitFor(
    () =>
      page.evaluate(
        "/\\/loans\\/\\d+\\/$/.test(location.pathname) && !!document.querySelector('input[value=submit]')",
      ),
    'draft created',
  );
  assert.equal(
    await page.evaluate("document.querySelector('[data-sidebar-group=loans]').open"),
    true,
    'active loan category expanded',
  );
  assert.equal(
    await page.evaluate("document.querySelectorAll('[data-sidebar-group]').length"),
    8,
    'categorised administrator sidebar',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-sidebar-group=membership]').open",
    ),
    false,
    'inactive categories start collapsed',
  );
  await page.evaluate(
    "document.querySelector('[data-sidebar-group=loans] summary').focus()",
  );
  assert.equal(
    await page.evaluate(
      "document.activeElement.matches('[data-sidebar-group=loans] summary')",
    ),
    true,
    'summary receives keyboard focus',
  );
  for (const type of ['keyDown', 'keyUp'])
    await page.call('Input.dispatchKeyEvent', {
      type,
      key: ' ',
      code: 'Space',
      windowsVirtualKeyCode: 32,
    });
  await waitFor(
    () => page.evaluate("!document.querySelector('[data-sidebar-group=loans]').open"),
    'keyboard collapses parent',
  );
  for (const type of ['keyDown', 'keyUp'])
    await page.call('Input.dispatchKeyEvent', {
      type,
      key: ' ',
      code: 'Space',
      windowsVirtualKeyCode: 32,
    });
  await waitFor(
    () => page.evaluate("document.querySelector('[data-sidebar-group=loans]').open"),
    'keyboard expands parent',
  );
  const loanPath = await page.evaluate('location.pathname');
  await page.evaluate(
    "document.querySelector('input[value=submit]').form.requestSubmit()",
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('button[value=approve]')"),
    'submitted',
  );
  await page.evaluate(
    `(() => {const button=document.querySelector('button[value=approve]');button.form.elements.day.value='${config.today}';button.click()})()`,
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('input[value=disburse]')"),
    'loan approved',
  );
  await page.evaluate(
    `(() => {const form=document.querySelector('input[value=disburse]').form;form.elements.day.value='${config.today}';form.elements.reference.value='BROWSER-DISBURSE';form.requestSubmit()})()`,
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('button[value=repay]')"),
    'approved disbursement',
  );
  await navigate('/loan-deductions/new/');
  await waitFor(
    () => page.evaluate("!!document.querySelector('#id_month')"),
    'deduction form',
  );
  await page.evaluate(
    `(() => {const form=document.querySelector('#id_month').form;form.elements.month.value='${config.today.slice(0, 7)}';form.elements.zonal_office.value='${config.office}';form.requestSubmit()})()`,
  );
  await waitFor(
    () =>
      page.evaluate(
        "location.pathname.match(/loan-deductions\\/\\d+/) && document.body.textContent.includes('9666.66')",
      ),
    'dynamic deduction sheet',
  );
  await navigate(loanPath);
  await waitFor(
    () => page.evaluate("!!document.querySelector('button[value=repay]')"),
    'repayment form',
  );
  await page.evaluate(
    `(() => {const button=document.querySelector('button[value=repay]');const form=button.form;form.elements.amount.value='1000';form.elements.day.value='${config.today}';form.elements.reference.value='BROWSER-LOAN-RECEIPT';form.elements.confirmed.checked=true;button.click()})()`,
  );
  await waitFor(
    () => page.evaluate("document.body.textContent.includes('BROWSER-LOAN-RECEIPT')"),
    'received payment audit',
  );
  assert.equal(
    await page.evaluate("document.body.textContent.includes('Partially Paid')"),
    true,
  );
  const shot = await page.call('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: false,
  });
  fs.writeFileSync('/tmp/loan-workflow-desktop.png', Buffer.from(shot.data, 'base64'));
  await page.call('Emulation.setDeviceMetricsOverride', {
    width: 390,
    height: 844,
    deviceScaleFactor: 1,
    mobile: true,
  });
  assert.equal(
    await page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),
    true,
    'mobile width',
  );
  await page.evaluate("document.querySelector('#mobile-menu').click()");
  await waitFor(
    () =>
      page.evaluate(
        "document.querySelector('#mobile-menu').getAttribute('aria-expanded')==='true'",
      ),
    'mobile sidebar opens',
  );
  await page.evaluate(
    "document.querySelector('[data-sidebar-group=loans] summary').click()",
  );
  assert.equal(
    await page.evaluate("document.querySelector('[data-sidebar-group=loans]').open"),
    false,
    'mobile parent collapses',
  );
  await page.evaluate(
    "document.querySelector('[data-sidebar-group=loans] summary').click()",
  );
  assert.equal(
    await page.evaluate("document.querySelector('[data-sidebar-group=loans]').open"),
    true,
    'mobile parent expands',
  );
  const mobile = await page.call('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: false,
  });
  fs.writeFileSync('/tmp/loan-workflow-mobile.png', Buffer.from(mobile.data, 'base64'));
  console.log(
    'Loan browser checks passed: live calculation, customised assignment, approval, disbursement, dynamic deduction sheet, actual receipt, partial-payment status, categorised navigation, keyboard collapse/expand and mobile navigation.',
  );
}
main()
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  })
  .finally(async () => {
    for (const socket of sockets) socket.close();
    chrome.kill('SIGTERM');
    await delay(150);
    fs.rmSync(profile, { recursive: true, force: true });
  });
