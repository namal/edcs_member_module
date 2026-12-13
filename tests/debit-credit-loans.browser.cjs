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
    url: `${config.base}/debit-credit/new/?member=${config.member}`,
  });
  await waitFor(
    () =>
      page.evaluate(
        "document.querySelector('[data-debit-credit-loans]')?.dataset.loanEntryReady === 'true'",
      ),
    'loan entry initialized',
  );
  const count = () =>
    page.evaluate(
      "document.querySelector('#id_payment_type').querySelectorAll('option[value^=\"loan:\"]').length",
    );
  assert.equal(await count(), 2, 'each active loan is selectable');
  await page.evaluate(
    "document.querySelector('#id_member').value=''; document.querySelector('#id_member').dispatchEvent(new Event('change',{bubbles:true}))",
  );
  await waitFor(async () => (await count()) === 0, 'old member loans removed');
  await page.evaluate(
    `document.querySelector('#id_member').value='${config.member}'; document.querySelector('#id_member').dispatchEvent(new Event('change',{bubbles:true}))`,
  );
  await waitFor(
    async () => (await count()) === 2,
    'selected member loans loaded dynamically',
  );
  await page.evaluate(`(() => {
    const form=document.querySelector('[data-debit-credit-loans]');
    form.elements.payment_type.value='loan:${config.loan}';
    form.elements.payment_type.dispatchEvent(new Event('change',{bubbles:true}));
    form.elements.transaction_date.value='${config.past}';
    form.elements.credit.value='15000';
    form.elements.reference.value='BROWSER-DEBIT-LOAN';
    form.elements.description.value='Received via Debit/Credit';
    form.elements.credit.dispatchEvent(new Event('input',{bubbles:true}));
  })()`);
  await waitFor(
    () =>
      page.evaluate(
        "!document.querySelector('[data-contribution-loan-details]').hidden && !document.querySelector('[name=loan_confirmed]').disabled",
      ),
    'server allocation before confirmation',
  );
  const money = (key) =>
    page.evaluate(
      `document.querySelector('[data-loan-money=${key}]').textContent.trim()`,
    );
  assert.equal(await money('interest_paid'), 'LKR 2,000.00');
  assert.equal(await money('principal_paid'), 'LKR 13,000.00');
  assert.equal(await money('closing_principal'), 'LKR 287,000.00');
  assert.equal(await money('outstanding_principal_instalment'), 'LKR 3,666.67');
  assert.equal(
    await page.evaluate("document.querySelector('[name=debit]').readOnly"),
    true,
    'ordinary loan debits blocked',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-loan-text=received_on]').textContent.trim()",
    ),
    config.past,
  );
  await page.call('Input.dispatchKeyEvent', {
    type: 'keyDown',
    key: 'F4',
    code: 'F4',
    windowsVirtualKeyCode: 115,
  });
  await page.call('Input.dispatchKeyEvent', {
    type: 'keyUp',
    key: 'F4',
    code: 'F4',
    windowsVirtualKeyCode: 115,
  });
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-entry-tab=entry-panel-details]').getAttribute('aria-selected')",
    ),
    'true',
    'F4 details shortcut preserved',
  );
  await page.evaluate(
    "document.querySelector('[name=loan_confirmed]').checked=true; document.querySelector('#id_transaction_date').value='9999-12-31'; document.querySelector('#id_transaction_date').dispatchEvent(new Event('change',{bubbles:true}))",
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('#id_transaction_date').validity.rangeOverflow",
    ),
    true,
    'future dates blocked',
  );
  assert.equal(
    await page.evaluate("document.querySelector('[name=loan_confirmed]').checked"),
    false,
    'changed date needs fresh confirmation',
  );
  await page.evaluate(
    `document.querySelector('#id_transaction_date').value='${config.past}'; document.querySelector('#id_transaction_date').dispatchEvent(new Event('change',{bubbles:true}))`,
  );
  await waitFor(
    () => page.evaluate("!document.querySelector('[name=loan_confirmed]').disabled"),
    'corrected date reviewed',
  );
  await page.evaluate(
    `document.querySelector('#id_payment_type').value='${config.deposit}'; document.querySelector('#id_payment_type').dispatchEvent(new Event('change',{bubbles:true}))`,
  );
  assert.equal(
    await page.evaluate("document.querySelector('[name=debit]').readOnly"),
    false,
    'deposit debits remain enabled',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('#id_transaction_date').getAttribute('max')",
    ),
    null,
    'existing deposit date behavior preserved',
  );
  await page.evaluate(
    `document.querySelector('#id_payment_type').value='loan:${config.loan}'; document.querySelector('#id_payment_type').dispatchEvent(new Event('change',{bubbles:true}))`,
  );
  await waitFor(
    () => page.evaluate("!document.querySelector('[name=loan_confirmed]').disabled"),
    'loan preview restored after deposit selection',
  );
  await page.evaluate(
    "document.querySelector('#id_credit').value='15,000.00'; document.querySelector('#id_credit').dispatchEvent(new Event('blur')); document.querySelector('[name=loan_confirmed]').checked=true",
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
    'mobile entry fits viewport',
  );
  await page.evaluate("document.querySelector('button[data-submit-label]').click()");
  try {
    await waitFor(
      () =>
        page.evaluate(
          `location.pathname==='/loans/${config.loan}/' && document.body.textContent.includes('BROWSER-DEBIT-LOAN')`,
        ),
      'credit saved to shared loan history',
    );
  } catch (error) {
    console.error(
      await page.evaluate(
        "JSON.stringify({path:location.pathname,errors:[...document.querySelectorAll('.message-error')].map(node=>node.textContent),invalid:[...document.querySelectorAll(':invalid')].map(node=>({name:node.name,message:node.validationMessage})),status:document.querySelector('[data-entry-loan-status]')?.textContent})",
      ),
    );
    throw error;
  }
  assert.equal(
    await page.evaluate("document.body.textContent.includes('287,000.00')"),
    true,
    'actual balance',
  );
  assert.equal(
    await page.evaluate("document.body.textContent.includes('Debit / Credit')"),
    true,
    'source visible in loan history',
  );
  console.log(
    'Debit/Credit loan browser checks passed: member-scoped loan selection, shared allocation preview, current/past date validation, loan debit prevention, confirmation, currency formatting, keyboard tabs, mobile layout and shared loan history.',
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
