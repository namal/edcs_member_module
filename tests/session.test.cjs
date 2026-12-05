const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');
const source = readFileSync('static/js/session.js', 'utf8');
const key = 'edcs-session-test-scope';
const flush = () => new Promise(setImmediate);

function tab({
  storage = new Map(),
  storageBlocked = false,
  activityStatus = 204,
  status = 200,
  remaining = 900,
  scope = 'test-scope',
  postStatuses = [],
  networkError = false,
  cookie = 'csrftoken=current-token',
} = {}) {
  let now = 1000000;
  const listeners = new Map(),
    intervals = [],
    requests = [],
    redirects = [];
  const errors = new Map();
  const body = { hidden: false, prepend: (element) => errors.set(element.id, element) };
  const policy = {
    timeout: 900,
    remaining: 900,
    scope: 'test-scope',
    activityUrl: '/session/activity/',
    statusUrl: '/session/status/',
    logoutUrl: '/logout/',
    loginUrl: '/login/',
    homeUrl: '/',
    csrfCookieName: 'csrftoken',
    csrfToken: 'page-token',
  };
  const listen = (name, callback) => {
    if (!listeners.has(name)) listeners.set(name, []);
    listeners.get(name).push(callback);
  };
  runInNewContext(source, {
    document: {
      body,
      hidden: false,
      cookie,
      getElementById: (id) =>
        id === 'session-policy'
          ? { textContent: JSON.stringify(policy) }
          : errors.get(id),
      createElement: () => ({ setAttribute() {} }),
      addEventListener: listen,
    },
    window: { addEventListener: listen },
    location: {
      href: 'https://example.test/members/',
      replace: (url) => redirects.push(url),
    },
    localStorage: {
      getItem: (name) => {
        if (storageBlocked) throw Error('blocked');
        return storage.get(name) ?? null;
      },
      setItem: (name, value) => {
        if (storageBlocked) throw Error('blocked');
        storage.set(name, value);
      },
    },
    Date: { now: () => now },
    URL,
    Number,
    Promise,
    AbortController,
    setTimeout,
    clearTimeout,
    fetch: async (url, options) => {
      requests.push({ url, options });
      if (networkError) throw Error('offline');
      const code =
        options.method === 'POST'
          ? postStatuses.length
            ? postStatuses.shift()
            : activityStatus
          : status;
      return {
        status: code,
        ok: code >= 200 && code < 300,
        json: async () => ({
          authenticated: code !== 401,
          scope,
          remaining,
          csrfToken: 'fresh-server-token',
        }),
      };
    },
    setInterval: (callback) => intervals.push(callback),
  });
  return {
    body,
    storage,
    requests,
    redirects,
    errors,
    advance: (ms, tick = true) => {
      now += ms;
      if (tick) intervals.forEach((cb) => cb());
    },
    emit: (name, event = {}) => {
      for (const callback of listeners.get(name) ?? []) callback(event);
    },
    logout: () => {
      let prevented = false;
      for (const callback of listeners.get('submit') ?? [])
        callback({
          target: { action: 'https://example.test/logout/' },
          preventDefault() {
            prevented = true;
          },
        });
      return prevented;
    },
  };
}

test('unattended expiry is confirmed with the server before redirecting', async () => {
  const page = tab({ status: 401 });
  page.advance(899000);
  assert.equal(page.requests.length, 0);
  page.advance(1000);
  await flush();
  assert.equal(page.requests[0].url, '/session/status/');
  assert.equal(page.requests[0].options.method, 'GET');
  assert.equal(page.body.hidden, true);
  assert.deepEqual(page.redirects, ['/login/?expired=1']);
  assert.equal(page.storage.get(key), 'logout');
});
test('typing in a long form keeps the session alive', async () => {
  const page = tab();
  for (let minute = 0; minute < 31; minute++) {
    page.advance(30000);
    page.emit('keydown', { isTrusted: true });
    await flush();
  }
  assert.ok(page.requests.length > 0);
  assert.ok(page.requests.every((r) => r.url === '/session/activity/'));
  assert.equal(page.redirects.length, 0);
});
test('trusted input and paste/change interactions refresh activity', async () => {
  const page = tab();
  page.advance(890000, false);
  page.emit('input', { isTrusted: true });
  page.advance(30000);
  await flush();
  assert.equal(page.redirects.length, 0);
  assert.equal(page.requests[0].url, '/session/activity/');
});
test('activity in another tab prevents expiry of the shared session', () => {
  const page = tab();
  page.advance(890000, false);
  page.storage.set(key, '1890000');
  page.emit('storage', { key });
  page.advance(10000);
  assert.equal(page.body.hidden, false);
  assert.equal(page.redirects.length, 0);
});
test('a key after a real server timeout cannot revive the session', async () => {
  const page = tab({ status: 401 });
  page.advance(900000, false);
  page.emit('keydown', { isTrusted: true });
  await flush();
  assert.equal(page.requests[0].url, '/session/status/');
  assert.equal(page.requests.filter((r) => r.options.method === 'POST').length, 0);
  assert.equal(page.body.hidden, true);
});
test('stale logout marker never redirects a live authenticated session in a loop', async () => {
  const page = tab({ storage: new Map([[key, 'logout']]) });
  await flush();
  assert.equal(page.redirects.length, 0);
  assert.equal(page.body.hidden, false);
  assert.notEqual(page.storage.get(key), 'logout');
  page.advance(1000);
  assert.equal(page.redirects.length, 0);
});
test('a failed or cancelled logout marker in another tab is verified', async () => {
  const page = tab();
  page.storage.set(key, 'logout');
  page.emit('storage', { key });
  await flush();
  assert.equal(page.requests[0].url, '/session/status/');
  assert.equal(page.redirects.length, 0);
});
test('confirmed logout in another tab redirects without posting another logout', async () => {
  const page = tab({ status: 401 });
  page.storage.set(key, 'logout');
  page.emit('storage', { key });
  await flush();
  assert.equal(page.requests.length, 1);
  assert.deepEqual(page.redirects, ['/login/?expired=1']);
});
test('manual logout posts before broadcasting and redirects once', async () => {
  const page = tab();
  assert.equal(page.logout(), true);
  assert.notEqual(page.storage.get(key), 'logout');
  page.advance(30000);
  await flush();
  assert.equal(page.requests.length, 1);
  assert.equal(page.requests[0].url, '/logout/');
  assert.equal(page.requests[0].options.headers['X-CSRFToken'], 'current-token');
  assert.equal(page.requests[0].options.headers['X-Session-Scope'], 'test-scope');
  assert.equal(page.storage.get(key), 'logout');
  assert.deepEqual(page.redirects, ['/login/']);
});
test('failed logout leaves the shared session unpoisoned and allows retry', async () => {
  const page = tab({ networkError: true });
  page.logout();
  await flush();
  assert.notEqual(page.storage.get(key), 'logout');
  assert.equal(page.redirects.length, 0);
  assert.equal(page.body.hidden, false);
  assert.match(page.errors.get('session-error').textContent, /try again/);
});
test('logout refreshes a stale CSRF token rather than redirecting endlessly', async () => {
  const page = tab({ postStatuses: [403, 204], cookie: '' });
  page.logout();
  await flush();
  assert.deepEqual(
    page.requests.map((r) => r.url),
    ['/logout/', '/session/status/', '/logout/'],
  );
  assert.equal(page.requests[2].options.headers['X-CSRFToken'], 'fresh-server-token');
  assert.deepEqual(page.redirects, ['/login/']);
});
test('a heartbeat CSRF failure is retried and is never treated as expiry', async () => {
  const page = tab({ postStatuses: [403, 204] });
  page.advance(1000);
  page.emit('pointerdown', { isTrusted: true });
  page.advance(30000);
  await flush();
  assert.equal(page.requests.length, 3);
  assert.equal(page.requests[1].url, '/session/status/');
  assert.equal(page.redirects.length, 0);
  assert.notEqual(page.storage.get(key), 'logout');
});
test('a persistent 403 does not log out a confirmed live session', async () => {
  const page = tab({ activityStatus: 403 });
  page.advance(1000);
  page.emit('keydown', { isTrusted: true });
  page.advance(30000);
  await flush();
  assert.equal(page.redirects.length, 0);
  assert.notEqual(page.storage.get(key), 'logout');
});
test('synthetic activity never extends the idle deadline', async () => {
  const page = tab({ status: 401 });
  page.advance(890000);
  page.emit('pointermove', { isTrusted: false });
  page.advance(10000);
  await flush();
  assert.equal(page.requests[0].url, '/session/status/');
  assert.equal(page.redirects.length, 1);
});
test('server expiry ends the session even with recent client activity', async () => {
  const page = tab({ activityStatus: 401 });
  page.advance(1000);
  page.emit('keydown', { isTrusted: true });
  page.advance(30000);
  await flush();
  assert.deepEqual(page.redirects, ['/login/?expired=1']);
});
test('a client-clock timeout cannot sign out a session the server confirms alive', async () => {
  const page = tab({ remaining: 850 });
  page.advance(900000);
  await flush();
  assert.equal(page.body.hidden, false);
  assert.equal(page.redirects.length, 0);
});
test('an old tab cannot log out a newer login with another scope', async () => {
  const page = tab({ postStatuses: [409], scope: 'new-login-scope' });
  page.logout();
  await flush();
  assert.deepEqual(page.redirects, ['/']);
  assert.notEqual(page.storage.get('edcs-session-new-login-scope'), 'logout');
  assert.notEqual(page.storage.get(key), 'logout');
});
test('idle expiry works when browser storage is blocked', async () => {
  const page = tab({ storageBlocked: true, status: 401 });
  page.advance(900000);
  await flush();
  assert.deepEqual(page.redirects, ['/login/?expired=1']);
});
test('restored browser-history pages verify the server and hide expired content', async () => {
  const page = tab({ status: 401 });
  page.emit('pageshow', { persisted: true });
  await flush();
  assert.equal(page.body.hidden, true);
  assert.deepEqual(page.redirects, ['/login/?expired=1']);
});
test('normal navigation does not trigger logout', () => {
  const page = tab();
  page.emit('pagehide');
  page.emit('pageshow');
  assert.equal(page.requests.length, 0);
  assert.equal(page.redirects.length, 0);
});

test('server confirmation alone never creates fake activity or keepalive requests', async () => {
  const page = tab({ remaining: 1 });
  page.advance(900000);
  await flush();
  for (let i = 0; i < 5; i++) {
    page.advance(1000);
    await flush();
  }
  assert.ok(page.requests.length >= 2);
  assert.equal(
    page.requests.filter((request) => request.options.method === 'POST').length,
    0,
  );
});
