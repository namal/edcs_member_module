"""Build the loan guide with the repository's existing DOCX renderer."""

import importlib.util
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs/EDCS_Loan_Workflow_User_Guide.md"
OUTPUT = SOURCE.with_suffix(".docx")


def main():
    spec = importlib.util.spec_from_file_location(
        "edcs_loan_guide_renderer", Path(__file__).with_name("build_user_manual.py")
    )
    renderer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(renderer)
    renderer.SOURCE = SOURCE
    renderer.OUTPUT = OUTPUT
    renderer.build({})
    with zipfile.ZipFile(OUTPUT) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    parts["word/header1.xml"] = parts["word/header1.xml"].replace(
        b"USER MANUAL", b"LOAN WORKFLOW GUIDE"
    )
    parts["word/footer1.xml"] = (
        parts["word/footer1.xml"]
        .replace(b"EDCS-UM-001", b"EDCS-LW-001")
        .replace(b"v1.1", b"v1.0")
        .replace(b"15 November 2026", b"6 December 2026")
    )
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    styles = ET.fromstring(parts["word/styles.xml"])
    for style in styles.findall(f"{w}style"):
        if style.get(f"{w}styleId") == "Normal":
            ET.SubElement(style.find(f"{w}pPr"), f"{w}keepLines")
    parts["word/styles.xml"] = ET.tostring(
        styles, encoding="utf-8", xml_declaration=True
    )
    core = ET.fromstring(parts["docProps/core.xml"])
    for name, value in {
        "title": "EDCS Loan Workflow User Guide",
        "subject": "Loan Master, Member Loans, deductions, payroll reports and received repayments",
        "description": "Prepared 6 December 2026. Current application screenshots with fictional training records.",
    }.items():
        node = core.find(f"{{http://purl.org/dc/elements/1.1/}}{name}")
        if node is not None:
            node.text = value
    parts["docProps/core.xml"] = ET.tostring(
        core, encoding="utf-8", xml_declaration=True
    )
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    print(
        json.dumps(
            {
                "docx": str(OUTPUT),
                "screenshots": len(
                    [name for name in parts if name.startswith("word/media/")]
                )
                - 1,
            }
        )
    )


if __name__ == "__main__":
    main()
