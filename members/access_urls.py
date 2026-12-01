from django.urls import path

from . import access_views as views
from . import csv_import_views

urlpatterns = [
    path("csv-imports/", csv_import_views.import_list, name="csv_import_list"),
    path(
        "csv-imports/templates/<str:target_key>/",
        csv_import_views.import_template,
        name="csv_import_template",
    ),
    path(
        "csv-imports/<int:pk>/",
        csv_import_views.import_detail,
        name="csv_import_detail",
    ),
    path(
        "csv-imports/<int:pk>/apply/",
        csv_import_views.import_apply,
        name="csv_import_apply",
    ),
    path(
        "csv-imports/<int:pk>/backup/",
        csv_import_views.import_backup,
        name="csv_import_backup",
    ),
    path("", views.administration, name="administration"),
    path("users/", views.user_list, name="access_users"),
    path("users/new/", views.user_form, name="access_user_create"),
    path("users/<int:pk>/", views.user_form, name="access_user_edit"),
    path("users/<int:pk>/delete/", views.user_delete, name="access_user_delete"),
    path("roles/", views.role_list, name="access_roles"),
    path("roles/new/", views.role_form, name="access_role_create"),
    path("roles/<int:pk>/", views.role_form, name="access_role_edit"),
    path("roles/<int:pk>/delete/", views.role_delete, name="access_role_delete"),
]
