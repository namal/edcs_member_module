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
  const page = await connect(targets.find((target) => target.type === 'page'));
  await page.call('Network.setCookie', { ...config.cookie, url: config.base });
  await page.call('Page.navigate', {
    url: `${config.base}/account-transfers/new/?member=${config.member}`,
  });
  await waitFor(
    () =>
      page.evaluate(
        `document.querySelector('#id_to_target')?.querySelectorAll('option[value^="loan:"]').length === 2`,
      ),
    'both member loans loaded',
  );
  const dateMax = await page.evaluate(
    "document.querySelector('#id_transfer_date').max",
  );
  assert.ok(dateMax);
  await page.evaluate(`document.querySelector('#id_transfer_date').value='9999-12-31'`);
  assert.equal(
    await page.evaluate(
      "document.querySelector('#id_transfer_date').validity.rangeOverflow",
    ),
    true,
  );
  await page.evaluate(
    `document.querySelector('#id_transfer_date').value='${config.past}';document.querySelector('#id_transfer_date').dispatchEvent(new Event('change',{bubbles:true}))`,
  );
  await waitFor(
    () =>
      page.evaluate(
        `!!document.querySelector('#id_from_account option[value="${config.source}"]')`,
      ),
    'past accounts',
  );
  await page.evaluate(`(() => {
    const form=document.querySelector('[data-account-transfer-form]');
    form.elements.from_account.value='${config.source}';
    form.elements.to_target.value='loan:${config.loan}';
    form.elements.amount.value='15000';
    form.elements.reason.value='Member unable to pay; recover from Special Deposit';
    form.elements.initiated_by_edcs.checked=true;
    form.elements.amount.dispatchEvent(new Event('change',{bubbles:true}));
  })()`);
  await waitFor(
    () => page.evaluate("!document.querySelector('[data-transfer-loan-panel]').hidden"),
    'central repayment preview',
  );
  const money = (key) =>
    page.evaluate(
      `document.querySelector('[data-loan-money=${key}]').textContent.trim()`,
    );
  assert.equal(await money('interest_paid'), 'LKR 2,000.00');
  assert.equal(await money('principal_paid'), 'LKR 13,000.00');
  assert.equal(await money('closing_principal'), 'LKR 287,000.00');
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-transfer-closing]').textContent.trim()",
    ),
    '135,000.00',
  );
  await page.call('Emulation.setDeviceMetricsOverride', {
    width: 390,
    height: 844,
    deviceScaleFactor: 1,
    mobile: true,
  });
  assert.equal(
    await page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),
    true,
    'mobile form fits',
  );
  await page.evaluate(
    "document.querySelector('[data-account-transfer-form] button').click()",
  );
  await waitFor(
    () =>
      page.evaluate(
        "location.pathname.match(/account-transfers\\/\\d+\\/$/) && document.body.textContent.includes('Draft')",
      ),
    'saved draft',
  );
  const path = await page.evaluate('location.pathname');
  await page.evaluate("document.querySelector('button[value=submit]').click()");
  await waitFor(
    () => page.evaluate("document.body.textContent.includes('Pending Approval')"),
    'submitted for independent review',
  );
  // Even an operator with approval permission cannot approve their own request.
  await page.evaluate(
    "document.querySelector('[name=authorization_verified]').checked=true;document.querySelector('button[value=approve]').click()",
  );
  await waitFor(
    () =>
      page.evaluate(
        "document.title.includes('Access restricted') || document.body.textContent.includes('403')",
      ),
    'self approval blocked',
  );
  await page.call('Network.setCookie', { ...config.adminCookie, url: config.base });
  await page.call('Page.navigate', { url: config.base + path });
  await waitFor(
    () => page.evaluate("!!document.querySelector('button[value=approve]')"),
    'independent review loaded',
  );
  assert.equal(
    await page.evaluate("document.querySelector('[name=review_hash]').value.length>20"),
    true,
  );
  await page.evaluate(
    "document.querySelector('[name=authorization_verified]').checked=true;document.querySelector('button[value=approve]').click()",
  );
  await waitFor(
    () =>
      page.evaluate(
        "document.body.textContent.includes('Completed') && !document.querySelector('button[value=approve]')",
      ),
    'approved financial posting',
  );
  assert.equal(await money('closing_principal'), '287,000.00');
  await page.call('Network.setCookie', { ...config.cookie, url: config.base });
  await page.call('Page.navigate', { url: config.base + path });
  await waitFor(
    () => page.evaluate("!!document.querySelector('button[value=reverse]')"),
    'reversal requester',
  );
  await page.evaluate(
    `(() => {const form=document.querySelector('button[value=reverse]').form;form.elements.reason.value='Approved correction of recovery';form.querySelector('button[value=reverse]').click()})()`,
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('button[value=approve_reversal]')"),
    'reversal pending',
  );
  await page.call('Network.setCookie', { ...config.adminCookie, url: config.base });
  await page.call('Page.navigate', { url: config.base + path });
  await waitFor(
    () => page.evaluate("!!document.querySelector('button[value=approve_reversal]')"),
    'independent reversal review',
  );
  await page.evaluate(
    "document.querySelector('button[value=approve_reversal]').click()",
  );
  await waitFor(
    () =>
      page.evaluate(
        "document.body.textContent.includes('Reversed') && !document.querySelector('button[value=approve_reversal]')",
      ),
    'reversal complete',
  );
  await page.call('Page.navigate', {
    url: `${config.base}/account-transfers/history/`,
  });
  await waitFor(
    () => page.evaluate("document.body.textContent.includes('Reversed')"),
    'separate history',
  );
  console.log(
    'Account transfer browser workflow passed: dynamic accounts, past dates, allocation preview, mobile form, independent approval, self approval prevention, posting, reversal and history.',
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
