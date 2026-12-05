import math
import time
from uuid import uuid4
from django.conf import settings
from django.contrib.auth import logout
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from .session_policy import LAST_ACTIVITY, SCOPE


class WorkspaceNotFoundMiddleware:
    """Use the branded page for HTML 404s, including Django's DEBUG responses."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (
            response.status_code != 404
            or response.get("Content-Type", "").split(";", 1)[0] != "text/html"
            or getattr(response, "_workspace_not_found", False)
        ):
            return response
        from .views import page_not_found

        branded = page_not_found(request)
        for name, value in response.items():
            if name.lower() not in ("content-type", "content-length"):
                branded[name] = value
        branded.cookies.update(response.cookies)
        return branded


class PrivateSessionMiddleware:
    """Enforce idle expiry independently of polling and protect authenticated caches."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        authenticated = request.user.is_authenticated
        previous = None
        user_pk = request.user.pk if authenticated else None
        touched = False
        if authenticated:
            now = time.time()
            previous = request.session.get(LAST_ACTIVITY)
            # Existing sessions adopt the policy without forcing a deployment logout.
            if not isinstance(previous, (int, float)) or not math.isfinite(previous):
                previous = now
                request.session[LAST_ACTIVITY] = now
            if now - previous >= settings.SESSION_COOKIE_AGE:
                logout(request)
            else:
                if not request.session.get(SCOPE):
                    request.session[SCOPE] = uuid4().hex
                passive = request.path_info in (
                    reverse("session_status"),
                    reverse("logout"),
                )
                mode = request.headers.get("Sec-Fetch-Mode")
                navigation = request.method in ("GET", "HEAD") and (
                    mode == "navigate"
                    or (
                        mode is None
                        and not request.path_info.startswith("/api/")
                        and not request.headers.get("X-Requested-With")
                    )
                )
                expected_scope = request.headers.get("X-Session-Scope")
                if (
                    not passive
                    and (
                        not expected_scope
                        or expected_scope == request.session.get(SCOPE)
                    )
                    and (navigation or request.method not in ("GET", "HEAD", "OPTIONS"))
                ):
                    request.session[LAST_ACTIVITY] = now
                    touched = True
        response = self.get_response(request)
        if touched and response.status_code >= 400 and request.user.pk == user_pk:
            request.session[LAST_ACTIVITY] = previous
        if authenticated or request.user.is_authenticated:
            add_never_cache_headers(response)
        return response
