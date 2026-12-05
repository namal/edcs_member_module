const assert = require('node:assert/strict');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');

const config = JSON.parse(fs.readFileSync(0, 'utf8'));
const profile = fs.mkdtempSync('/tmp/edcs-session-ui-');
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
  for (let i = 0; i < 300; i++) {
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
  const targets = async () =>
    (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const page = await connect((await targets()).find((t) => t.type === 'page'));
  await page.call('Network.setCookie', { ...config.cookie, url: config.base });
  await page.call('Page.navigate', { url: config.base + '/' });
  await waitFor(
    () => page.evaluate("!!document.querySelector('#session-policy')"),
    'authenticated page',
  );
  const first = await page.evaluate(
    "JSON.parse(document.querySelector('#session-policy').textContent).scope",
  );
  await page.evaluate(`localStorage.setItem('edcs-session-${first}','logout')`);
  await page.call('Page.navigate', { url: config.base + '/' });
  await waitFor(
    () =>
      page.evaluate(
        `!!document.querySelector('#session-policy') && localStorage.getItem('edcs-session-${first}')!=='logout'`,
      ),
    'stale marker recovery',
  );
  await delay(1000);
  assert.equal(
    await page.evaluate('location.pathname'),
    '/',
    'stale marker must not flicker between login and home',
  );
  assert.equal(await page.evaluate('document.body.hidden'), false);
  await page.evaluate(
    'document.querySelector(\'#sidebar form[action$="/logout/"] button\').click()',
  );
  await waitFor(
    () =>
      page.evaluate(
        "location.pathname==='/login/' && !!document.querySelector('#id_username')",
      ),
    'manual sign out',
  );
  assert.equal(
    await page.evaluate('location.search'),
    '',
    'manual logout is not an expiry notice',
  );
  await page.evaluate(
    `(()=>{document.querySelector('#id_username').value=${JSON.stringify(config.username)};document.querySelector('#id_password').value=${JSON.stringify(config.password)};document.querySelector('#id_username').form.requestSubmit()})()`,
  );
  await waitFor(
    () => page.evaluate("!!document.querySelector('#session-policy')"),
    'login again',
  );
  const second = await page.evaluate(
    "JSON.parse(document.querySelector('#session-policy').textContent).scope",
  );
  assert.notEqual(second, first, 'new login has a fresh coordination scope');
  const target = await page.call('Target.createTarget', { url: config.base + '/' });
  let otherTarget;
  await waitFor(async () => {
    otherTarget = (await targets()).find((t) => t.id === target.targetId);
    return !!otherTarget;
  }, 'second tab');
  const other = await connect(otherTarget);
  await waitFor(
    () => other.evaluate("!!document.querySelector('#session-policy')"),
    'shared session in second tab',
  );
  await page.call('Page.bringToFront');
  await page.evaluate(
    "(()=>{const input=document.createElement('textarea');input.id='session-work';document.querySelector('#main-content').prepend(input);input.focus()})()",
  );
  for (let i = 0; i < 12; i++) {
    await page.call('Input.insertText', { text: 'working ' });
    await delay(1000);
    assert.equal(
      await page.evaluate('location.pathname'),
      '/',
      'typing must keep the session alive',
    );
    assert.equal(
      await other.evaluate('location.pathname'),
      '/',
      'activity must protect the other tab',
    );
  }
  assert.equal(await page.evaluate('document.body.hidden'), false);
  await waitFor(
    async () =>
      (await page.evaluate("location.pathname==='/login/'")) &&
      (await other.evaluate("location.pathname==='/login/'")),
    'both unattended tabs expire',
  );
  await delay(1500);
  assert.equal(await page.evaluate('location.pathname'), '/login/');
  assert.equal(await other.evaluate('location.pathname'), '/login/');
  assert.equal(
    await page.evaluate("!!document.querySelector('#session-policy')"),
    false,
  );
  assert.equal(
    await page.evaluate(
      "document.body.textContent.includes('Your session has expired')",
    ),
    true,
  );
  console.log(
    'Session browser checks passed: stale logout marker recovery, manual logout, fresh login, active typing beyond timeout, shared-tab activity and clean idle expiry without redirect loops.',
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
