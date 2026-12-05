"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import include, path
from .views import (
    WorkspaceLoginView,
    WorkspaceLogoutView,
    WorkspacePasswordChangeView,
    session_activity,
    session_status,
)

handler404 = "config.views.page_not_found"

urlpatterns = [
    path("admin/django/", admin.site.urls),
    path("admin/", include("members.access_urls")),
    path(
        "login/",
        WorkspaceLoginView.as_view(),
        name="login",
    ),
    path("logout/", WorkspaceLogoutView.as_view(), name="logout"),
    path(
        "account/password/",
        WorkspacePasswordChangeView.as_view(),
        name="password_change",
    ),
    path("session/activity/", session_activity, name="session_activity"),
    path("session/status/", session_status, name="session_status"),
    path("", include("members.urls")),
]
