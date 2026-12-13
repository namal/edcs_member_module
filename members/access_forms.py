from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.models import Group, Permission
from django.db import transaction

from .permissions import (
    ACTIONS,
    MODULES,
    MODULE_ACTIONS,
    CUSTOM_MODULE_PERMISSIONS,
    permission_name,
)
from .models import District, OfficeLocation, LedgerOfficerProfile, MemberLedger, Lager
from .navigation import GROUPS


def workspace_permissions():
    codenames = [
        permission_name(model, action).split(".", 1)[1]
        for model, *_ in MODULES
        for action in MODULE_ACTIONS.get(model, ACTIONS)
    ]
    codenames.append("view_securityauditlog")
    codenames.extend(CUSTOM_MODULE_PERMISSIONS)
    return Permission.objects.filter(
        content_type__app_label="members", codename__in=codenames
    ).select_related("content_type")


class WorkspacePasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].label = "Current password"
        self.fields["new_password2"].label = "Confirm new password"
        for field in self.fields.values():
            field.widget.attrs["class"] = "field-input"


class AccessFormMixin:
    def prepare_access_fields(self, relation_name):
        catalog = workspace_permissions()
        self.fields["module_permissions"].queryset = catalog
        if self.instance.pk:
            relation = getattr(self.instance, relation_name)
            self.initial["module_permissions"] = relation.filter(pk__in=catalog)
        for field in self.fields.values():
            field.widget.attrs["class"] = (
                "field-check"
                if isinstance(
                    field.widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)
                )
                else "field-input"
            )

    def save_permissions(self, relation):
        # Keep any advanced Django permissions outside the workspace catalog.
        preserved = list(relation.exclude(pk__in=workspace_permissions()))
        relation.set(preserved + list(self.cleaned_data["module_permissions"]))

    def permission_rows(self):
        selected = {str(value) for value in self["module_permissions"].value() or []}
        catalog = {
            permission.codename: permission
            for permission in self.fields["module_permissions"].queryset
        }
        rows = [
            {
                "label": label,
                "section": section,
                "cells": [
                    {
                        "id": (
                            catalog[permission_name(model, action).split(".", 1)[1]].pk
                            if action in MODULE_ACTIONS.get(model, ACTIONS)
                            else None
                        ),
                        "label": f"{action.capitalize()} {label.lower()}",
                        "checked": action in MODULE_ACTIONS.get(model, ACTIONS)
                        and str(
                            catalog[permission_name(model, action).split(".", 1)[1]].pk
                        )
                        in selected,
                    }
                    for action in ACTIONS
                ],
            }
            for model, label, section, *_ in MODULES
        ]
        permission = catalog.get("view_securityauditlog")
        if permission:
            rows.append(
                {
                    "label": "User & role security audit logs",
                    "section": "audit_logs",
                    "cells": [
                        {
                            "id": permission.pk if action == "view" else None,
                            "label": "View user and role security audit logs",
                            "checked": (
                                str(permission.pk) in selected
                                if action == "view"
                                else False
                            ),
                        }
                        for action in ACTIONS
                    ],
                }
            )
        for code, label in CUSTOM_MODULE_PERMISSIONS.items():
            permission = catalog.get(code)
            if permission:
                rows.append(
                    {
                        "label": label,
                        "section": next(
                            (
                                section
                                for model, _, section, *_ in MODULES
                                if model._meta.model_name
                                == permission.content_type.model
                            ),
                            "audit_logs",
                        ),
                        "cells": [
                            {
                                "id": permission.pk if action == "view" else None,
                                "label": label,
                                "checked": action == "view"
                                and str(permission.pk) in selected,
                            }
                            for action in ACTIONS
                        ],
                    }
                )
        return rows

    def permission_groups(self, rows):
        groups = []
        grouped_sections = set()
        for key, label, _, sections in GROUPS:
            group_rows = [
                row for section in sections for row in rows if row["section"] == section
            ]
            if group_rows:
                groups.append({"key": key, "label": label, "rows": group_rows})
                grouped_sections.update(sections)
        remaining = [row for row in rows if row["section"] not in grouped_sections]
        if remaining:
            groups.append(
                {"key": "other", "label": "Other permissions", "rows": remaining}
            )
        return groups


class WorkspaceUserForm(AccessFormMixin, forms.ModelForm):
    epf_number = forms.CharField(label="EPF number", max_length=30, required=False)
    zonal_offices = forms.ModelMultipleChoiceField(
        label="Assigned zonal offices",
        queryset=OfficeLocation.objects.select_related("district").order_by(
            "district__name", "name"
        ),
        required=False,
        widget=forms.CheckboxSelectMultiple(),
        help_text="Select one or more zonal offices in the assigned branches. Member access also requires an assigned ledger.",
    )
    districts = forms.ModelMultipleChoiceField(
        queryset=District.objects.order_by("name"),
        required=False,
        widget=forms.CheckboxSelectMultiple(),
        label="Assigned branches",
        help_text="Choose one or more branches. Module permissions apply only within these branches. No selection means no branch record access. Administrators have access to every branch.",
    )
    lagers = forms.ModelMultipleChoiceField(
        label="Shared lager access",
        queryset=Lager.objects.select_related("zonal_office__district").order_by(
            "zonal_office__district__name", "zonal_office__name", "name", "pk"
        ),
        required=False,
        widget=forms.CheckboxSelectMultiple(),
        help_text="Select lagers this user can share with their maintenance officer. An EPF number and matching branch and zonal office assignments are required. Module permissions control the available actions.",
    )
    roles = forms.ModelMultipleChoiceField(
        queryset=Group.objects.order_by("name"),
        required=False,
        label="Roles",
        widget=forms.CheckboxSelectMultiple(),
        help_text="Role permissions are added to the direct permissions below.",
    )
    module_permissions = forms.ModelMultipleChoiceField(
        queryset=Permission.objects.none(), required=False
    )
    password1 = forms.CharField(
        label="New password",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Enter an initial password for the new account.",
    )
    password2 = forms.CharField(
        label="Confirm password",
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = get_user_model()
        fields = ["username", "first_name", "last_name", "email", "is_active"]

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        self.can_reset_password = actor.is_active and actor.is_superuser
        profile = (
            LedgerOfficerProfile.objects.filter(user=self.instance).first()
            if self.instance.pk
            else None
        )
        if profile:
            self.initial.update(
                epf_number=profile.epf_number,
                zonal_offices=profile.zonal_offices.all(),
                lagers=profile.lagers.all(),
            )
        self.fields["epf_number"].help_text = (
            "Required for maintenance officer assignments and shared lager access."
        )
        self.fields["email"].help_text = (
            "Optional. A welcome email is sent after a new account is saved "
            "when an email address is provided."
        )
        self.prepare_access_fields("user_permissions")
        if self.instance.pk:
            self.initial["roles"] = self.instance.groups.all()
            self.initial["districts"] = self.instance.assigned_districts.all()
            if self.can_reset_password:
                self.fields["password1"].help_text = (
                    "Leave both password fields blank to keep the current password. "
                    "Enter matching passwords to reset it."
                )
            else:
                self.fields.pop("password1")
                self.fields.pop("password2")
        else:
            self.fields["password1"].required = True
            self.fields["password2"].required = True

    def clean(self):
        data = super().clean()
        if (
            self.instance.pk
            and not self.can_reset_password
            and any(
                self.data.get(name) for name in ("password", "password1", "password2")
            )
        ):
            self.add_error(
                None,
                "Only administrators can reset passwords here. Use Change password to update your own password.",
            )
        epf = (data.get("epf_number") or "").strip().upper() or None
        data["epf_number"] = epf
        if (
            epf
            and LedgerOfficerProfile.objects.filter(epf_number=epf)
            .exclude(user_id=self.instance.pk)
            .exists()
        ):
            self.add_error(
                "epf_number", "This EPF number is already assigned to another user."
            )
        zones = data.get("zonal_offices", [])
        district_ids = {item.pk for item in data.get("districts", [])}
        if any(office.district_id not in district_ids for office in zones):
            self.add_error(
                "zonal_offices",
                "Choose zonal offices belonging to the selected branches.",
            )
        lagers = data.get("lagers", [])
        if lagers and not epf:
            self.add_error("epf_number", "Enter an EPF number for shared lager access.")
        zone_ids = {office.pk for office in zones}
        if any(
            lager.zonal_office_id not in zone_ids
            or lager.zonal_office.district_id not in district_ids
            for lager in lagers
        ):
            self.add_error(
                "lagers", "Choose lagers in the selected branches and zonal offices."
            )
        if self.instance.pk:
            if self.instance.assigned_lagers.exists() and (
                not epf or not data.get("is_active")
            ):
                self.add_error(
                    "epf_number" if not epf else "is_active",
                    "Reassign this user's ledger masters before removing the EPF number or deactivating the account.",
                )
            active = MemberLedger.objects.filter(
                maintenance_officer=self.instance, status="active"
            )
            if (
                not self.instance.is_superuser
                and active.exclude(
                    zonal_office_id__in={office.pk for office in zones}
                ).exists()
            ):
                self.add_error(
                    "zonal_offices",
                    "Reassign active ledgers before removing their zonal office from this officer.",
                )
            if active.exists() and (not epf or not data.get("is_active")):
                self.add_error(
                    "is_active",
                    "Reassign active ledgers before deactivating this officer or removing the EPF number.",
                )
            if (
                not self.instance.is_superuser
                and active.filter(
                    district_id__in=set(
                        self.instance.assigned_districts.values_list("pk", flat=True)
                    )
                    - {item.pk for item in data.get("districts", [])}
                ).exists()
            ):
                self.add_error(
                    "districts",
                    "Reassign active ledgers before removing their branch access from this officer.",
                )
        if data.get("password1") != data.get("password2"):
            self.add_error("password2", "The passwords do not match.")
        if self.instance.pk and not data.get("is_active"):
            if self.instance.pk == self.actor.pk:
                self.add_error("is_active", "You cannot deactivate your own account.")
            elif self.instance.is_superuser:
                self.add_error(
                    "is_active", "Superuser accounts must remain active in this panel."
                )
        return data

    def _post_clean(self):
        super()._post_clean()
        if password := self.cleaned_data.get("password1"):
            try:
                password_validation.validate_password(password, self.instance)
            except forms.ValidationError as error:
                self.add_error("password1", error)

    @property
    def zonal_office_groups(self):
        choices = {
            str(choice.data["value"]): choice for choice in self["zonal_offices"]
        }
        groups = {}
        for office in self.fields["zonal_offices"].queryset:
            group = groups.setdefault(
                office.district_id, {"district": office.district, "choices": []}
            )
            group["choices"].append(choices[str(office.pk)])
        return list(groups.values())

    @property
    def lager_groups(self):
        choices = {str(choice.data["value"]): choice for choice in self["lagers"]}
        groups = {}
        for lager in self.fields["lagers"].queryset:
            group = groups.setdefault(
                lager.zonal_office_id, {"office": lager.zonal_office, "choices": []}
            )
            group["choices"].append(choices[str(lager.pk)])
        return list(groups.values())

    @transaction.atomic
    def save(self):
        if self.instance.pk:
            get_user_model().objects.select_for_update().get(pk=self.instance.pk)
        user = super().save(commit=False)
        if (not user.pk or self.can_reset_password) and (
            password := self.cleaned_data.get("password1")
        ):
            user.set_password(password)
        user.save()
        user.groups.set(self.cleaned_data["roles"])
        self.save_permissions(user.user_permissions)
        user.assigned_districts.set(self.cleaned_data["districts"])
        profile, _ = LedgerOfficerProfile.objects.update_or_create(
            user=user,
            defaults={
                "epf_number": self.cleaned_data.get("epf_number"),
            },
        )
        profile.zonal_offices.set(self.cleaned_data["zonal_offices"])
        profile.lagers.set(self.cleaned_data["lagers"])
        return user


class WorkspaceRoleForm(AccessFormMixin, forms.ModelForm):
    module_permissions = forms.ModelMultipleChoiceField(
        queryset=Permission.objects.none(), required=False
    )

    class Meta:
        model = Group
        fields = ["name"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.prepare_access_fields("permissions")

    @transaction.atomic
    def save(self):
        role = super().save()
        self.save_permissions(role.permissions)
        return role
