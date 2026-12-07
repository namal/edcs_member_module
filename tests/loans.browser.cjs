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
  await navigate('/loan-master/new/');
  await waitFor(
    () => page.evaluate("!!document.querySelector('#id_code')"),
    'Loan Master form',
  );
  assert.deepEqual(
    await page.evaluate(
      "Array.from(document.querySelector('#loan-form').elements).filter(el => el.name && el.type !== 'hidden').map(el => el.name)",
    ),
    ['code', 'name', 'interest_rate'],
  );
  await page.evaluate(`(() => {
    const form = document.querySelector('#loan-form');
    form.elements.code.value = 'EDU-01';
    form.elements.name.value = 'Education loan';
    form.elements.interest_rate.value = '8';
    form.requestSubmit();
  })()`);
  await waitFor(
    () =>
      page.evaluate(
        "location.pathname==='/loan-master/' && document.body.textContent.includes('EDU-01')",
      ),
    'master created with three fields',
  );
  await navigate('/loans/new/');
  await waitFor(
    () => page.evaluate("!!document.querySelector('#id_monthly_principal')"),
    'Loan Department form',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('#id_loan_name').tagName==='SELECT' && !document.querySelector('#id_interest_rate')",
    ),
    true,
    'loan selector and no interest-rate input',
  );
  await page.evaluate(`(() => {
    const form=document.querySelector('#loan-form');
    form.elements.member.value='${config.member}';
    form.elements.loan_name.value=Array.from(form.elements.loan_name.options).find(option=>option.text==='Education loan').value;
    form.elements.account_number.value='ED-BROWSER-001';
    form.elements.rate_frequency.value='annual';
    form.elements.monthly_principal.value='8,333.33';
    form.elements.monthly_interest.value='1,333.33';
    form.elements.amount.value='200,000.00';form.elements.period_months.value='24';
    form.elements.first_repayment_date.value='${config.today}';
    form.elements.amount.dispatchEvent(new Event('input',{bubbles:true}));
  })()`);
  await waitFor(
    () =>
      page.evaluate("document.querySelector('#id_monthly_payment').value==='9,666.66'"),
    'rounded component preview',
  );
  await page.evaluate("document.querySelector('#loan-form').requestSubmit()");
  await waitFor(
    () =>
      page.evaluate(
        "/\\/loans\\/\\d+\\/$/.test(location.pathname) && !!document.querySelector('input[value=repay]')",
      ),
    'department loan recorded',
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
  await navigate('/loans/finance/');
  await waitFor(
    () => page.evaluate("!!document.querySelector('#id_month')"),
    'Finance month filter',
  );
  await page.evaluate(
    `(() => {const form=document.querySelector('#id_month').form;form.elements.month.value='${config.today.slice(0, 7)}';form.elements.zonal_office.value='${config.office}';form.requestSubmit()})()`,
  );
  await waitFor(
    () =>
      page.evaluate(
        "document.body.textContent.includes('11,166.66') && document.body.textContent.includes('ED-BROWSER-001')",
      ),
    'member-specific salary deduction and shared loan details',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('main').textContent.includes('8,333.33')",
    ),
    true,
  );
  await navigate(loanPath);
  await waitFor(
    () => page.evaluate("!!document.querySelector('input[value=repay]')"),
    'repayment form',
  );
  await page.evaluate(
    `(() => {const form=document.querySelector('input[value=repay]').form;form.elements.amount.value='1000';form.elements.day.value='${config.today}';form.elements.reference.value='BROWSER-LOAN-RECEIPT';form.elements.confirmed.checked=true;form.requestSubmit()})()`,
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
  await navigate(config.adminLoanUrl.replace('/0/', `/${loanPath.split('/')[2]}/`));
  await waitFor(
    () =>
      page.evaluate(
        "document.querySelector('.field-amount .readonly')?.textContent.trim()==='200,000.00'",
      ),
    'admin read-only currency formatting',
  );
  console.log(
    'Loan browser checks passed: Loan Department entry, live repayment total, Finance loan retrieval, dynamic salary deduction calculation, actual receipt, partial-payment status, desktop/mobile navigation and keyboard controls.',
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
