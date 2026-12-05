const assert = require('node:assert/strict');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');

const config = JSON.parse(fs.readFileSync(0, 'utf8'));
const profile = fs.mkdtempSync('/tmp/edcs-salary-ui-');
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
    await waitFor(() => page.evaluate("document.readyState==='complete'"), 'page load');
  };
  await navigate('/reports/salary-deductions/new/');
  await waitFor(
    () => page.evaluate("!!document.querySelector('#salary-report-generate')"),
    'report form',
  );
  assert.equal(
    await page.evaluate("document.querySelector('[data-sidebar-group=reports]').open"),
    true,
  );
  assert.equal(
    await page.evaluate(
      "document.querySelectorAll('[data-sidebar-group=reports] li').length",
    ),
    4,
  );
  await page.evaluate(
    `(()=>{const form=document.querySelector('#salary-report-generate');form.elements.year.value='${config.today.slice(0, 4)}';form.elements.month.value='${Number(config.today.slice(5, 7))}';for(const option of form.elements.offices.options)option.selected=option.value==='${config.office}';form.elements.member.value='${config.member}';form.requestSubmit()})()`,
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('#salary-report-finalise')"),
    'verification report',
  );
  const reportPath = await page.evaluate('location.pathname');
  assert.equal(
    await page.evaluate("document.body.textContent.includes('20,666.67')"),
    true,
  );
  assert.equal(
    await page.evaluate(
      `document.body.textContent.includes('${config.loanReference}')`,
    ),
    true,
    'internal verification includes loan detail',
  );
  const internal = await page.call('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: false,
  });
  fs.writeFileSync(
    '/tmp/salary-report-verification.png',
    Buffer.from(internal.data, 'base64'),
  );
  await page.evaluate(
    "(()=>{const form=document.querySelector('#salary-report-finalise');form.elements.reviewed.checked=true;form.elements.checked_by.value='Browser Checker';form.elements.authorised_by.value='Browser Authorised Officer';form.requestSubmit()})()",
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('#salary-report-submit')"),
    'finalised sheet',
  );
  await navigate(reportPath + 'export/preview/');
  await waitFor(
    () => page.evaluate("!!document.querySelector('table.schedule')"),
    'official sheet',
  );
  const headers = await page.evaluate(
    "[...document.querySelectorAll('table.schedule thead th')].map(cell=>cell.textContent.trim())",
  );
  assert.deepEqual(headers, [
    'No.',
    'Department / School Name',
    'Computer Number',
    'Member Name',
    'Deduction Amount (Rs.)',
  ]);
  assert.equal(
    await page.evaluate(
      `document.body.textContent.includes('${config.loanReference}')`,
    ),
    false,
    'official sheet excludes loan breakdown',
  );
  assert.equal(
    await page.evaluate("document.body.textContent.includes('Welfare deduction')"),
    false,
    'official sheet excludes additional breakdown',
  );
  assert.equal(
    await page.evaluate("document.body.textContent.includes('10021')"),
    true,
    'payroll computer number',
  );
  assert.equal(
    await page.evaluate("document.body.textContent.includes('20,666.67')"),
    true,
    'official total',
  );
  const shot = await page.call('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: false,
  });
  fs.writeFileSync('/tmp/salary-report-official.png', Buffer.from(shot.data, 'base64'));
  const pdf = await page.evaluate(
    `(async()=>{const response=await fetch('${reportPath}export/pdf/');if(!response.ok)throw Error('PDF failed');const bytes=new Uint8Array(await response.arrayBuffer());return btoa(Array.from(bytes,b=>String.fromCharCode(b)).join(''))})()`,
  );
  fs.writeFileSync('/tmp/monthly-salary-deduction.pdf', Buffer.from(pdf, 'base64'));
  assert.equal(
    fs.readFileSync('/tmp/monthly-salary-deduction.pdf').subarray(0, 5).toString(),
    '%PDF-',
  );
  const exports = await page.evaluate(
    `(async()=>{const result=[];for(const kind of ['xlsx','csv']){const response=await fetch('${reportPath}export/'+kind+'/');const bytes=new Uint8Array(await response.arrayBuffer());result.push({kind,ok:response.ok,size:bytes.length,first:bytes[0]})}return result})()`,
  );
  assert.equal(
    exports.every((item) => item.ok && item.size > 100),
    true,
  );
  await navigate(reportPath);
  await waitFor(
    () => page.evaluate("!!document.querySelector('#salary-report-submit')"),
    'submission form',
  );
  await page.evaluate(
    "(()=>{const form=document.querySelector('#salary-report-submit');form.elements.method.value='email';form.elements.confirmed.checked=true;form.requestSubmit()})()",
  );
  await waitFor(
    () => page.evaluate("document.body.textContent.includes('Sent')"),
    'single-office email submission',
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
    'responsive report detail',
  );
  const mobile = await page.call('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: false,
  });
  fs.writeFileSync('/tmp/salary-report-mobile.png', Buffer.from(mobile.data, 'base64'));
  console.log(
    'Salary report browser checks passed: Reports menu, filters, verification, finalisation, official five-column sheet, PDF, Excel, CSV, email submission and mobile layout.',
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
