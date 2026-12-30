from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from backend.app.services.report_service import sanitize_excel_cell
from backend.app.services.weekly_review_service import STATUS_LABELS, WeeklyReview

CASE_HEADERS = ("Case", "Student", "Admission No.", "Section", "Teacher", "Status at week end", "Deadline", "Overdue", "Activity this week")


def _summary_rows(report):
    yield ("Measure", "Current week", "Previous week", "Change")
    for metric in report.metrics:
        yield (metric.label, metric.current, metric.previous, metric.current - metric.previous)


def _case_rows(window):
    yield CASE_HEADERS
    for case in window.cases:
        yield (case.id, case.student_name, case.admission_number, case.section_name or "Unsectioned",
               case.teacher_name or "Unassigned", STATUS_LABELS[case.status], case.deadline,
               "Yes" if case.overdue else "", ", ".join(case.activity))


def _report_details(report):
    yield f"{report.session_name} / {report.class_name} / {report.subject_name}"
    yield "Sections: " + (", ".join(report.section_names) or "None")
    yield f"Current: {report.current.start} to {report.current.end}"
    yield f"Previous: {report.previous.start} to {report.previous.end}"
    yield f"School time zone: {report.timezone}. Active roster: {report.roster_size}."
    if report.synthetic:
        yield "Includes synthetic demonstration data."


def _excel_table(sheet, rows, widths):
    rows = iter(rows)
    sheet.append(list(next(rows)))
    header_row = sheet.max_row
    for row in rows:
        sheet.append([sanitize_excel_cell(value) for value in row])
    for cell in sheet[header_row][:len(widths)]:
        cell.fill = PatternFill("solid", fgColor="233E63")
        cell.font = Font(bold=True, color="FFFFFF")
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(widths))}{sheet.max_row}"


def weekly_excel(report: WeeklyReview) -> BytesIO:
    book = Workbook()
    sheet = book.active
    sheet.title = "Weekly comparison"
    sheet.append(["Weekly student-support review"])
    sheet["A1"].font = Font(bold=True, size=16, color="233E63")
    for detail in _report_details(report):
        sheet.append([sanitize_excel_cell(detail)])
    sheet.append([])
    _excel_table(sheet, _summary_rows(report), (48, 18, 18, 14))
    for note in report.notes:
        sheet.append([note])
        row = sheet.max_row
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
        sheet.cell(row, 1).alignment = Alignment(wrap_text=True)
        sheet.row_dimensions[row].height = 32
    for title, window in (("Current week cases", report.current), ("Previous week cases", report.previous)):
        details = book.create_sheet(title)
        _excel_table(details, _case_rows(window), (10, 26, 19, 16, 24, 23, 16, 10, 48))
        for cell in details["G"][1:]:
            if cell.value:
                cell.number_format = "yyyy-mm-dd"
    result = BytesIO()
    book.save(result)
    result.seek(0)
    return result


def weekly_pdf(report: WeeklyReview) -> BytesIO:
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28,
                            title="Weekly student-support review")
    styles = getSampleStyleSheet()
    body = ParagraphStyle("ReviewTableCell", parent=styles["Normal"], fontSize=8, leading=11)
    header = ParagraphStyle("ReviewTableHeading", parent=body, fontName="Helvetica-Bold", textColor=colors.white)
    table_style = TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#233E63")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ])

    def table(rows, widths):
        cells = [[Paragraph(escape(str(value)) if value is not None else "", header if i == 0 else body)
                  for value in row] for i, row in enumerate(rows)]
        return LongTable(cells, colWidths=widths, repeatRows=1, hAlign="LEFT", style=table_style)

    blocks = [Paragraph("Weekly student-support review", styles["Title"])]
    blocks.extend(Paragraph(escape(detail), styles["Normal"]) for detail in _report_details(report))
    blocks.extend([Spacer(1, 12), table(_summary_rows(report), (280, 100, 100, 100)), Spacer(1, 8)])
    blocks.extend(Paragraph(escape(note), body) for note in report.notes)
    for title, window in (("Current week cases", report.current), ("Previous week cases", report.previous)):
        blocks.append(Paragraph(title, styles["Heading2"]))
        if window.cases:
            blocks.append(table(_case_rows(window), (34, 120, 80, 68, 100, 86, 67, 49, 145)))
        else:
            blocks.append(Paragraph("No cases in this window.", body))
    doc.build(blocks)
    output.seek(0)
    return output
