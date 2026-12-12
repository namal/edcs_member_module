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
  const input = async (name, value) =>
    page.evaluate(`(() => {
    const field = document.querySelector('#loan-form').elements.namedItem(${JSON.stringify(name)});
    field.value = ${JSON.stringify(value)};
    field.dispatchEvent(new Event('input', {bubbles:true}));
  })()`);
  const frequency = async (value) =>
    page.evaluate(`(() => {
    const field = document.querySelector('#id_rate_frequency');
    field.value = ${JSON.stringify(value)};
    field.dispatchEvent(new Event('change', {bubbles:true}));
  })()`);
  const value = (name) =>
    page.evaluate(
      `document.querySelector('#loan-form').elements.namedItem(${JSON.stringify(name)}).value`,
    );
  await page.evaluate(`(() => {
    const form=document.querySelector('#loan-form');
    form.elements.loan_name.value=Array.from(form.elements.loan_name.options).find(option=>option.text==='Education loan').value;
    form.elements.loan_name.dispatchEvent(new Event('change',{bubbles:true}));
  })()`);
  await input('amount', '100,000.00');
  await input('period_months', '10');
  assert.equal(
    await value('monthly_principal'),
    '10,000.00',
    'principal equals amount divided by months',
  );
  await input('period_months', '20');
  assert.equal(
    await value('monthly_principal'),
    '5,000.00',
    'automatic principal follows period changes',
  );
  await input('monthly_principal', '4,000.00');
  await input('amount', '120,000.00');
  assert.equal(
    await value('monthly_principal'),
    '4,000.00',
    'manual principal survives amount changes',
  );
  await input('period_months', '24');
  assert.equal(
    await value('monthly_principal'),
    '4,000.00',
    'manual principal survives period changes',
  );
  await page.evaluate("document.querySelector('#use-calculated-principal').click()");
  assert.equal(
    await value('monthly_principal'),
    '5,000.00',
    'principal can return to automatic calculation',
  );
  await input('period_months', '84');
  await input('amount', '1,000,000.00');
  assert.equal(
    await value('monthly_principal'),
    '11,904.76',
    'automatic principal rounds to cents',
  );
  await input('monthly_principal', '11,900.00');
  assert.equal(await value('monthly_interest'), '80,000.00');
  assert.equal(await value('monthly_payment'), '18,566.67');
  assert.equal(
    await page.evaluate(
      "document.querySelector('label[for=id_monthly_interest]').textContent.includes('Yearly interest')",
    ),
    true,
  );
  await frequency('monthly');
  assert.equal(await value('monthly_interest'), '6,666.67');
  assert.equal(await value('monthly_payment'), '18,566.67');
  assert.equal(
    await page.evaluate(
      "document.querySelector('label[for=id_monthly_interest]').textContent.includes('Monthly interest')",
    ),
    true,
  );
  await input('monthly_interest', '2,500.00');
  await input('amount', '900,000.00');
  assert.equal(
    await value('monthly_interest'),
    '2,500.00',
    'manual interest survives amount changes',
  );
  await page.evaluate("document.querySelector('#loan-form').submit()");
  await waitFor(
    () => page.evaluate("!!document.querySelector('#loan-form .field-error')"),
    'validation errors displayed',
  );
  assert.equal(
    await value('monthly_principal'),
    '11,900.00',
    'manual principal survives failed submission',
  );
  assert.equal(
    await value('monthly_interest'),
    '2,500.00',
    'manual interest survives failed submission',
  );
  await input('amount', '1,000,000.00');
  assert.equal(
    await value('monthly_principal'),
    '11,900.00',
    'restored principal remains manual',
  );
  assert.equal(
    await value('monthly_interest'),
    '2,500.00',
    'restored interest remains manual',
  );
  await input('amount', '900,000.00');
  await frequency('annual');
  assert.equal(
    await value('monthly_interest'),
    '30,000.00',
    'manual monthly amount converts to yearly',
  );
  assert.equal(await value('monthly_payment'), '14,400.00');
  await page.evaluate("document.querySelector('#use-calculated-interest').click()");
  assert.equal(await value('monthly_interest'), '72,000.00');
  await input('amount', '1,000,000.00');
  await input('first_installment', '10,000.00');
  await input('first_interest', '1,500.00');
  assert.equal(
    await page.evaluate(
      "document.querySelector('#department-interest-preview').textContent.includes('11,500.00') && document.querySelector('#department-interest-preview').textContent.includes('14,200.00')",
    ),
    true,
    'first payment and final principal previews',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('label[for=id_first_installment]').textContent.includes('First installment') && document.querySelector('label[for=id_first_interest]').textContent.includes('First interest')",
    ),
    true,
    'two first-month amount fields',
  );
  await frequency('monthly');
  assert.equal(await value('first_installment'), '10,000.00');
  assert.equal(
    await value('first_interest'),
    '1,500.00',
    'first interest is a monthly amount regardless of frequency',
  );
  await frequency('annual');
  await input('period_months', '1');
  assert.equal(
    await page.evaluate(
      "document.querySelector('#department-interest-preview').textContent.includes('First installment must equal the approved amount')",
    ),
    true,
  );
  await input('first_installment', '');
  assert.equal(
    await page.evaluate(
      "document.querySelector('#department-interest-preview').textContent.includes('1,001,500.00')",
    ),
    true,
    'single instalment includes all principal and its specified first interest',
  );
  await input('period_months', '84');
  await page.evaluate(`(() => {
    const form=document.querySelector('#loan-form');
    form.elements.member.value='${config.member}';
    form.elements.loan_name.value=Array.from(form.elements.loan_name.options).find(option=>option.text==='Education loan').value;
    form.elements.account_number.value='ED-BROWSER-001';
    form.elements.rate_frequency.value='annual';
    form.elements.monthly_principal.value='8,333.33';
    form.elements.first_installment.value='8,000.00';
    form.elements.first_interest.value='50.00';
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
        "document.body.textContent.includes('9,550.00') && document.body.textContent.includes('ED-BROWSER-001')",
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
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-repayment-form]').elements.day.value",
    ),
    config.today,
    'received date defaults to today',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-repayment-form]').elements.day.max",
    ),
    config.today,
    'received date cannot exceed today',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-repayment-form]').elements.day.min",
    ),
    '',
    'received date has no earliest-date restriction',
  );
  await page.evaluate(`(() => {
    const form = document.querySelector('[data-repayment-form]');
    const yesterday = new Date('${config.today}T12:00:00Z');
    yesterday.setUTCDate(yesterday.getUTCDate() - 1);
    form.elements.day.value = yesterday.toISOString().slice(0, 10);
    form.elements.amount.value = '25';
    form.elements.day.dispatchEvent(new Event('change', {bubbles: true}));
  })()`);
  await waitFor(
    () => page.evaluate("!document.querySelector('[data-preview-breakdown]').hidden"),
    'a past date before the loan entry date can be previewed',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-repayment-form]').elements.day.checkValidity()",
    ),
    true,
    'browser accepts a past date before the loan entry date',
  );
  await page.evaluate(`(() => {
    const form = document.querySelector('[data-repayment-form]');
    form.elements.day.value = '${config.today}';
    form.elements.amount.value = '25';
    form.elements.amount.dispatchEvent(new Event('input', {bubbles: true}));
    form.elements.reference.value = 'BROWSER-LOAN-RECEIPT';
  })()`);
  await waitFor(
    () =>
      page.evaluate(
        "!document.querySelector('[data-preview-breakdown]').hidden && !document.querySelector('[data-repayment-form] button').disabled",
      ),
    'server-calculated repayment breakdown',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-preview-value=interest_paid]').textContent",
    ),
    'LKR 25.00',
    'interest is paid first',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-preview-value=principal_paid]').textContent",
    ),
    'LKR 0.00',
    'insufficient interest payment leaves principal unchanged',
  );
  await page.evaluate(`(() => {
    const form = document.querySelector('[data-repayment-form]');
    form.elements.confirmed.checked = true;
    form.elements.day.value = '9999-12-31';
    form.elements.day.dispatchEvent(new Event('change', {bubbles: true}));
  })()`);
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-repayment-form]').elements.day.validity.rangeOverflow",
    ),
    true,
    'browser rejects future received dates',
  );
  assert.equal(
    await page.evaluate(
      "document.querySelector('[data-repayment-form]').elements.confirmed.checked",
    ),
    false,
    'changing receipt details clears the previous confirmation',
  );
  await page.evaluate(`(() => {
    const form = document.querySelector('[data-repayment-form]');
    form.elements.day.value = '${config.today}';
    form.elements.amount.value = '1000';
    form.elements.day.dispatchEvent(new Event('change', {bubbles: true}));
  })()`);
  await waitFor(
    () =>
      page.evaluate(
        "!document.querySelector('[data-preview-breakdown]').hidden && !document.querySelector('[data-repayment-form] button').disabled",
      ),
    'preview refreshes after correcting the date',
  );
  await page.evaluate(`(() => {
    const form = document.querySelector('[data-repayment-form]');
    form.elements.confirmed.checked = true;
    form.requestSubmit();
  })()`);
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
