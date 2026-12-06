const assert = require('node:assert/strict');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');
const config = JSON.parse(fs.readFileSync(0, 'utf8'));
const profile = fs.mkdtempSync('/tmp/edcs-loan-guide-');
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
  for (let i = 0; !fs.existsSync(portFile) && i < 120; i++) await delay(75);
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
    const result = JSON.parse(event.data),
      item = pending.get(result.id);
    if (!item) return;
    clearTimeout(item.timer);
    pending.delete(result.id);
    if (result.error) item.reject(new Error(JSON.stringify(result.error)));
    else item.resolve(result.result);
  });
  const call = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++next,
        timer = setTimeout(() => reject(new Error(method)), 15000);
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
  const waitFor = async (expression, label) => {
    for (let i = 0; i < 160; i++) {
      if (await evaluate(expression)) return;
      await delay(75);
    }
    throw new Error(`Timed out: ${label}`);
  };
  const navigate = async (path, ready) => {
    await call('Page.navigate', { url: config.base + path });
    await waitFor(
      `document.readyState==='complete' && location.pathname===${JSON.stringify(path.split('?')[0])}`,
      path,
    );
    if (ready) await waitFor(ready, ready);
  };
  const evidence = {
    capturedOn: config.today,
    trainingRecords: true,
    screenshots: [],
    checks: [],
  };
  const capture = async (
    name,
    selector = '#main-content',
    maxHeight = 650,
    offset = 0,
  ) => {
    await evaluate('window.scrollTo(0,0)');
    await delay(120);
    const rect = await evaluate(
      `(() => {const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return {x:r.x,y:r.y+scrollY,width:r.width,height:r.height}})()`,
    );
    const clip = {
      x: Math.max(0, rect.x),
      y: Math.max(0, rect.y + offset),
      width: rect.width,
      height: Math.min(maxHeight, rect.height - offset),
      scale: 1,
    };
    const shot = await call('Page.captureScreenshot', {
      format: 'png',
      captureBeyondViewport: true,
      clip,
    });
    fs.writeFileSync(`${config.assets}/${name}.png`, Buffer.from(shot.data, 'base64'));
    evidence.screenshots.push({
      file: name + '.png',
      path: await evaluate('location.pathname'),
      width: clip.width,
      height: clip.height,
    });
    process.stdout.write(`Captured ${name}\n`);
  };
  await call('Page.enable');
  await call('Emulation.setDeviceMetricsOverride', {
    width: 1280,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await call('Emulation.setEmulatedMedia', {
    features: [{ name: 'prefers-reduced-motion', value: 'reduce' }],
  });
  await call('Network.setCookie', { ...config.cookie, url: config.base });

  await navigate('/loan-master/new/', "!!document.querySelector('#id_code')");
  await evaluate(
    `(() => {const f=document.querySelector('#loan-form');const values={code:'TRAIN-WELFARE',name:'Staff welfare loan',amount:'200000',period_months:'24',interest_rate:'8',rate_frequency:'annual',calculation_method:'flat',repayment_structure:'equal_principal',description:'Training example for the loan workflow guide'};for(const [key,value] of Object.entries(values))f.elements[key].value=value;for(const key of ['allow_multiple','allow_additional_payments','allow_early_settlement','is_active'])f.elements[key].checked=true;f.elements.waive_future_interest_on_settlement.checked=false;f.elements.amount.dispatchEvent(new Event('input',{bubbles:true}));})()`,
  );
  await waitFor(
    "document.querySelector('#loan-preview').textContent.includes('9666.66')",
    'master calculation',
  );
  await capture('01-loan-master-form', '#main-content', 680);
  await evaluate("document.querySelector('#loan-form').requestSubmit()");
  await waitFor(
    "location.pathname==='/loan-master/' && document.body.textContent.includes('TRAIN-WELFARE')",
    'saved master',
  );
  await capture('02-loan-master-list', '#main-content', 520);
  const product = await evaluate(
    "[...document.querySelectorAll('a')].find(a=>a.textContent.trim()==='Edit' && a.closest('tr')?.textContent.includes('TRAIN-WELFARE')).getAttribute('href').match(/\\d+/)[0]",
  );

  await navigate(
    `/loans/new/?product=${product}&member=${config.member}`,
    "!!document.querySelector('#loan-preview')",
  );
  await evaluate(
    `document.querySelector('#id_first_repayment_date').value=${JSON.stringify(config.today)}`,
  );
  await waitFor(
    "document.querySelector('#loan-preview').textContent.includes('9666.66')",
    'assignment preview',
  );
  await capture('03-assign-member-loan', '#main-content', 650);
  await capture('04-repayment-preview', '#loan-preview', 300);
  await evaluate("document.querySelector('#loan-form').requestSubmit()");
  await waitFor(
    "/\\/loans\\/\\d+\\/$/.test(location.pathname) && !!document.querySelector('input[value=submit]')",
    'draft',
  );
  const loanPath = await evaluate('location.pathname');
  await capture('05-draft-loan', '#main-content', 650);
  await evaluate("document.querySelector('input[value=submit]').form.requestSubmit()");
  await waitFor("!!document.querySelector('button[value=approve]')", 'approval');
  await evaluate(
    `document.querySelector('button[value=approve]').form.elements.day.value=${JSON.stringify(config.today)}`,
  );
  await evaluate(
    "document.querySelector('button[value=approve]').form.id='guide-approval'",
  );
  await capture('06-loan-approval', '#guide-approval', 650);
  await evaluate("document.querySelector('button[value=approve]').click()");
  await waitFor("!!document.querySelector('input[value=disburse]')", 'disbursement');
  await evaluate(
    `(() => {const f=document.querySelector('input[value=disburse]').form;f.id='guide-disbursement';f.elements.day.value=${JSON.stringify(config.today)};f.elements.reference.value='TRAIN-DISBURSE-001';})()`,
  );
  await capture('07-approved-disbursement', '#guide-disbursement', 600);
  await evaluate("document.querySelector('#guide-disbursement').requestSubmit()");
  await waitFor("!!document.querySelector('button[value=repay]')", 'active loan');
  await capture('08-active-loan', '#main-content', 650);

  // Demonstrate that the combined salary report works before any loan-only sheet.
  await navigate(
    '/reports/salary-deductions/new/',
    "!!document.querySelector('#salary-report-generate')",
  );
  await evaluate(
    `(() => {const f=document.querySelector('#salary-report-generate');f.elements.year.value='${config.today.slice(0, 4)}';f.elements.month.value='${Number(config.today.slice(5, 7))}';f.elements.member.value='${config.member}';for(const o of f.elements.offices.options)o.selected=o.value==='${config.office}';})()`,
  );
  await capture('09-combined-salary-report-form', '#main-content', 650);
  await evaluate("document.querySelector('#salary-report-generate').requestSubmit()");
  await waitFor(
    "/salary-deductions\\/\\d+\\/$/.test(location.pathname) && document.body.textContent.includes('9666.66')",
    'combined salary preview',
  );
  await call('Emulation.setDeviceMetricsOverride', {
    width: 1600,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await evaluate(
    "[...document.querySelectorAll('h2')].find(h=>h.textContent.includes('Internal deduction breakdown')).closest('section').id='guide-salary-breakdown'",
  );
  await capture('10-combined-salary-preview', '#guide-salary-breakdown', 600);
  await call('Emulation.setDeviceMetricsOverride', {
    width: 1280,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  evidence.checks.push(
    'Combined salary report generated directly from active loan instalments before generating a loan-only sheet.',
  );

  await navigate('/loan-deductions/new/', "!!document.querySelector('#id_month')");
  await evaluate(
    `(() => {const f=document.querySelector('#loan-form');f.elements.month.value='${config.today.slice(0, 7)}';f.elements.zonal_office.value='${config.office}';})()`,
  );
  await capture('11-monthly-deductions-form', '#main-content', 550);
  await evaluate("document.querySelector('#loan-form').requestSubmit()");
  await waitFor(
    "/loan-deductions\\/\\d+\\/$/.test(location.pathname) && document.body.textContent.includes('9666.66')",
    'loan deduction sheet',
  );
  await capture('12-loan-deduction-sheet', '#main-content', 520);
  await navigate(loanPath, "!!document.querySelector('button[value=repay]')");
  assert.equal(await evaluate("document.body.textContent.includes('232000')"), true);
  evidence.checks.push(
    'Generating the loan-only sheet left the total owed at LKR 232000.00.',
  );
  await evaluate(
    `(() => {const f=document.querySelector('button[value=repay]').form;f.id='guide-repayment';f.elements.amount.value='9666.66';f.elements.day.value=${JSON.stringify(config.today)};f.elements.reference.value='TRAIN-RECEIPT-001';f.elements.confirmed.checked=true;})()`,
  );
  await capture('13-actual-repayment', '#guide-repayment', 720);
  await evaluate("document.querySelector('button[value=repay]').click()");
  await waitFor(
    "document.body.textContent.includes('TRAIN-RECEIPT-001')",
    'receipt saved',
  );
  await evaluate(
    "[...document.querySelectorAll('h2')].find(h=>h.textContent.includes('Current repayment schedule')).closest('section').id='guide-schedule'",
  );
  await evaluate(
    "(() => {const table=document.querySelector('#guide-schedule .overflow-x-auto');table.scrollLeft=table.scrollWidth-table.clientWidth;})()",
  );
  await capture('14-paid-instalment', '#guide-schedule', 510);
  await navigate(
    '/loan-receipts/',
    "document.body.textContent.includes('TRAIN-RECEIPT-001')",
  );
  await call('Emulation.setDeviceMetricsOverride', {
    width: 1600,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await capture('15-loan-financial-postings', '#main-content', 600);
  fs.writeFileSync(
    `${config.assets}/capture-evidence.json`,
    JSON.stringify(evidence, null, 2) + '\n',
  );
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
