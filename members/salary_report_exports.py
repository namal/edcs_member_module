"""Official single-office exports expose totals only, never internal breakdowns."""

import csv
import io
from decimal import Decimal
from django.template.loader import render_to_string
from django.utils import timezone
from .currency import format_currency

COMPANY = "Education Employees Co-operative Thrift & Credit Society Limited (EDCS)"
TITLE = "Monthly Salary Deduction Schedule"
HEADERS = [
    "No.",
    "Department / School Name",
    "Computer Number",
    "Member Name",
    "Deduction Amount (Rs.)",
]


def context(report):
    return dict(
        report=report,
        lines=report.lines.all(),
        company=COMPANY,
        report_title=TITLE,
        pdf=False,
    )


def report_pdf(report):
    from weasyprint import HTML

    html = render_to_string(
        "reports/salary_official.html", {**context(report), "pdf": True}
    )

    def no_fetch(url, *args, **kwargs):
        raise ValueError("Salary reports use embedded styles only.")

    return HTML(string=html, url_fetcher=no_fetch).write_pdf()


def safe_cell(value):
    value = str(value)
    return (
        "'" + value
        if value.lstrip().startswith(("=", "+", "-", "@"))
        or value.startswith(("\t", "\r", "\n"))
        else value
    )


def _header(report):
    return [
        [COMPANY],
        [TITLE],
        ["To:", "Zonal Director of Education"],
        ["Zonal Education Office", report.office_snapshot["name"]],
        ["Address", report.office_snapshot["address"]],
        ["Deduction Month", report.month.strftime("%B %Y")],
        ["Reference Number", report.reference],
        ["Date", str(timezone.localtime(report.generated_at).date())],
        ["Status", report.get_status_display()],
        [],
        HEADERS,
    ]


def report_csv(report):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    for row in _header(report):
        writer.writerow([safe_cell(value) for value in row])
    for index, line in enumerate(report.lines.all(), 1):
        item = line.member_snapshot
        writer.writerow(
            [
                index,
                safe_cell(item["department"]),
                safe_cell(item["computer_no"]),
                safe_cell(item["name"]),
                format_currency(line.total),
            ]
        )
    writer.writerow(["", "", "", "Grand Total", format_currency(report.grand_total)])
    writer.writerow(["Total Members", report.total_members])
    writer.writerow([])
    writer.writerow(["Prepared By", safe_cell(report.prepared_by)])
    writer.writerow(["Checked By", safe_cell(report.checked_by)])
    writer.writerow(["Authorised By", safe_cell(report.authorised_by)])
    return "\ufeff" + stream.getvalue()


def report_excel(report):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    book = Workbook()
    sheet = book.active
    sheet.title = report.reference
    for row in _header(report):
        sheet.append(row)
    for index, line in enumerate(report.lines.all(), 1):
        item = line.member_snapshot
        sheet.append(
            [index, item["department"], item["computer_no"], item["name"], line.total]
        )
        # Force text identifiers and names to remain text, even when starting '='.
        for column in (2, 3, 4):
            sheet.cell(sheet.max_row, column).data_type = "s"
        sheet.cell(sheet.max_row, 5).number_format = "#,##0.00"
    sheet.append(["", "", "", "Grand Total", report.grand_total])
    sheet.cell(sheet.max_row, 5).number_format = "#,##0.00"
    sheet.append(["Total Members", report.total_members])
    sheet.append([])
    sheet.append(["Prepared By", report.prepared_by, "Checked By", report.checked_by])
    sheet.append(["Authorised By", report.authorised_by])
    for row in sheet:
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for rowno in (1, 2):
        sheet.merge_cells(start_row=rowno, start_column=1, end_row=rowno, end_column=5)
        sheet.cell(rowno, 1).alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )
        sheet.row_dimensions[rowno].height = 30
    for rowno in range(3, 10):
        sheet.merge_cells(start_row=rowno, start_column=2, end_row=rowno, end_column=5)
        sheet.row_dimensions[rowno].height = (
            42 if len(str(sheet.cell(rowno, 1).value)) > 10 else 30
        )
    sheet.row_dimensions[5].height = max(
        30, 16 * (report.office_snapshot["address"].count("\n") + 1)
    )
    sheet.row_dimensions[11].height = 32
    for rowno in (1, 2, 11):
        for cell in sheet[rowno]:
            cell.font = Font(bold=True)
    for cell in sheet[11]:
        cell.fill = PatternFill("solid", fgColor="E2E8F0")
    for col, width in [("A", 9), ("B", 30), ("C", 21), ("D", 34), ("E", 24)]:
        sheet.column_dimensions[col].width = width
    sheet.freeze_panes = "A12"
    sheet.print_title_rows = "1:11"
    sheet.print_options.horizontalCentered = True
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.oddFooter.center.text = "Page &P of &N"
    sheet.print_area = f"A1:E{sheet.max_row}"
    if report.status == "draft":
        sheet.oddHeader.center.text = "DRAFT — NOT FINALISED"
    result = io.BytesIO()
    book.save(result)
    return result.getvalue()
