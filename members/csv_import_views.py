import csv
import json

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .access_views import superuser_required
from .csv_imports import (
    MAX_BYTES,
    MODES,
    TARGETS,
    ImportRowsError,
    apply_import,
    prepare_import,
)
from .member_migration import REQUIRED_FIELDS
from .models import CSVImportBatch, MemberMigrationRecord


class CSVUploadForm(forms.Form):
    target = forms.ChoiceField(
        choices=[(key, target.label) for key, target in TARGETS.items()],
        widget=forms.HiddenInput,
    )
    mode = forms.ChoiceField(choices=MODES, label="Import action")
    csv_file = forms.FileField(
        label="CSV or Excel file",
        widget=forms.FileInput(
            attrs={
                "accept": ".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            }
        ),
    )

    def __init__(self, *args, target="members", **kwargs):
        super().__init__(*args, **kwargs)
        if target != "members":
            self.fields["mode"].choices = MODES[:2]
        for field in self.fields.values():
            field.widget.attrs["class"] = "field-input"

    def clean_csv_file(self):
        upload = self.cleaned_data["csv_file"]
        if upload.size > MAX_BYTES:
            raise forms.ValidationError(
                "Upload a CSV or Excel file of 5 MB or smaller."
            )
        return upload


@superuser_required
def import_list(request):
    key = (
        request.POST.get("target", "members")
        if request.method == "POST"
        else request.GET.get("target", "members")
    )
    target = TARGETS.get(key, TARGETS["members"])
    form = CSVUploadForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        target=target.key,
        initial={"target": target.key, "mode": "append"},
    )
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["csv_file"]
        try:
            batch = prepare_import(
                form.cleaned_data["target"],
                form.cleaned_data["mode"],
                upload.name,
                upload.read(MAX_BYTES + 1),
                request.user,
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("csv_import_detail", pk=batch.pk)
    current = (
        MemberMigrationRecord.objects.filter(member__isnull=True)
        if target.key == "members"
        else target.model.objects.all()
    )
    current_rows = [
        {
            "pk": item.pk,
            "identifier": getattr(item, "code", getattr(item, "member_no", "—")),
            "label": str(item),
            "data": getattr(item, "data", {}),
            "missing": getattr(item, "missing_fields", []),
        }
        for item in current[:10]
    ]
    batches = list(CSVImportBatch.objects.select_related("created_by")[:20])
    for batch in batches:
        batch.target_label = TARGETS[batch.target].label
    configured = target.form(user=request.user) if target.form else None
    required_member_fields = {name for name, label in REQUIRED_FIELDS}
    columns = []
    for field in target.fields:
        columns.append(
            {
                "name": field.column,
                "label": field.verbose_name,
                "required": (
                    field.name in required_member_fields
                    if target.key == "members"
                    else configured.fields[field.name].required
                    and not field.has_default()
                ),
                "reference": (
                    field.related_model._meta.db_table if field.is_relation else ""
                ),
                "default": str(field.get_default()) if field.has_default() else "",
            }
        )
    return render(
        request,
        "administration/csv_import_list.html",
        {
            "section": "csv_imports",
            "title": "CSV imports",
            "form": form,
            "targets": TARGETS.values(),
            "target": target,
            "columns": columns,
            "current_count": current.count(),
            "current_rows": current_rows,
            "batches": batches,
        },
    )


@superuser_required
def import_detail(request, pk):
    batch = get_object_or_404(CSVImportBatch, pk=pk)
    rows = [
        [row.get(name, "") for name in batch.payload["headers"]]
        for row in batch.payload["rows"][:10]
    ]
    return render(
        request,
        "administration/csv_import_detail.html",
        {
            "section": "csv_imports",
            "title": "CSV import preview",
            "batch": batch,
            "target": TARGETS[batch.target],
            "preview_rows": rows,
            "has_backup": "replaced_records" in batch.payload,
        },
    )


@superuser_required
@require_POST
def import_apply(request, pk):
    batch = get_object_or_404(CSVImportBatch, pk=pk)
    if (
        batch.mode == "replace"
        and batch.status != CSVImportBatch.Status.IMPORTED
        and request.POST.get("confirm_replace") != "yes"
    ):
        messages.error(
            request,
            "Confirm replacement of incomplete member records before importing.",
        )
        return redirect("csv_import_detail", pk=pk)
    try:
        batch = apply_import(pk, request.user)
    except ImportRowsError as error:
        batch.errors = error.errors
        batch.status = CSVImportBatch.Status.INVALID
        batch.save(update_fields=["errors", "status"])
        messages.error(
            request,
            "Validation changed since preview. No table records were changed; review the errors and upload again.",
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(
            request,
            f"File imported: {batch.summary['created']} added, {batch.summary['updated']} updated, {batch.summary['skipped']} skipped.",
        )
    return redirect("csv_import_detail", pk=pk)


@superuser_required
def import_template(request, target_key):
    if target_key not in TARGETS:
        from django.http import Http404

        raise Http404
    target = TARGETS[target_key]
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="{target.key}_template.csv"'
    )
    csv.writer(response).writerow(target.headers)
    return response


@superuser_required
def import_backup(request, pk):
    batch = get_object_or_404(CSVImportBatch, pk=pk)
    if "replaced_records" not in batch.payload:
        from django.http import Http404

        raise Http404
    response = HttpResponse(
        json.dumps(batch.payload["replaced_records"], ensure_ascii=False, indent=2),
        content_type="application/json",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="member_records_before_import_{batch.pk}.json"'
    )
    return response
