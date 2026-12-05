from django.contrib import messages
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.contrib.auth import logout as auth_logout
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse, reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_GET
from .session_policy import state, same_session, start_session
from members.access_forms import WorkspacePasswordChangeForm


class WorkspacePasswordChangeView(PasswordChangeView):
    form_class = WorkspacePasswordChangeForm
    template_name = "registration/password_change_form.html"
    success_url = reverse_lazy("password_change")
    extra_context = {"section": "account", "title": "Change password"}

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Your password has been changed.")
        return response


def page_not_found(request, exception=None):
    response = render(request, "404.html", status=404)
    response._workspace_not_found = True
    return response


@never_cache
@require_POST
def session_activity(request):
    if not request.user.is_authenticated:
        return JsonResponse({"authenticated": False}, status=401)
    if not same_session(request):
        return JsonResponse(state(request), status=409)
    return HttpResponse(status=204)


@never_cache
@require_GET
def session_status(request):
    # The idle middleware deliberately does not refresh this read-only check.
    return JsonResponse(
        state(request), status=200 if request.user.is_authenticated else 401
    )


class WorkspaceLogoutView(LogoutView):
    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated and not same_session(request):
            return JsonResponse(state(request), status=409)
        if request.headers.get("Accept") == "application/json":
            if request.user.is_authenticated:
                auth_logout(request)
            return HttpResponse(status=204)
        return super().post(request, *args, **kwargs)


class WorkspaceLoginView(LoginView):
    template_name = "registration/login.html"
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        start_session(self.request)
        return response

    def get_default_redirect_url(self):
        if self.request.user.is_superuser:
            return reverse("administration")
        return super().get_default_redirect_url()
