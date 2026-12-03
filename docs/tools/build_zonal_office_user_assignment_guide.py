#!/usr/bin/env python3
"""Build the zonal-office assignment guide with the existing EDCS DOCX renderer.

Run with /usr/bin/python3. Convert the DOCX to PDF with LibreOffice.
"""

import importlib.util
from pathlib import Path
import zipfile
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs/EDCS_Zonal_Office_User_Assignment_Guide.md"
OUTPUT = SOURCE.with_suffix(".docx")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def main():
    spec = importlib.util.spec_from_file_location(
        "edcs_document_renderer", Path(__file__).with_name("build_user_manual.py")
    )
    renderer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(renderer)
    renderer.SOURCE = SOURCE
    renderer.OUTPUT = OUTPUT
    renderer.build({})
    with zipfile.ZipFile(OUTPUT) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    document = ET.fromstring(parts["word/document.xml"])
    # Keep the first procedure beside its title instead of a separate cover page.
    first_heading = True
    for paragraph in document.findall(f".//{W}body/{W}p"):
        properties = paragraph.find(f"{W}pPr")
        style = properties.find(f"{W}pStyle") if properties is not None else None
        if style is not None and style.get(f"{W}val") == "Heading1" and first_heading:
            page_break = properties.find(f"{W}pageBreakBefore")
            if page_break is not None:
                properties.remove(page_break)
            first_heading = False
    section = document.find(f".//{W}sectPr")
    title_page = section.find(f"{W}titlePg")
    if title_page is not None:
        section.remove(title_page)
    for table in document.findall(f".//{W}tbl"):
        first = table.find(f"{W}tr/{W}tc")
        text = "".join(first.itertext()) if first is not None else ""
        if "Database table" not in text:
            continue
        widths = ["5700", "4160"]
        for column, width in zip(table.findall(f"{W}tblGrid/{W}gridCol"), widths):
            column.set(f"{W}w", width)
        for row in table.findall(f"{W}tr"):
            for cell, width in zip(row.findall(f"{W}tc"), widths):
                cell.find(f"{W}tcPr/{W}tcW").set(f"{W}w", width)
    parts["word/document.xml"] = ET.tostring(
        document, encoding="utf-8", xml_declaration=True
    )
    styles = ET.fromstring(parts["word/styles.xml"])
    for style in styles.findall(f"{W}style"):
        name = style.get(f"{W}styleId")
        if name == "Title":
            style.find(f"{W}rPr/{W}sz").set(f"{W}val", "48")
            style.find(f"{W}pPr/{W}spacing").set(f"{W}before", "100")
        elif name in {"CoverLogo", "CoverSubtitle"}:
            spacing = style.find(f"{W}pPr/{W}spacing")
            spacing.set(f"{W}before", "0")
            spacing.set(f"{W}after", "120")
    parts["word/styles.xml"] = ET.tostring(
        styles, encoding="utf-8", xml_declaration=True
    )
    parts["word/header1.xml"] = parts["word/header1.xml"].replace(
        b"USER MANUAL", b"ZONAL OFFICE ASSIGNMENTS"
    )
    parts["word/footer1.xml"] = (
        parts["word/footer1.xml"]
        .replace(b"EDCS-UM-001", b"EDCS-ZOA-001")
        .replace(b"v1.1", b"v1.0")
        .replace(b"15 November 2026", b"3 December 2026")
    )
    core = ET.fromstring(parts["docProps/core.xml"])
    for key, value in {
        "title": "Assign Zonal Offices to a User",
        "subject": "User branch and zonal office assignments, EPF, Lager access and permissions",
        "description": "Administrator guide updated 3 December 2026 for the EDCS Member Management System.",
    }.items():
        core.find(f"{{http://purl.org/dc/elements/1.1/}}{key}").text = value
    parts["docProps/core.xml"] = ET.tostring(
        core, encoding="utf-8", xml_declaration=True
    )
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    print(OUTPUT)


if __name__ == "__main__":
    main()
