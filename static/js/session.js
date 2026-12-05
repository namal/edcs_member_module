(() => {
  const element = document.getElementById('session-policy');
  if (!element) return;
  const policy = JSON.parse(element.textContent);
  const timeout = policy.timeout * 1000;
  const key = `edcs-session-${policy.scope}`;
  const heartbeatInterval = Math.min(30000, timeout / 3);
  let lastActivity =
    Date.now() - Math.max(0, timeout - (policy.remaining ?? policy.timeout) * 1000);
  let idleDeadline = lastActivity + timeout;
  let lastSentActivity = lastActivity;
  let lastSent = Date.now();
  let lastWritten = 0;
  let ending = false;
  let signingOut = false;
  let heartbeatPending = false;
  let verification;

  const read = () => {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  };
  const write = (value) => {
    try {
      localStorage.setItem(key, String(value));
    } catch {
      /* This tab still enforces expiry. */
    }
  };
  const redirect = (expired) =>
    location.replace(`${policy.loginUrl}${expired ? '?expired=1' : ''}`);
  const ended = (expired) => {
    if (ending) return;
    ending = true;
    document.body.hidden = true;
    // Broadcast only after the server has confirmed logout or expiry.
    write('logout');
    redirect(expired);
  };
  const currentToken = () => {
    const prefix = `${policy.csrfCookieName || 'csrftoken'}=`;
    const cookie = (document.cookie || '')
      .split(';')
      .map((value) => value.trim())
      .find((value) => value.startsWith(prefix));
    return cookie ? decodeURIComponent(cookie.slice(prefix.length)) : policy.csrfToken;
  };
  const request = async (url, method = 'GET') => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      return await fetch(url, {
        method,
        credentials: 'same-origin',
        headers: {
          Accept: 'application/json',
          ...(method === 'POST'
            ? { 'X-CSRFToken': currentToken(), 'X-Session-Scope': policy.scope }
            : {}),
        },
        cache: 'no-store',
        signal: controller.signal,
        ...(method === 'POST' ? { keepalive: true } : {}),
      });
    } finally {
      clearTimeout(timer);
    }
  };
  const applyState = (state) => {
    if (state.scope !== policy.scope) {
      // An older tab must never sign out a newer login, possibly for another user.
      ending = true;
      document.body.hidden = true;
      location.replace(policy.homeUrl);
      return false;
    }
    policy.csrfToken = state.csrfToken;
    idleDeadline = Math.max(
      lastActivity + timeout,
      Date.now() + state.remaining * 1000,
    );
    if (read() === 'logout') write(lastActivity);
    return true;
  };
  const verify = () => {
    if (ending) return Promise.resolve(false);
    if (verification) return verification;
    verification = request(policy.statusUrl)
      .then(async (response) => {
        if (response.status === 401) {
          ended(true);
          return false;
        }
        if (!response.ok) throw new Error('Session check unavailable');
        return applyState(await response.json());
      })
      .finally(() => {
        verification = undefined;
      });
    return verification;
  };
  const post = async (url) => {
    let response = await request(url, 'POST');
    if (response.status === 403 && (await verify())) {
      // Login/password changes in another tab may rotate the CSRF cookie.
      response = await request(url, 'POST');
    }
    if (response.status === 409) applyState(await response.json());
    return response;
  };
  const check = () => {
    if (ending || signingOut) return false;
    const shared = read();
    const stamp = Number(shared);
    if (Number.isFinite(stamp) && stamp <= Date.now()) {
      lastActivity = Math.max(lastActivity, stamp);
      idleDeadline = Math.max(idleDeadline, lastActivity + timeout);
    }
    if (shared === 'logout' || Date.now() >= idleDeadline) {
      verify().catch(() => {
        // Offline idle pages stop showing private content; no stale logout marker.
        if (Date.now() >= idleDeadline && !ending) {
          ending = true;
          document.body.hidden = true;
          redirect(true);
        }
      });
      return false;
    }
    return true;
  };
  const markActivity = () => {
    lastActivity = Date.now();
    idleDeadline = lastActivity + timeout;
    if (lastActivity - lastWritten >= 1000) {
      write(lastActivity);
      lastWritten = lastActivity;
    }
  };
  const activity = (event) => {
    if (!event.isTrusted || ending || signingOut) return;
    if (check()) markActivity();
    else
      verification
        ?.then((live) => {
          if (live && !ending) markActivity();
        })
        .catch(() => {});
  };

  // A persistent marker from a failed/cancelled logout is not proof of expiry.
  if (read() !== 'logout') write(lastActivity);
  check();
  for (const event of [
    'pointerdown',
    'pointermove',
    'keydown',
    'input',
    'change',
    'touchstart',
    'scroll',
    'wheel',
  ]) {
    document.addEventListener(event, activity, { passive: true, capture: true });
  }
  window.addEventListener('storage', (event) => {
    if (event.key === key) check();
  });
  window.addEventListener('pageshow', (event) => {
    if (!event.persisted) {
      check();
      return;
    }
    ending = false;
    document.body.hidden = true;
    verify()
      .then((live) => {
        if (live && !ending) document.body.hidden = false;
      })
      .catch(() => {
        ending = true;
        redirect(true);
      });
  });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !ending)
      verify().catch(() => {
        check();
      });
  });
  document.addEventListener('submit', (event) => {
    if (event.target.action !== new URL(policy.logoutUrl, location.href).href) return;
    event.preventDefault();
    if (ending || signingOut) return;
    // Stop heartbeats while the logout request is in flight.
    signingOut = true;
    post(policy.logoutUrl)
      .then((response) => {
        if (ending) return;
        if (response.ok || response.status === 401) {
          signingOut = false;
          ended(false);
          return;
        }
        if (response.status === 409) return;
        throw new Error('Logout was not accepted');
      })
      .catch(() => {
        if (ending) return;
        signingOut = false;
        document.body.hidden = false;
        let error = document.getElementById('session-error');
        if (!error) {
          error = document.createElement('p');
          error.id = 'session-error';
          error.className = 'alert message-error';
          error.setAttribute('role', 'alert');
          document.body.prepend(error);
        }
        error.textContent =
          'Sign out could not be completed. Check your connection and try again.';
      });
  });

  setInterval(
    () => {
      if (!check() || heartbeatPending) return;
      const now = Date.now();
      if (lastActivity <= lastSentActivity || now - lastSent < heartbeatInterval)
        return;
      lastSent = now;
      lastSentActivity = lastActivity;
      heartbeatPending = true;
      post(policy.activityUrl)
        .then((response) => {
          if (response.status === 401 && !signingOut) ended(true);
          // A CSRF rejection does not mean the authenticated session has expired.
        })
        .catch(() => {})
        .finally(() => {
          heartbeatPending = false;
        });
    },
    Math.min(1000, heartbeatInterval),
  );
})();
