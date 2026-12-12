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
  await page.call('Emulation.setDeviceMetricsOverride', {
    width: 1366,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await page.call('Page.navigate', {
    url: `${config.base}/contributions/new/?member=${config.member}`,
  });
  await waitFor(
    () =>
      page.evaluate(
        "document.querySelector('[data-contribution-form]')?.dataset.loanAllocationReady === 'true'",
      ),
    'contribution form',
  );
  const loanCount = () =>
    page.evaluate(
      "document.querySelector('[data-remaining-account]').querySelectorAll('option[value^=\"loan:\"]').length",
    );
  assert.equal(await loanCount(), 2, 'each member loan is individually selectable');
  await page.evaluate(
    "document.querySelector('#id_member').value=''; document.querySelector('#id_member').dispatchEvent(new Event('change',{bubbles:true}))",
  );
  await waitFor(
    async () => (await loanCount()) === 0,
    'changing member clears stale loan accounts',
  );
  await page.evaluate(
    `document.querySelector('#id_member').value='${config.member}'; document.querySelector('#id_member').dispatchEvent(new Event('change',{bubbles:true}))`,
  );
  await waitFor(
    async () => (await loanCount()) === 2,
    'loans reload dynamically for selected member',
  );
  await page.evaluate(`(() => {
    const form=document.querySelector('[data-contribution-form]');
    form.elements.amount.value='22200';
    form.elements.amount.dispatchEvent(new Event('input',{bubbles:true}));
    form.elements.received_on.value='${config.past}';
    form.elements.received_on.dispatchEvent(new Event('change',{bubbles:true}));
    form.elements.reference.value='BROWSER-CONTRIBUTION-LOANS';
    const row=form.querySelector('[data-remaining-row]');
    row.querySelector('[data-remaining-account]').value='loan:${config.loan}';
    row.querySelector('[data-remaining-amount]').value='15000';
    row.querySelector('[data-remaining-amount]').dispatchEvent(new Event('input',{bubbles:true}));
    form.querySelector('[data-add-remaining]').click();
    const second=form.querySelectorAll('[data-remaining-row]')[1];
    second.querySelector('[data-remaining-account]').value='loan:${config.secondLoan}';
    second.querySelector('[data-remaining-amount]').value='5000';
    second.querySelector('[data-remaining-amount]').dispatchEvent(new Event('input',{bubbles:true}));
    form.querySelector('[data-add-remaining]').click();
    const third=form.querySelectorAll('[data-remaining-row]')[2];
    third.querySelector('[data-remaining-account]').value='${config.deposit}';
    third.querySelector('[data-remaining-amount]').value='500';
    third.querySelector('[data-remaining-amount]').dispatchEvent(new Event('input',{bubbles:true}));
  })()`);
  await waitFor(
    () =>
      page.evaluate(
        "[...document.querySelectorAll('[data-contribution-loan-preview]')].filter(panel=>!panel.hidden && !panel.querySelector('[data-contribution-loan-details]').hidden).length===2",
      ),
    'both loan breakdowns',
  );
  const field = (key) =>
    page.evaluate(
      `document.querySelector('[data-remaining-row] [data-loan-money=${key}]').textContent.trim()`,
    );
  assert.equal(await field('interest_paid'), 'LKR 2,000.00');
  assert.equal(await field('principal_paid'), 'LKR 13,000.00');
  assert.equal(await field('closing_principal'), 'LKR 287,000.00');
  assert.equal(await field('principal_due'), 'LKR 16,666.67');
  assert.equal(await field('interest_due'), 'LKR 2,000.00');
  assert.equal(await field('expected_repayment'), 'LKR 18,666.67');
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-remaining-balance]').textContent.trim()",
    ),
    '0.00',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-loan-text=received_on]').textContent.trim()",
    ),
    config.past,
  );
  assert.equal(
    await page.evaluate(
      "document.querySelectorAll('[data-contribution-form] [data-repayment-form]').length",
    ),
    0,
    'same allocation interface',
  );
  await page.evaluate(
    "document.querySelector('#id_received_on').value='9999-12-31'; document.querySelector('#id_received_on').dispatchEvent(new Event('change',{bubbles:true}))",
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('#id_received_on').validity.rangeOverflow",
    ),
    true,
    'future contribution dates are blocked',
  );
  await page.evaluate(
    `document.querySelector('#id_received_on').value='${config.past}'; document.querySelector('#id_received_on').dispatchEvent(new Event('change',{bubbles:true}))`,
  );
  await page.evaluate(
    "document.querySelector('button[name=intent][value=preview]').click()",
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('[data-post-contribution]')"),
    'reviewed contribution can be saved',
  );
  assert.equal(
    await page.evaluate(
      'document.querySelectorAll(\'[data-remaining-account] option:checked[value^="loan:"]\').length',
    ),
    2,
  );
  await page.evaluate("document.querySelector('[data-post-contribution]').click()");
  try {
    await waitFor(
      () =>
        page.evaluate(
          "location.pathname.startsWith('/contributions/') && location.pathname !== '/contributions/new/' && document.body.textContent.includes('BROWSER-CONTRIBUTION-LOANS')",
        ),
      'contribution receipt posted',
    );
  } catch (error) {
    console.error(
      await page.evaluate(
        "JSON.stringify({path:location.pathname, errors:[...document.querySelectorAll('.message-error')].map(node=>node.textContent), invalid:[...document.querySelectorAll(':invalid')].map(node=>({name:node.name,message:node.validationMessage})), disabled:document.querySelector('[data-post-contribution]')?.disabled, review:document.querySelector('[data-allocation-review]')?.textContent})",
      ),
    );
    throw error;
  }
  assert.equal(
    await page.evaluate("document.body.textContent.includes('287,000.00')"),
    true,
    'saved loan breakdown',
  );
  assert.equal(
    await page.evaluate(
      'document.querySelectorAll(\'main table a[href^="/loans/"]\').length',
    ),
    2,
    'each receipt links its loan history',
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
    'mobile receipt fits viewport',
  );
  await page.call('Page.navigate', { url: `${config.base}/loans/${config.loan}/` });
  await waitFor(
    () =>
      page.evaluate("document.body.textContent.includes('BROWSER-CONTRIBUTION-LOANS')"),
    'repayment appears in loan history',
  );
  assert.equal(
    await page.evaluate(
      "[...document.querySelectorAll('a[href^=\"/contributions/\"]')].some(link=>link.textContent.includes('RC-'))",
    ),
    true,
    'loan history links original receipt',
  );
  console.log(
    'Contribution loan browser checks passed: dynamic member loans, mixed allocations, shared interest/principal preview, backdated received date, future-date rejection, linked receipt and loan history, mobile display.',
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
