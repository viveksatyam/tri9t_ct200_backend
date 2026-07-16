from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.drawString(20 * mm, 286 * mm, "CardioTrack CT-200 Technical Manual")
    canvas.drawRightString(190 * mm, 12 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build(path: Path, *, pressure_limit: int, response_seconds: int, version: str, include_storage: bool):
    styles = getSampleStyleSheet()
    title = ParagraphStyle("TitleCustom", parent=styles["Title"], fontSize=20, leading=24, alignment=TA_CENTER, spaceAfter=18)
    h1 = ParagraphStyle("H1", parent=styles["Heading1"], fontSize=15, leading=18, spaceBefore=12, spaceAfter=6)
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=12, leading=15, spaceBefore=9, spaceAfter=4)
    body = ParagraphStyle("Body", parent=styles["BodyText"], fontSize=9.5, leading=13, spaceAfter=6)
    bullet = ParagraphStyle("Bullet", parent=body, leftIndent=12, bulletIndent=3)

    story = [
        Paragraph("CardioTrack CT-200 Home Blood Pressure Monitor", title),
        Paragraph(f"Technical Manual - {version}", styles["Heading2"]),
        Paragraph("This manual defines device behavior, safety limits, operating instructions, maintenance, and error handling for the fictional CT-200 monitor.", body),
        Spacer(1, 8),
        Paragraph("1 Introduction", h1),
        Paragraph("The CT-200 is intended for non-invasive measurement of systolic pressure, diastolic pressure, and pulse rate in adult home users.", body),
        Paragraph("1.1 Intended Use", h2),
        Paragraph("The device shall be used on the upper arm while the user is seated and resting. It is not intended for continuous monitoring or emergency diagnosis.", body),
        Paragraph("1.2 Device Components", h2),
        Paragraph("The package contains the monitor, upper-arm cuff, air tube, four AA batteries, storage pouch, and user manual.", body),
        Paragraph("2 Safety Information", h1),
        Paragraph("Read all safety information before measurement. Stop use if the cuff causes pain, numbness, or skin irritation.", body),
        Paragraph("2.1 Cuff Pressure Limits", h2),
        Paragraph(
            f"If cuff pressure exceeds {pressure_limit} mmHg, the device shall stop inflation, display error code E3, and automatically deflate within {response_seconds} second{'s' if response_seconds != 1 else ''}.",
            body,
        ),
        Paragraph("The device shall not begin a second inflation cycle until cuff pressure is below 15 mmHg.", body),
        Paragraph("2.2 Warnings", h2),
        Paragraph("Do not use the device on an injured arm, an arm with an intravenous line, or an arm on the side of a mastectomy without medical advice.", body),
        Paragraph("3 Operating Instructions", h1),
        Paragraph("3.1 Measurement Procedure", h2),
        Paragraph("1. Sit quietly for at least five minutes.", bullet),
        Paragraph("2. Wrap the cuff so its lower edge is 20 to 30 mm above the elbow.", bullet),
        Paragraph("3. Press START and remain still until the result is displayed.", bullet),
        Paragraph("3.2 Irregular Heartbeat", h2),
        Paragraph("Detection", h2),
        Paragraph("The irregular-heartbeat symbol shall appear when two or more pulse intervals differ from the average interval by more than 25 percent during one measurement.", body),
        PageBreak(),
        Paragraph("4 Maintenance", h1),
        Paragraph("4.1 Cleaning", h2),
        Paragraph("Wipe the monitor with a soft dry cloth. For visible soil, use a cloth lightly dampened with water and neutral detergent. Do not immerse the monitor or cuff.", body),
        Paragraph("4.2 Battery Replacement", h2),
        Paragraph("Replace all four batteries together when the low-battery symbol remains visible after startup.", body),
        Paragraph("5 Accessories", h1),
        Paragraph("5.1 Cleaning", h2),
        Paragraph("Clean the storage pouch separately with a dry cloth. The optional large cuff may be surface-cleaned but shall not be machine washed.", body),
        Paragraph("6 Error Codes", h1),
        Paragraph("The following table summarizes user-visible error behavior.", body),
        Table(
            [
                ["Error Code", "Meaning", "Required Response"],
                ["E1", "Cuff connection problem", "Reconnect the air tube and repeat measurement"],
                ["E2", "Movement detected", "Remain still and repeat measurement"],
                ["E3", "Excessive cuff pressure", "Auto-deflate and prevent restart until safe"],
            ],
            colWidths=[30 * mm, 55 * mm, 85 * mm],
            repeatRows=1,
            style=TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            ),
        ),
        Spacer(1, 12),
        Paragraph("Figure 1. Correct cuff placement on the upper arm.", body),
    ]
    if include_storage:
        story.extend(
            [
                Paragraph("7 Storage and Transport", h1),
                Paragraph("Store the monitor between -20 C and 60 C and at relative humidity from 10 percent to 95 percent, non-condensing.", body),
            ]
        )

    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=22 * mm,
        bottomMargin=18 * mm,
        title=f"CT-200 Manual {version}",
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    build(DATA / "demo_ct200_manual_v1.pdf", pressure_limit=300, response_seconds=2, version="Version 1", include_storage=False)
    build(DATA / "demo_ct200_manual_v2.pdf", pressure_limit=280, response_seconds=1, version="Version 2", include_storage=True)
    print("Demo PDFs created.")
