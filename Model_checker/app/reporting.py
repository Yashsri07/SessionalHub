from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from .models import StudentResult


def build_marksheet(result: StudentResult, destination: Path) -> None:
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(destination), pagesize=A4, leftMargin=14*mm, rightMargin=14*mm, topMargin=14*mm)
    story = [Paragraph("SessionalHub — Provisional Marksheet", styles["Title"]),
             Paragraph(f"Roll No: <b>{result.roll_number}</b> &nbsp;&nbsp; Source: {result.source_file}", styles["BodyText"]),
             Paragraph(f"Total: <b>{result.total_awarded:g} / {result.total_max:g}</b>", styles["Heading2"]), Spacer(1, 5*mm)]
    rows = [["Question", "Semantic", "Keywords", "Formula", "Diagram", "Awarded", "Review / feedback"]]
    for score in result.scores:
        review = "; ".join(score.review_flags) or score.feedback
        rows.append([score.question_number, f"{score.semantic.score:g}/{score.semantic.max_score:g}",
                     f"{score.keywords.score:g}/{score.keywords.max_score:g}", f"{score.formula.score:g}/{score.formula.max_score:g}",
                     f"{score.diagram.score:g}/{score.diagram.max_score:g}", f"{score.awarded:g}/{score.max_marks:g}", review])
    table = Table(rows, colWidths=[16*mm, 20*mm, 20*mm, 19*mm, 19*mm, 19*mm, 51*mm], repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#1f4e78")), ("TEXTCOLOR", (0,0), (-1,0), colors.white),
                               ("GRID", (0,0), (-1,-1), 0.25, colors.grey), ("VALIGN", (0,0), (-1,-1), "TOP"),
                               ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"), ("FONTSIZE", (0,0), (-1,-1), 7), ("LEADING", (0,0), (-1,-1), 9), ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#f3f6f8")])]))
    story += [table, Spacer(1, 4*mm), Paragraph("This is AI-assisted provisional marking. Teacher review is required for all flagged answers.", styles["Italic"])]
    doc.build(story)
