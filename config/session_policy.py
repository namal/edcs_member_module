"""Server-owned idle deadline and a public identifier for coordinating browser tabs."""

import time
from uuid import uuid4
from django.conf import settings
from django.middleware.csrf import get_token
from django.urls import reverse

LAST_ACTIVITY = "idle_last_activity"
SCOPE = "idle_scope"


def start_session(request):
    request.session[SCOPE] = uuid4().hex
    request.session[LAST_ACTIVITY] = time.time()


def state(request):
    if not request.user.is_authenticated:
        return {"authenticated": False}
    now = time.time()
    if not request.session.get(SCOPE):
        request.session[SCOPE] = uuid4().hex
    last = request.session.get(LAST_ACTIVITY, now)
    return {
        "authenticated": True,
        "timeout": settings.SESSION_COOKIE_AGE,
        "remaining": max(
            0,
            min(
                settings.SESSION_COOKIE_AGE, settings.SESSION_COOKIE_AGE - (now - last)
            ),
        ),
        "scope": request.session[SCOPE],
        "activityUrl": reverse("session_activity"),
        "statusUrl": reverse("session_status"),
        "logoutUrl": reverse("logout"),
        "loginUrl": reverse("login"),
        "homeUrl": reverse("dashboard"),
        "csrfCookieName": settings.CSRF_COOKIE_NAME,
        "csrfToken": get_token(request),
    }


def same_session(request):
    expected = request.headers.get("X-Session-Scope") or request.POST.get(
        "session_scope"
    )
    return not expected or expected == request.session.get(SCOPE)
