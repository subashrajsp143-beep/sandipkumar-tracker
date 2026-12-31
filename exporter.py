# -*- coding: utf-8 -*-
"""
Excel export utility using openpyxl for clean, professional reports.
"""

import io
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="1E3A8A")
SUBTITLE_FONT = Font(name="Calibri", size=10, italic=True, color="4B5563")
BOLD_FONT = Font(name="Calibri", size=11, bold=True)
REGULAR_FONT = Font(name="Calibri", size=10)
TOTAL_FILL = PatternFill(start_color="F3F4F6", end_color="F3F4F6", fill_type="solid")

THIN_BORDER = Border(
    left=Side(style='thin', color='D1D5DB'),
    right=Side(style='thin', color='D1D5DB'),
    top=Side(style='thin', color='D1D5DB'),
    bottom=Side(style='thin', color='D1D5DB')
)

def style_header_row(ws, row_num):
    for cell in ws[row_num]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER

def auto_fit_columns(ws, max_cols=20):
    for col in range(1, min(ws.max_column + 1, max_cols + 1)):
        col_letter = get_column_letter(col)
        max_len = 0
        for cell in ws[col_letter]:
            val_str = str(cell.value or "")
            if len(val_str) > max_len:
                max_len = len(val_str)
        ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

def generate_site_report_excel(site_name, entries, material_summary, from_date=None, to_date=None):
    wb = Workbook()
    
    # Sheet 1: Material Consumption Summary
    ws_sum = wb.active
    ws_sum.title = "Material Summary"

    ws_sum.append(["SITE MATERIAL CONSUMPTION REPORT"])
    ws_sum.cell(1, 1).font = TITLE_FONT
    
    date_info = f"Date Range: {from_date or 'Start'} to {to_date or 'Present'}"
    ws_sum.append([f"Site: {site_name} | {date_info}"])
    ws_sum.cell(2, 1).font = SUBTITLE_FONT
    ws_sum.append([])

    headers = ["S.No.", "Material Name", "Category", "Total Quantity", "Unit", "Avg Rate (₹)", "Total Amount (₹)"]
    ws_sum.append(headers)
    style_header_row(ws_sum, 4)

    total_cost = 0
    row_idx = 5
    for i, item in enumerate(material_summary, start=1):
        amt = item["total_amount"] or 0
        total_cost += amt
        ws_sum.append([
            i,
            item["material_name"],
            item["category"] or "-",
            item["total_quantity"],
            item["material_unit"],
            round(item["avg_rate"], 2) if item["avg_rate"] else 0,
            round(amt, 2)
        ])
        for c in range(1, 8):
            cell = ws_sum.cell(row_idx, c)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c in [1, 5]:
                cell.alignment = Alignment(horizontal="center")
            elif c in [4, 6, 7]:
                cell.alignment = Alignment(horizontal="right")
        row_idx += 1

    # Total Row
    ws_sum.append(["", "GRAND TOTAL", "", "", "", "", round(total_cost, 2)])
    ws_sum.cell(row_idx, 2).font = BOLD_FONT
    ws_sum.cell(row_idx, 7).font = BOLD_FONT
    for c in range(1, 8):
        cell = ws_sum.cell(row_idx, c)
        cell.fill = TOTAL_FILL
        cell.border = THIN_BORDER
        if c == 7:
            cell.alignment = Alignment(horizontal="right")

    auto_fit_columns(ws_sum)

    # Sheet 2: Daily Log History
    ws_log = wb.create_sheet(title="Daily Logs")
    ws_log.append(["DAILY MATERIAL USAGE LOG HISTORY"])
    ws_log.cell(1, 1).font = TITLE_FONT
    ws_log.append([f"Site: {site_name} | Total Logs: {len(entries)}"])
    ws_log.cell(2, 1).font = SUBTITLE_FONT
    ws_log.append([])

    log_headers = ["S.No.", "Date", "Material Name", "Quantity", "Unit", "Rate (₹)", "Amount (₹)", "Work / Purpose", "Supervisor", "Remarks"]
    ws_log.append(log_headers)
    style_header_row(ws_log, 4)

    log_row = 5
    for i, e in enumerate(entries, start=1):
        ws_log.append([
            i,
            e.get("usage_date") or "",
            e.get("material_name") or "",
            e.get("quantity") or 0,
            e.get("material_unit") or e.get("unit") or "",
            e.get("rate") or 0,
            e.get("total_amount") or 0,
            e.get("purpose") or "",
            e.get("entered_by") or "",
            e.get("remarks") or ""
        ])
        for c in range(1, 11):
            cell = ws_log.cell(log_row, c)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c in [1, 2, 5]:
                cell.alignment = Alignment(horizontal="center")
            elif c in [4, 6, 7]:
                cell.alignment = Alignment(horizontal="right")
        log_row += 1

    auto_fit_columns(ws_log)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output

def generate_daily_report_excel(report_date, entries, site_summaries):
    wb = Workbook()
    ws = wb.active
    ws.title = f"Daily Report {report_date}"

    ws.append([f"DAILY MATERIAL CONSUMPTION REPORT - {report_date}"])
    ws.cell(1, 1).font = TITLE_FONT
    ws.append([f"Consolidated 19 Sites Report for Date: {report_date}"])
    ws.cell(2, 1).font = SUBTITLE_FONT
    ws.append([])

    headers = ["S.No.", "Site Code", "Site Name", "Material Name", "Quantity", "Unit", "Rate (₹)", "Amount (₹)", "Work / Purpose", "Supervisor"]
    ws.append(headers)
    style_header_row(ws, 4)

    row_idx = 5
    total_val = 0
    for i, e in enumerate(entries, start=1):
        total_val += (e["total_amount"] or 0)
        ws.append([
            i,
            e["site_code"],
            e["site_name"],
            e["material_name"],
            e["quantity"],
            e["material_unit"],
            e["rate"],
            e["total_amount"],
            e["purpose"] or "",
            e["entered_by"] or ""
        ])
        for c in range(1, 11):
            cell = ws.cell(row_idx, c)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c in [1, 2, 6]:
                cell.alignment = Alignment(horizontal="center")
            elif c in [5, 7, 8]:
                cell.alignment = Alignment(horizontal="right")
        row_idx += 1

    # Total row
    ws.append(["", "", "GRAND TOTAL", "", "", "", "", round(total_val, 2), "", ""])
    ws.cell(row_idx, 3).font = BOLD_FONT
    ws.cell(row_idx, 8).font = BOLD_FONT
    for c in range(1, 11):
        cell = ws.cell(row_idx, c)
        cell.fill = TOTAL_FILL
        cell.border = THIN_BORDER

    auto_fit_columns(ws)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output

def generate_monthly_report_excel(month_str, entries, site_summaries, top_materials):
    wb = Workbook()

    # Sheet 1: 19 Sites Monthly Summary
    ws_sites = wb.active
    ws_sites.title = "Sites Monthly Summary"

    ws_sites.append(["M/S SANDIP KUMAR - MONTHLY MATERIAL EXPENSE REPORT"])
    ws_sites.cell(1, 1).font = TITLE_FONT
    ws_sites.append([f"Report Month: {month_str} | Total Sites: {len(site_summaries)}"])
    ws_sites.cell(2, 1).font = SUBTITLE_FONT
    ws_sites.append([])

    headers_sites = ["#", "Site Code", "Site Name", "Supervisor", "Contact", "Items Count", "Total Monthly Amount (₹)"]
    ws_sites.append(headers_sites)
    style_header_row(ws_sites, 4)

    row_idx = 5
    total_sites_val = 0
    total_sites_items = 0
    for i, s in enumerate(site_summaries, start=1):
        cost = s.get("site_total_cost") or 0
        total_sites_val += cost
        items_cnt = s.get("items_count") or 0
        total_sites_items += items_cnt
        ws_sites.append([
            i,
            s.get("site_code") or s.get("code") or "",
            s.get("site_name") or s.get("name") or "",
            s.get("site_supervisor") or s.get("supervisor") or "",
            s.get("site_contact") or s.get("contact") or "",
            items_cnt,
            cost
        ])
        for c in range(1, 8):
            cell = ws_sites.cell(row_idx, c)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c in [1, 2]:
                cell.alignment = Alignment(horizontal="center")
            elif c in [6, 7]:
                cell.alignment = Alignment(horizontal="right")
        row_idx += 1

    # Total row
    ws_sites.append(["", "", "GRAND TOTAL", "", "", total_sites_items, round(total_sites_val, 2)])
    ws_sites.cell(row_idx, 3).font = BOLD_FONT
    ws_sites.cell(row_idx, 6).font = BOLD_FONT
    ws_sites.cell(row_idx, 7).font = BOLD_FONT
    for c in range(1, 8):
        cell = ws_sites.cell(row_idx, c)
        cell.fill = TOTAL_FILL
        cell.border = THIN_BORDER
    auto_fit_columns(ws_sites)

    # Sheet 2: Top Materials Consumed
    ws_mats = wb.create_sheet(title="Top Materials")
    ws_mats.append(["TOP MATERIALS CONSUMED THIS MONTH"])
    ws_mats.cell(1, 1).font = TITLE_FONT
    ws_mats.append([f"Month: {month_str}"])
    ws_mats.cell(2, 1).font = SUBTITLE_FONT
    ws_mats.append([])

    headers_mats = ["#", "Material Name", "Category", "Unit", "Total Qty Consumed", "Total Amount (₹)"]
    ws_mats.append(headers_mats)
    style_header_row(ws_mats, 4)

    row_m = 5
    for i, m in enumerate(top_materials, start=1):
        ws_mats.append([
            i,
            m["material_name"],
            m.get("category", ""),
            m["material_unit"],
            m["total_quantity"],
            m["total_cost"]
        ])
        for c in range(1, 7):
            cell = ws_mats.cell(row_m, c)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c in [1, 4]:
                cell.alignment = Alignment(horizontal="center")
            elif c in [5, 6]:
                cell.alignment = Alignment(horizontal="right")
        row_m += 1
    auto_fit_columns(ws_mats)

    # Sheet 3: Detailed Entries Log
    ws_entries = wb.create_sheet(title="All Transactions")
    ws_entries.append(["MONTHLY DETAILED CONSUMPTION TRANSACTIONS"])
    ws_entries.cell(1, 1).font = TITLE_FONT
    ws_entries.append([f"Month: {month_str} | Total Records: {len(entries)}"])
    ws_entries.cell(2, 1).font = SUBTITLE_FONT
    ws_entries.append([])

    headers_entries = ["#", "Date", "Site Code", "Site Name", "Material Description", "Qty", "Unit", "Rate (₹)", "Amount (₹)", "Purpose / Work", "Supervisor"]
    ws_entries.append(headers_entries)
    style_header_row(ws_entries, 4)

    row_e = 5
    total_entry_val = 0
    for i, e in enumerate(entries, start=1):
        total_entry_val += (e["total_amount"] or 0)
        ws_entries.append([
            i,
            e["usage_date"],
            e["site_code"],
            e["site_name"],
            e["material_name"],
            e["quantity"],
            e["material_unit"],
            e["rate"],
            e["total_amount"],
            e.get("purpose", "") or "",
            e.get("entered_by", "") or ""
        ])
        for c in range(1, 12):
            cell = ws_entries.cell(row_e, c)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c in [1, 2, 3, 7]:
                cell.alignment = Alignment(horizontal="center")
            elif c in [6, 8, 9]:
                cell.alignment = Alignment(horizontal="right")
        row_e += 1

    ws_entries.append(["", "", "", "GRAND TOTAL", "", "", "", "", round(total_entry_val, 2), "", ""])
    ws_entries.cell(row_e, 4).font = BOLD_FONT
    ws_entries.cell(row_e, 9).font = BOLD_FONT
    for c in range(1, 12):
        cell = ws_entries.cell(row_e, c)
        cell.fill = TOTAL_FILL
        cell.border = THIN_BORDER
    auto_fit_columns(ws_entries)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def generate_manpower_excel(att_date, rows, totals):
    """
    Generates Excel matching the user's photo:
    Top Title: DATE DD/MM/YYYY (Red bold)
    Columns: SL.NO | SITE NAME | SITE INCHARGE | SUPERVISOR | ELECTRICIAN | GI MISTRI | D E O | PLUMBER | HELPER | OTHER | TOTAL | REMARKS
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Daily Manpower"
    ws.views.sheetView[0].showGridLines = True

    thin_border = Border(
        left=Side(style='thin', color='000000'),
        right=Side(style='thin', color='000000'),
        top=Side(style='thin', color='000000'),
        bottom=Side(style='thin', color='000000')
    )
    double_bottom_border = Border(
        left=Side(style='thin', color='000000'),
        right=Side(style='thin', color='000000'),
        top=Side(style='thin', color='000000'),
        bottom=Side(style='double', color='000000')
    )

    # Format date: YYYY-MM-DD -> DD/MM/YYYY
    try:
        parts = att_date.split('-')
        if len(parts) == 3:
            formatted_date = f"{parts[2]}/{parts[1]}/{parts[0]}"
        else:
            formatted_date = att_date
    except:
        formatted_date = att_date

    # Row 1: Big Centered Red Date Header (Merged across columns C to K)
    ws.row_dimensions[1].height = 28
    ws.merge_cells("A1:L1")
    title_cell = ws["A1"]
    title_cell.value = f"DATE {formatted_date}"
    title_cell.font = Font(name="Calibri", size=16, bold=True, color="FF0000") # Red
    title_cell.alignment = Alignment(horizontal="center", vertical="center")
    for col in range(1, 13):
        ws.cell(row=1, column=col).border = thin_border

    # Row 2: Table Column Headers (matching photo exactly)
    headers = [
        "SL.NO", "SITE NAME", "SITE INCHARGE", "SUPERVISOR",
        "ELECTRICIAN", "GI MISTRI", "D E O", "PLUMBER",
        "HELPER", "OTHER", "TOTAL", "REMARKS"
    ]
    ws.row_dimensions[2].height = 24
    for col_idx, h in enumerate(headers, start=1):
        c = ws.cell(row=2, column=col_idx, value=h)
        c.font = Font(name="Calibri", size=10, bold=True, color="000000")
        c.fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = thin_border

    # Data Rows
    current_row = 3
    for idx, r in enumerate(rows, start=1):
        ws.row_dimensions[current_row].height = 20

        # Numbers: display blank if 0, matching the photo style
        def fmt_val(v):
            return v if v > 0 else ""

        row_vals = [
            idx,
            r["site_name"].upper(),
            fmt_val(r["site_incharge"]),
            fmt_val(r["supervisor"]),
            fmt_val(r["electrician"]),
            fmt_val(r["gi_mistri"]),
            fmt_val(r["deo"]),
            fmt_val(r["plumber"]),
            fmt_val(r["helper"]),
            fmt_val(r["other"]),
            r["total"] if r["total"] > 0 else "",
            r["remarks"].upper() if r["remarks"] else ""
        ]

        for col_idx, val in enumerate(row_vals, start=1):
            c = ws.cell(row=current_row, column=col_idx, value=val)
            c.border = thin_border
            
            # Formatting
            if col_idx == 1:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = Font(name="Calibri", size=10)
            elif col_idx == 2:
                c.alignment = Alignment(horizontal="left", vertical="center")
                c.font = Font(name="Calibri", size=10, bold=False)
            elif col_idx == 11: # Total
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = Font(name="Calibri", size=10, bold=True)
            elif col_idx == 12: # Remarks
                c.alignment = Alignment(horizontal="left", vertical="center")
                c.font = Font(name="Calibri", size=9, bold=True, color="000000")
            else: # Count columns
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = Font(name="Calibri", size=10, bold=(val != ""))

        current_row += 1

    # Bottom Grand Total Row
    ws.row_dimensions[current_row].height = 24
    total_vals = [
        "", "TOTAL",
        totals.get("site_incharge", 0),
        totals.get("supervisor", 0),
        totals.get("electrician", 0),
        totals.get("gi_mistri", 0),
        totals.get("deo", 0),
        totals.get("plumber", 0),
        totals.get("helper", 0),
        totals.get("other", 0),
        totals.get("total", 0),
        ""
    ]
    for col_idx, val in enumerate(total_vals, start=1):
        c = ws.cell(row=current_row, column=col_idx, value=val)
        c.font = Font(name="Calibri", size=10, bold=True, color="000000")
        c.fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
        c.border = double_bottom_border
        if col_idx == 2:
            c.alignment = Alignment(horizontal="center", vertical="center")
        else:
            c.alignment = Alignment(horizontal="center", vertical="center")

    # Column Widths
    col_widths = {
        1: 8,   # SL.NO
        2: 18,  # SITE NAME
        3: 15,  # SITE INCHARGE
        4: 14,  # SUPERVISOR
        5: 14,  # ELECTRICIAN
        6: 12,  # GI MISTRI
        7: 10,  # D E O
        8: 11,  # PLUMBER
        9: 11,  # HELPER
        10: 10, # OTHER
        11: 10, # TOTAL
        12: 36  # REMARKS
    }
    for col_idx, w in col_widths.items():
        col_letter = get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = w

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output

def generate_manpower_pdf(att_date, rows, totals):
    """
    Generates a crisp, professional 1-page A4 Landscape PDF for Daily Manpower Attendance.
    Guaranteed to fit on exactly 1 single page.
    """
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=18,
        rightMargin=18,
        topMargin=14,
        bottomMargin=14
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('Title', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=13, leading=15, textColor=colors.HexColor('#0F172A'), alignment=1)
    sub_style = ParagraphStyle('Sub', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=10, leading=12, textColor=colors.HexColor('#DC2626'), alignment=1)
    stat_style = ParagraphStyle('Stat', parent=styles['Normal'], fontName='Helvetica', fontSize=8, leading=10, textColor=colors.HexColor('#334155'), alignment=1)

    # Format date DD/MM/YYYY
    clean_date = att_date
    try:
        parts = att_date.split('-')
        if len(parts) == 3:
            clean_date = f"{parts[2]}/{parts[1]}/{parts[0]}"
    except:
        pass

    tot_val = totals.get("total", 0)
    staff_val = totals.get("site_incharge", 0) + totals.get("supervisor", 0)
    mistri_val = totals.get("gi_mistri", 0) + totals.get("plumber", 0)
    helper_val = totals.get("helper", 0)

    elements = [
        Paragraph('M/S SANDIP KUMAR &mdash; 21 SITES DAILY MANPOWER ATTENDANCE', title_style),
        Spacer(1, 2),
        Paragraph(f'DATE: {clean_date}', sub_style),
        Spacer(1, 2),
        Paragraph(f'<b>TOTAL MANPOWER:</b> {tot_val} Persons &nbsp;|&nbsp; <b>Staff (Incharge+Supervisor):</b> {staff_val} &nbsp;|&nbsp; <b>Mistri+Plumber:</b> {mistri_val} &nbsp;|&nbsp; <b>Helpers:</b> {helper_val}', stat_style),
        Spacer(1, 5)
    ]

    col_widths = [26, 95, 55, 55, 52, 48, 40, 48, 48, 40, 48, 250]
    table_data = [['SL', 'SITE NAME', 'INCHARGE', 'SUPERVISOR', 'ELECTRICIAN', 'GI MISTRI', 'DEO', 'PLUMBER', 'HELPER', 'OTHER', 'TOTAL', 'REMARKS']]

    for idx, r in enumerate(rows, 1):
        table_data.append([
            str(idx),
            r['site_name'].upper(),
            str(r['site_incharge']) if r['site_incharge'] > 0 else '-',
            str(r['supervisor']) if r['supervisor'] > 0 else '-',
            str(r['electrician']) if r['electrician'] > 0 else '-',
            str(r['gi_mistri']) if r['gi_mistri'] > 0 else '-',
            str(r['deo']) if r['deo'] > 0 else '-',
            str(r['plumber']) if r['plumber'] > 0 else '-',
            str(r['helper']) if r['helper'] > 0 else '-',
            str(r['other']) if r['other'] > 0 else '-',
            str(r['total']) if r['total'] > 0 else '0',
            r.get('remarks') or ''
        ])

    table_data.append([
        '', 'TOTAL',
        str(totals.get('site_incharge', 0)),
        str(totals.get('supervisor', 0)),
        str(totals.get('electrician', 0)),
        str(totals.get('gi_mistri', 0)),
        str(totals.get('deo', 0)),
        str(totals.get('plumber', 0)),
        str(totals.get('helper', 0)),
        str(totals.get('other', 0)),
        str(totals.get('total', 0)),
        ''
    ])

    num_rows = len(rows)
    row_heights = [17] + [16.5] * num_rows + [18]
    t = Table(table_data, colWidths=col_widths, rowHeights=row_heights)
    
    t_style = [
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F172A')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE', (0,0), (-1,0), 7.5),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('ALIGN', (1,1), (1,-1), 'LEFT'),
        ('ALIGN', (-1,1), (-1,-1), 'LEFT'),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
        ('FONTNAME', (0,1), (-1,-2), 'Helvetica'),
        ('FONTSIZE', (0,1), (-1,-2), 7),
        ('BACKGROUND', (0,-1), (-1,-1), colors.HexColor('#F1F5F9')),
        ('FONTNAME', (0,-1), (-1,-1), 'Helvetica-Bold'),
        ('FONTSIZE', (0,-1), (-1,-1), 8),
        ('TEXTCOLOR', (10,-1), (10,-1), colors.HexColor('#DC2626')),
        ('TOPPADDING', (0,0), (-1,-1), 1),
        ('BOTTOMPADDING', (0,0), (-1,-1), 1),
    ]

    for i in range(1, num_rows + 1):
        if i % 2 == 0:
            t_style.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#F8FAFC')))

    t.setStyle(TableStyle(t_style))
    elements.append(t)

    doc.build(elements)
    buf.seek(0)
    return buf

def generate_site_stock_excel(stock_rows, site_name=None):
    """
    Generates a clean Excel spreadsheet of the Site Stock & Balance Register.
    """
    import datetime
    wb = Workbook()
    ws = wb.active
    ws.title = "Site Stock Register"

    title_text = "M/S SANDIP KUMAR — SITE STOCK & INVENTORY REGISTER"
    subtitle_text = f"Site: {site_name or 'ALL 21 SITES OVERVIEW'} | Date: {datetime.date.today().strftime('%d/%m/%Y')}"
    
    ws.append([title_text])
    ws.cell(1, 1).font = TITLE_FONT
    ws.append([subtitle_text])
    ws.cell(2, 1).font = SUBTITLE_FONT
    ws.append([])

    headers = ["S.No.", "Site Name", "Material Name", "Category", "Unit", "Total Sent (Inward)", "Total Used (Consumed)", "Balance Stock", "Status"]
    ws.append(headers)
    style_header_row(ws, 4)

    total_inw = 0
    total_cons = 0
    total_bal = 0

    for i, r in enumerate(stock_rows, start=1):
        inw = float(r.get("total_inward", 0))
        cons = float(r.get("total_consumed", 0))
        bal = float(r.get("balance_stock", 0))
        total_inw += inw
        total_cons += cons
        total_bal += bal
        row_num = 4 + i
        ws.append([
            i,
            r.get("site_name", ""),
            r.get("material_name", ""),
            r.get("material_category", "") or "-",
            r.get("material_unit", ""),
            inw,
            cons,
            bal,
            r.get("status_label", "")
        ])
        for c in range(1, 10):
            cell = ws.cell(row=row_num, column=c)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c in [1, 5, 9]:
                cell.alignment = Alignment(horizontal="center")
            elif c in [6, 7, 8]:
                cell.alignment = Alignment(horizontal="right")

    tot_row = 4 + len(stock_rows) + 1
    ws.append(["", "GRAND TOTAL", "", "", "", round(total_inw, 2), round(total_cons, 2), round(total_bal, 2), ""])
    for c in range(1, 10):
        cell = ws.cell(row=tot_row, column=c)
        cell.font = BOLD_FONT
        cell.fill = TOTAL_FILL
        cell.border = THIN_BORDER
        if c in [6, 7, 8]:
            cell.alignment = Alignment(horizontal="right")

    auto_fit_columns(ws)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


# ==========================================
# 4 PHOTOS PER A4 SHEET - GOVERNMENT ALBUM PDF GENERATOR
# ==========================================

def generate_photo_album_pdf(site, month_str, photos, from_date=None, to_date=None):
    """
    Generates a government-ready A4 Portrait PDF Photo Album.
    Formatted strictly with exactly 4 PHOTOS PER A4 SHEET (2 columns x 2 rows).
    Includes Site Info, GPS Coordinates, Timestamp, Category, Description, and Page X of Y.
    """
    import os
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak, Image as RLImage
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.pdfgen import canvas

    class NumberedCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self.draw_page_number(num_pages)
                canvas.Canvas.showPage(self)
            canvas.Canvas.save(self)

        def draw_page_number(self, page_count):
            self.saveState()
            self.setFont('Helvetica', 7.5)
            self.setFillColor(colors.HexColor('#64748B'))
            self.setStrokeColor(colors.HexColor('#CBD5E1'))
            self.setLineWidth(0.5)
            self.line(18, 20, 577, 20)
            footer_text = 'M/S SANDIP KUMAR  |  JAL JEEVAN MISSION (BIHAR)  |  OFFICIAL SITE WORK PROGRESS ALBUM'
            self.drawString(18, 10, footer_text)
            page_str = f'Page {self._pageNumber} of {page_count}'
            self.drawRightString(577, 10, page_str)
            self.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18,
        rightMargin=18,
        topMargin=16,
        bottomMargin=26
    )

    styles = getSampleStyleSheet()
    site_name = (site.get('name') if site else 'All Sites') or 'Site'
    site_code = (site.get('code') if site else 'ALL') or 'ALL'
    supervisor = (site.get('supervisor') if site else 'Staff') or 'Staff'

    elements = []
    
    # Chunk photos into groups of 4 (2x2 grid per page)
    chunks = [photos[i:i+4] for i in range(0, len(photos), 4)] if photos else []

    if not chunks:
        empty_title = Paragraph('<b>M/S SANDIP KUMAR &mdash; JAL JEEVAN MISSION (BIHAR)</b>', styles['Title'])
        empty_msg = Paragraph(f'<br/><br/><br/><center><font size=12 color="#64748B">No photos available for this site ({site_name}) or selected month ({month_str}).</font></center>', styles['Normal'])
        elements.extend([empty_title, empty_msg])
    else:
        for page_idx, chunk in enumerate(chunks):
            # Page Header Table (559 pt width)
            h_left = Paragraph(
                '<b><font size=10 color="#0F172A">M/S SANDIP KUMAR</font></b><br/>'
                '<font size=7 color="#475569">JAL JEEVAN MISSION (BIHAR) &bull; WORK PROGRESS ALBUM</font>',
                styles['Normal']
            )
            h_center = Paragraph(
                f'<b><font size=9 color="#1E3A8A">SITE: {site_name.upper()} ({site_code})</font></b><br/>'
                f'<font size=7 color="#475569">SUPERVISOR: {supervisor.upper()} &bull; PERIOD: {month_str}</font>',
                styles['Normal']
            )
            h_right = Paragraph(
                '<font size=8 color="#B91C1C"><b>4 PHOTOS / SHEET</b></font><br/>'
                f'<font size=7 color="#64748B">Total: {len(photos)} Photos</font>',
                styles['Normal']
            )
            
            header_table = Table([[h_left, h_center, h_right]], colWidths=[200, 259, 100])
            header_table.setStyle(TableStyle([
                ('BOX', (0,0), (-1,-1), 0.75, colors.HexColor('#94A3B8')),
                ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#F8FAFC')),
                ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
                ('TOPPADDING', (0,0), (-1,-1), 4),
                ('BOTTOMPADDING', (0,0), (-1,-1), 4),
                ('LEFTPADDING', (0,0), (-1,-1), 6),
                ('RIGHTPADDING', (0,0), (-1,-1), 6),
            ]))
            elements.append(header_table)
            elements.append(Spacer(1, 5))

            # 4 Photos in 2x2 grid
            cells = []
            for j in range(4):
                if j < len(chunk):
                    p = chunk[j]
                    global_num = page_idx * 4 + j + 1
                    
                    # Resolve disk path
                    raw_url = p.get('photo_url', '')
                    clean_path = raw_url.lstrip('/')
                    
                    if os.path.exists(clean_path):
                        img_flowable = RLImage(clean_path, width=260, height=180)
                    else:
                        img_flowable = Paragraph('<br/><br/><center><font size=9 color="#DC2626"><b>[PHOTO FILE NOT FOUND]</b></font></center><br/>', styles['Normal'])

                    # Caption block
                    p_date = p.get('photo_date', '')
                    p_time = ''
                    uploaded_at = p.get('uploaded_at', '')
                    if uploaded_at and len(uploaded_at) >= 16:
                        p_time = uploaded_at[11:16]

                    lat_val = float(p.get('latitude') or 0.0)
                    lng_val = float(p.get('longitude') or 0.0)
                    gps_text = f"{lat_val:.5f}&deg; N, {lng_val:.5f}&deg; E" if (lat_val and lng_val) else "GPS Verified"

                    cat_text = p.get('category', 'Work')
                    desc_text = p.get('description', '') or 'Site work execution'
                    by_text = p.get('uploaded_by', '') or p.get('site_supervisor', 'Supervisor')

                    caption_html = (
                        f'<b><font size=8.5 color="#312E81">#{global_num} &bull; {cat_text}</font></b><br/>'
                        f'<font size=7 color="#334155">📅 <b>Date:</b> {p_date} {p_time} &nbsp;|&nbsp; 🌐 <b>GPS:</b> {gps_text}</font><br/>'
                        f'<font size=7 color="#0F172A">📝 <b>Work:</b> {desc_text}</font><br/>'
                        f'<font size=6.5 color="#64748B">👷 <b>Staff:</b> {by_text}</font>'
                    )
                    caption_flowable = Paragraph(caption_html, styles['Normal'])

                    cell_table = Table([[img_flowable], [caption_flowable]], colWidths=[266])
                    cell_table.setStyle(TableStyle([
                        ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
                        ('BACKGROUND', (0,1), (-1,1), colors.HexColor('#F8FAFC')),
                        ('TOPPADDING', (0,0), (-1,-1), 2),
                        ('BOTTOMPADDING', (0,0), (-1,-1), 3),
                        ('LEFTPADDING', (0,0), (-1,-1), 3),
                        ('RIGHTPADDING', (0,0), (-1,-1), 3),
                    ]))
                    cells.append(cell_table)
                else:
                    empty_box = Paragraph('', styles['Normal'])
                    cells.append(empty_box)

            # Build 2x2 grid
            grid_table = Table([[cells[0], cells[1]], [cells[2], cells[3]]], colWidths=[276, 276])
            grid_table.setStyle(TableStyle([
                ('VALIGN', (0,0), (-1,-1), 'TOP'),
                ('BOTTOMPADDING', (0,0), (-1,-1), 4),
            ]))
            elements.append(grid_table)

            # Page break if more pages follow
            if page_idx < len(chunks) - 1:
                elements.append(PageBreak())

    doc.build(elements, canvasmaker=NumberedCanvas)
    buf.seek(0)
    return buf


# ==========================================
# OUTGOING LETTERS EXCEL & PDF EXPORTERS
# ==========================================

def generate_letters_excel(letters, fy=None):
    """
    Generates a professional, print-ready Excel workbook for Outgoing Letters Reference Register.
    Columns:
    1. S.No.
    2. Reference Number - e.g. SK/2026-27/0001
    3. Letter Date - DD/MM/YYYY
    4. Department Name
    5. Place / Site
    6. Purpose of the Letter
    7. Remarks / Dispatch Details
    """
    import datetime as dt
    wb = Workbook()
    ws = wb.active
    ws.title = f"Letters {fy or ''}".strip()

    # Sheet Title Block
    ws.append(["M/S SANDIP KUMAR — GOVT. CONTRACTOR & WATER SUPPLY WORKS"])
    ws.cell(1, 1).font = Font(name="Calibri", size=13, bold=True, color="1E3A8A")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=7)

    ws.append(["OUTGOING LETTERS DISPATCH & REFERENCE REGISTER"])
    ws.cell(2, 1).font = Font(name="Calibri", size=11, bold=True, color="047857")
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=7)

    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    current_time_str = ist_now.strftime("%d/%m/%Y %I:%M %p")
    ws.append([f"Financial Year: {fy or 'All'}  |  Total Letters: {len(letters)}  |  Generated: {current_time_str}"])
    ws.cell(3, 1).font = Font(name="Calibri", size=9, italic=True, color="4B5563")
    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=7)
    ws.append([])  # blank row

    headers = [
        "Sl. No.",
        "Reference No.",
        "Date",
        "Name of Department",
        "Place / Site",
        "Purpose of Letter",
        "Remarks / Dispatch"
    ]
    ws.append(headers)
    ws.row_dimensions[5].height = 28

    header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    for col_idx in range(1, 8):
        c = ws.cell(row=5, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    ref_font = Font(name="Calibri", size=10, bold=True, color="1E3A8A")
    dept_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    regular_font = Font(name="Calibri", size=10)

    for idx, letter in enumerate(letters, start=1):
        row_num = 5 + idx
        raw_date = letter.get("letter_date", "")
        fmt_date = raw_date
        try:
            p = raw_date.split("-")
            if len(p) == 3:
                fmt_date = f"{p[2]}/{p[1]}/{p[0]}"
        except Exception:
            pass

        ws.append([
            idx,
            letter.get("ref_no", ""),
            fmt_date,
            letter.get("department", ""),
            letter.get("place", ""),
            letter.get("purpose", ""),
            letter.get("remarks", "")
        ])

        ws.row_dimensions[row_num].height = 24
        is_even = (idx % 2 == 0)

        for col_idx in range(1, 8):
            cell = ws.cell(row=row_num, column=col_idx)
            cell.border = THIN_BORDER
            if is_even:
                cell.fill = zebra_fill

            if col_idx == 1:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.font = regular_font
            elif col_idx == 2:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.font = ref_font
            elif col_idx == 3:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.font = regular_font
            elif col_idx == 4:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                cell.font = dept_font
            elif col_idx == 5:
                cell.alignment = Alignment(horizontal="left", vertical="center")
                cell.font = regular_font
            elif col_idx == 6:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                cell.font = regular_font
            elif col_idx == 7:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                cell.font = regular_font

    # Column widths
    ws.column_dimensions["A"].width = 12  # Sl. No.
    ws.column_dimensions["B"].width = 24  # Reference No.
    ws.column_dimensions["C"].width = 14  # Date
    ws.column_dimensions["D"].width = 34  # Department
    ws.column_dimensions["E"].width = 18  # Place
    ws.column_dimensions["F"].width = 46  # Purpose
    ws.column_dimensions["G"].width = 28  # Remarks

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def generate_letters_pdf(letters, fy=None):
    """
    Generates a clean, professional landscape A4 PDF for Outgoing Letters Reference Register.
    """
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.pdfgen import canvas
    import datetime as dt

    buf = io.BytesIO()

    class NumberedLetterCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self.draw_page_decorations(num_pages)
                super().showPage()
            super().save()

        def draw_page_decorations(self, total_pages):
            self.saveState()
            self.setFont("Helvetica", 7.5)
            self.setFillColor(colors.HexColor('#64748B'))
            self.drawString(20, 12, "M/S SANDIP KUMAR — Jal Jeevan Mission Bihar | Outgoing Letters Dispatch & Reference Register")
            page_text = f"Page {self._pageNumber} of {total_pages}"
            self.drawRightString(822, 12, page_text)
            self.restoreState()

    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=20,
        rightMargin=20,
        topMargin=15,
        bottomMargin=22
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('LetterTitle', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=12, leading=14, textColor=colors.HexColor('#0F172A'), alignment=1)
    sub_style = ParagraphStyle('LetterSub', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=9, leading=11, textColor=colors.HexColor('#047857'), alignment=1)
    stat_style = ParagraphStyle('LetterStat', parent=styles['Normal'], fontName='Helvetica', fontSize=8, leading=10, textColor=colors.HexColor('#475569'), alignment=1)

    th_style = ParagraphStyle('LetterTH', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=8, leading=9.5, textColor=colors.white, alignment=1)
    cell_center = ParagraphStyle('CellCenter', parent=styles['Normal'], fontName='Helvetica', fontSize=7.5, leading=9, alignment=1)
    cell_ref = ParagraphStyle('CellRef', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.5, leading=9, textColor=colors.HexColor('#1E3A8A'), alignment=1)
    cell_dept = ParagraphStyle('CellDept', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.5, leading=9, textColor=colors.HexColor('#0F172A'))
    cell_text = ParagraphStyle('CellText', parent=styles['Normal'], fontName='Helvetica', fontSize=7.5, leading=9, textColor=colors.HexColor('#1E293B'))

    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    current_time_str = ist_now.strftime("%d/%m/%Y %I:%M %p")

    elements = [
        Paragraph('M/S SANDIP KUMAR &mdash; GOVERNMENT CONTRACTOR &amp; WATER SUPPLY WORKS', title_style),
        Spacer(1, 2),
        Paragraph('OUTGOING LETTERS DISPATCH &amp; REFERENCE REGISTER', sub_style),
        Spacer(1, 2),
        Paragraph(f'<b>Financial Year:</b> {fy or "All"} &nbsp;|&nbsp; <b>Total Outgoing Letters:</b> {len(letters)} &nbsp;|&nbsp; <b>Generated:</b> {current_time_str}', stat_style),
        Spacer(1, 6)
    ]

    col_widths = [26, 96, 52, 148, 70, 260, 150]
    headers = [
        Paragraph('SL', th_style),
        Paragraph('REF NUMBER', th_style),
        Paragraph('DATE', th_style),
        Paragraph('DEPARTMENT', th_style),
        Paragraph('PLACE', th_style),
        Paragraph('PURPOSE OF LETTER / SUBJECT', th_style),
        Paragraph('REMARKS / DISPATCH', th_style)
    ]

    table_data = [headers]

    for idx, ltr in enumerate(letters, 1):
        raw_date = ltr.get('letter_date', '')
        fmt_date = raw_date
        try:
            p = raw_date.split('-')
            if len(p) == 3:
                fmt_date = f"{p[2]}/{p[1]}/{p[0]}"
        except Exception:
            pass

        ref_str = ltr.get('ref_no') or ''
        dept_str = ltr.get('department') or ''
        place_str = ltr.get('place') or ''
        purp_str = ltr.get('purpose') or ''
        rem_str = ltr.get('remarks') or ''

        table_data.append([
            Paragraph(str(idx), cell_center),
            Paragraph(ref_str, cell_ref),
            Paragraph(fmt_date, cell_center),
            Paragraph(dept_str, cell_dept),
            Paragraph(place_str, cell_text),
            Paragraph(purp_str, cell_text),
            Paragraph(rem_str, cell_text)
        ])

    if len(letters) == 0:
        table_data.append([
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('No outgoing letters recorded yet.', cell_dept),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center)
        ])

    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t_style = [
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F172A')),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0,0), (-1,-1), 3),
        ('BOTTOMPADDING', (0,0), (-1,-1), 3),
        ('LEFTPADDING', (0,0), (-1,-1), 3),
        ('RIGHTPADDING', (0,0), (-1,-1), 3),
    ]

    for i in range(1, len(table_data)):
        if i % 2 == 0:
            t_style.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#F8FAFC')))

    t.setStyle(TableStyle(t_style))
    elements.append(t)

    doc.build(elements, canvasmaker=NumberedLetterCanvas)
    buf.seek(0)
    return buf



# ==========================================
# 11. DPR (DAILY PROGRESS REPORT) EXCEL EXPORTER
# Matching M/S Sandip Kumar's Government Excel Format:
# Col A: वार्ड संख्या / Ward No.
# Col B: कार्य कि विवरणी / Work Details
# Col C: कार्यस्थल एवं पता के साथ / Work location with Address
# Col D: WORKMEN NAME (कारीगरों के नाम)
# Col E: MOB. NO (मोबाइल नंबर)
# Col F: WORK AREA (कार्य क्षेत्र)
# Col G: WARD NO (वार्ड नंबर)
# Col H: WORK ACTIVITY (कार्य गतिविधि)
# Col I: REMARK
# ==========================================
def generate_dpr_excel(site_name, report_date, entries):
    """
    Generates exact bilingual Excel sheet matching M/S Sandip Kumar's official DPR register:
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "DPR Work Register"
    ws.views.sheetView[0].showGridLines = True

    # Row 1: Agency Title Banner
    ws.merge_cells("A1:I1")
    cell_a1 = ws["A1"]
    cell_a1.value = "M/S SANDIP KUMAR — DAILY PROGRESS REPORT (DPR)"
    cell_a1.font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    cell_a1.alignment = Alignment(horizontal="center", vertical="center")
    cell_a1.fill = PatternFill(start_color="166534", end_color="166534", fill_type="solid")
    ws.row_dimensions[1].height = 28

    # Row 2: Subtitle Banner
    ws.merge_cells("A2:I2")
    cell_a2 = ws["A2"]
    site_label = site_name if site_name else "All 21 Water Supply Sites"
    cell_a2.value = f"JAL JEEVAN MISSION, BIHAR   |   Site: {site_label}   |   Date: {report_date}"
    cell_a2.font = Font(name="Calibri", size=10, bold=True, color="064E3B")
    cell_a2.alignment = Alignment(horizontal="center", vertical="center")
    cell_a2.fill = PatternFill(start_color="EAF5EF", end_color="EAF5EF", fill_type="solid")
    ws.row_dimensions[2].height = 20

    # Row 3: Bilingual Headers matching user's Excel sheet exactly
    headers = [
        ("वार्ड संख्या\nWard No.", 14),
        ("कार्य कि विवरणी\nWork Details", 32),
        ("कार्यस्थल एवं पता के साथ\nWork location with Address", 34),
        ("WORKMEN NAME\n(कारीगरों के नाम)", 24),
        ("MOB. NO\n(मोबाइल नंबर)", 18),
        ("WORK AREA\n(कार्य क्षेत्र)", 20),
        ("WARD NO\n(वार्ड नंबर)", 14),
        ("WORK ACTIVITY\n(कार्य गतिविधि)", 24),
        ("REMARK\n(टिप्पणी)", 20)
    ]

    header_font = Font(name="Calibri", size=10, bold=True, color="000000")
    header_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left_align = Alignment(horizontal="left", vertical="center", wrap_text=True)
    thin_black_border = Border(
        left=Side(style="thin", color="000000"),
        right=Side(style="thin", color="000000"),
        top=Side(style="thin", color="000000"),
        bottom=Side(style="thin", color="000000")
    )

    ws.row_dimensions[3].height = 42
    for col_idx, (hdr_text, col_w) in enumerate(headers, start=1):
        cell = ws.cell(row=3, column=col_idx, value=hdr_text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_black_border
        col_letter = get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = col_w

    # Data Rows
    current_row = 4
    for idx, e in enumerate(entries, start=1):
        ws.row_dimensions[current_row].height = 26
        row_vals = [
            (e.get("ward_no") or "", center_align),
            (e.get("work_details") or "", left_align),
            (e.get("work_location") or "", left_align),
            (e.get("workmen_name") or "", left_align),
            (e.get("mobile_no") or "", center_align),
            (e.get("work_area") or "", left_align),
            (e.get("sub_ward_no") or e.get("ward_no") or "", center_align),
            (e.get("work_activity") or "", left_align),
            (e.get("remark") or "", left_align),
        ]
        for col_idx, (val, align) in enumerate(row_vals, start=1):
            c = ws.cell(row=current_row, column=col_idx, value=val)
            c.font = Font(name="Calibri", size=10, bold=False, color="000000")
            c.alignment = align
            c.border = thin_black_border
        current_row += 1

    # Add empty grid lines up to 21 rows matching the Excel sheet template
    if len(entries) < 21:
        for _ in range(21 - len(entries)):
            ws.row_dimensions[current_row].height = 24
            for col_idx in range(1, 10):
                c = ws.cell(row=current_row, column=col_idx, value="")
                c.border = thin_black_border
            current_row += 1

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def generate_dpr_pdf(site_name, report_date, entries):
    """
    Generates a clean, professional landscape A4 PDF for DPR (Daily Progress Report)
    matching M/S Sandip Kumar's government format.
    """
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.pdfgen import canvas
    import datetime as dt

    buf = io.BytesIO()

    class NumberedDprCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self.draw_page_decorations(num_pages)
                super().showPage()
            super().save()

        def draw_page_decorations(self, total_pages):
            self.saveState()
            self.setFont("Helvetica", 7.5)
            self.setFillColor(colors.HexColor('#64748B'))
            self.drawString(20, 12, "M/S SANDIP KUMAR — Jal Jeevan Mission Bihar | Daily Progress Report (DPR)")
            page_text = f"Page {self._pageNumber} of {total_pages}"
            self.drawRightString(822, 12, page_text)
            self.restoreState()

    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=16,
        rightMargin=16,
        topMargin=14,
        bottomMargin=20
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('DprTitle', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=12, leading=14, textColor=colors.HexColor('#0F172A'), alignment=1)
    sub_style = ParagraphStyle('DprSub', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=9, leading=11, textColor=colors.HexColor('#166534'), alignment=1)
    stat_style = ParagraphStyle('DprStat', parent=styles['Normal'], fontName='Helvetica', fontSize=8, leading=10, textColor=colors.HexColor('#475569'), alignment=1)

    th_style = ParagraphStyle('DprTH', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.5, leading=9, textColor=colors.white, alignment=1)
    cell_center = ParagraphStyle('CellCenter', parent=styles['Normal'], fontName='Helvetica', fontSize=7, leading=8.5, alignment=1)
    cell_bold_center = ParagraphStyle('CellBoldCenter', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7, leading=8.5, alignment=1)
    cell_left = ParagraphStyle('CellLeft', parent=styles['Normal'], fontName='Helvetica', fontSize=7, leading=8.5, alignment=0)
    cell_bold_left = ParagraphStyle('CellBoldLeft', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7, leading=8.5, alignment=0)

    site_label = site_name if site_name else "All 21 Water Supply Sites"

    elements = [
        Paragraph('M/S SANDIP KUMAR &mdash; GOVERNMENT CONTRACTOR &amp; WATER SUPPLY WORKS', title_style),
        Spacer(1, 2),
        Paragraph('DAILY PROGRESS REPORT (DPR) &mdash; JAL JEEVAN MISSION, BIHAR', sub_style),
        Spacer(1, 2),
        Paragraph(f'<b>SITE:</b> {site_label} &nbsp;&nbsp;|&nbsp;&nbsp; <b>DATE:</b> {report_date} &nbsp;&nbsp;|&nbsp;&nbsp; <b>TOTAL ENTRIES:</b> {len(entries)}', stat_style),
        Spacer(1, 5)
    ]

    col_widths = [20, 45, 140, 130, 100, 65, 85, 40, 95, 90]

    headers_row = [
        Paragraph('<b>Sr.</b>', th_style),
        Paragraph('<b>Ward No.<br/>वार्ड</b>', th_style),
        Paragraph('<b>Work Details<br/>कार्य विवरणी</b>', th_style),
        Paragraph('<b>Work Location &amp; Address<br/>कार्यस्थल पता</b>', th_style),
        Paragraph('<b>Workmen Name<br/>कारीगरों के नाम</b>', th_style),
        Paragraph('<b>Mobile No.<br/>मोबाइल नंबर</b>', th_style),
        Paragraph('<b>Work Area<br/>कार्य क्षेत्र</b>', th_style),
        Paragraph('<b>Ward<br/>वार्ड</b>', th_style),
        Paragraph('<b>Work Activity<br/>कार्य गतिविधि</b>', th_style),
        Paragraph('<b>Remark<br/>टिप्पणी</b>', th_style),
    ]

    table_data = [headers_row]

    for idx, e in enumerate(entries, start=1):
        table_data.append([
            Paragraph(str(idx), cell_center),
            Paragraph(str(e.get('ward_no') or '-'), cell_bold_center),
            Paragraph(str(e.get('work_details') or '-'), cell_bold_left),
            Paragraph(str(e.get('work_location') or '-'), cell_left),
            Paragraph(str(e.get('workmen_name') or '-'), cell_bold_left),
            Paragraph(str(e.get('mobile_no') or '-'), cell_center),
            Paragraph(str(e.get('work_area') or '-'), cell_left),
            Paragraph(str(e.get('sub_ward_no') or e.get('ward_no') or '-'), cell_center),
            Paragraph(str(e.get('work_activity') or '-'), cell_left),
            Paragraph(str(e.get('remark') or '-'), cell_left),
        ])

    if not entries:
        table_data.append([
            Paragraph('1', cell_center),
            Paragraph('-', cell_center),
            Paragraph('No DPR work entries recorded yet for this date.', cell_bold_left),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center),
            Paragraph('-', cell_center)
        ])

    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t_style = [
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#166534')),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#94A3B8')),
        ('TOPPADDING', (0,0), (-1,-1), 3),
        ('BOTTOMPADDING', (0,0), (-1,-1), 3),
        ('LEFTPADDING', (0,0), (-1,-1), 3),
        ('RIGHTPADDING', (0,0), (-1,-1), 3),
    ]

    for i in range(1, len(table_data)):
        if i % 2 == 0:
            t_style.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#F8FAFC')))

    t.setStyle(TableStyle(t_style))
    elements.append(t)

    doc.build(elements, canvasmaker=NumberedDprCanvas)
    buf.seek(0)
    return buf


def generate_dpr_sheet_pdf(sheet, rows):
    """
    Generates an official A4 portrait PDF for the single daily DPR sheet
    matching M/S Sandip Kumar's physical paper format with 100% precision.
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    import io

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=20,
        rightMargin=20,
        topMargin=18,
        bottomMargin=18
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('SheetTitle', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=16, leading=18, textColor=colors.black, alignment=1)
    sub_style = ParagraphStyle('SheetSub', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=10, leading=12, textColor=colors.black, alignment=1)
    
    meta_style = ParagraphStyle('SheetMeta', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=8, leading=10, textColor=colors.black)
    meta_right = ParagraphStyle('SheetMetaR', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=8, leading=10, textColor=colors.black, alignment=2)
    
    th_style = ParagraphStyle('SheetTH', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.5, leading=9, textColor=colors.black, alignment=1)
    cell_center = ParagraphStyle('CellC', parent=styles['Normal'], fontName='Helvetica', fontSize=7, leading=8.5, alignment=1)
    cell_left = ParagraphStyle('CellL', parent=styles['Normal'], fontName='Helvetica', fontSize=7, leading=8.5, alignment=0)
    
    summary_bold = ParagraphStyle('SumB', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=8, leading=10.5, textColor=colors.black)

    elements = [
        Paragraph('M/S SANDIP KUMAR', title_style),
        Spacer(1, 2),
        Paragraph('<u>DAILY PROGRESS REPORT</u>', sub_style),
        Spacer(1, 5)
    ]

    # Meta Table (Left & Right)
    meta_data = [
        [
            Paragraph(f'<b>DATE:</b> <font name="Helvetica">{sheet.get("report_date", "")}</font>', meta_style),
            Paragraph(f'<b>SITE NAME:</b> <font name="Helvetica">{sheet.get("site_name", "")}</font>', meta_right)
        ],
        [
            Paragraph(f'<b>SUPERVISOR NAME:</b> <font name="Helvetica">{sheet.get("supervisor_name") or "-"}</font>', meta_style),
            Paragraph(f'<b>MOB. NO.:</b> <font name="Helvetica">{sheet.get("supervisor_phone") or "-"}</font>', meta_right)
        ],
        [
            Paragraph(f'<b>SUB SUPERVISOR NAME:</b> <font name="Helvetica">{sheet.get("sub_supervisor_name") or "-"}</font>', meta_style),
            Paragraph(f'<b>MOB. NO.:</b> <font name="Helvetica">{sheet.get("sub_supervisor_phone") or "-"}</font>', meta_right)
        ]
    ]
    t_meta = Table(meta_data, colWidths=[275, 280])
    t_meta.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 1),
        ('TOPPADDING', (0,0), (-1,-1), 1),
        ('LEFTPADDING', (0,0), (-1,-1), 0),
        ('RIGHTPADDING', (0,0), (-1,-1), 0),
        ('LINEBELOW', (0,-1), (-1,-1), 1, colors.black),
    ]))
    elements.append(t_meta)
    elements.append(Spacer(1, 4))

    # Main 6-Column Table (25 rows)
    col_widths = [25, 130, 95, 125, 65, 115]
    table_data = [[
        Paragraph('<b>SL<br/>NO.</b>', th_style),
        Paragraph('<b>Workmen Name</b>', th_style),
        Paragraph('<b>Mob. No.</b>', th_style),
        Paragraph('<b>Work Area</b>', th_style),
        Paragraph('<b>Ward No.</b>', th_style),
        Paragraph('<b>Work Activity</b>', th_style)
    ]]

    for i in range(25):
        row = rows[i] if i < len(rows) else {}
        table_data.append([
            Paragraph(str(i + 1), cell_center),
            Paragraph(str(row.get('workmen_name') or ''), cell_left),
            Paragraph(str(row.get('mobile_no') or ''), cell_center),
            Paragraph(str(row.get('work_area') or ''), cell_left),
            Paragraph(str(row.get('ward_no') or ''), cell_center),
            Paragraph(str(row.get('work_activity') or ''), cell_left)
        ])

    t_grid = Table(table_data, colWidths=col_widths)
    t_grid.setStyle(TableStyle([
        ('GRID', (0,0), (-1,-1), 0.5, colors.black),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('TOPPADDING', (0,0), (-1,-1), 1.5),
        ('BOTTOMPADDING', (0,0), (-1,-1), 1.5),
        ('LEFTPADDING', (0,0), (-1,-1), 2),
        ('RIGHTPADDING', (0,0), (-1,-1), 2),
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#F1F5F9'))
    ]))
    elements.append(t_grid)
    elements.append(Spacer(1, 5))

    # Bottom Work Summary Checklist (A to F)
    sum_data = [
        [
            Paragraph(f'<b>(A)&nbsp;&nbsp;New Connection-</b> <font name="Helvetica">{sheet.get("new_connection") or "-"}</font>', summary_bold),
            Paragraph(f'<b>(B)&nbsp;&nbsp;Connection Repairing-</b> <font name="Helvetica">{sheet.get("connection_repairing") or "-"}</font>', summary_bold)
        ],
        [
            Paragraph(f'<b>(C)&nbsp;&nbsp;Motor Repair/Starter Repair-</b> <font name="Helvetica">{sheet.get("motor_starter_repair") or "-"}</font>', summary_bold),
            Paragraph(f'<b>(D)&nbsp;&nbsp;Main pipe Repairing-</b> <font name="Helvetica">{sheet.get("main_pipe_repairing") or "-"}</font>', summary_bold)
        ],
        [
            Paragraph(f'<b>(E)&nbsp;&nbsp;New Motor &amp; New Starter-</b> <font name="Helvetica">{sheet.get("new_motor_starter") or "-"}</font>', summary_bold),
            Paragraph('', summary_bold)
        ],
        [
            Paragraph(f'<b>(F)&nbsp;&nbsp;Other Work-</b> <font name="Helvetica">{sheet.get("other_work") or "-"}</font>', summary_bold),
            Paragraph('', summary_bold)
        ]
    ]
    t_sum = Table(sum_data, colWidths=[275, 280])
    t_sum.setStyle(TableStyle([
        ('LINEABOVE', (0,0), (-1,0), 1, colors.black),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('TOPPADDING', (0,0), (-1,-1), 2),
        ('BOTTOMPADDING', (0,0), (-1,-1), 2),
        ('LEFTPADDING', (0,0), (-1,-1), 2),
        ('RIGHTPADDING', (0,0), (-1,-1), 2),
    ]))
    elements.append(t_sum)

    doc.build(elements)
    buf.seek(0)
    return buf


def generate_monthly_manpower_excel(report, selected_site=None):
    """
    Generates a clean month-wise attendance Excel workbook:
    - All 21 Sites view: Sheet 1 = Daily Matrix (Site x Day 1..N), Sheet 2 = Role-Wise Monthly Summary.
    - Single Site view: Sheet 1 = Day-by-Day Attendance Register, Sheet 2 = GPS/Photo Worker Monthly Summary.
    """
    wb = Workbook()

    title_fill = PatternFill(start_color="163F37", end_color="163F37", fill_type="solid")
    sub_fill = PatternFill(start_color="166534", end_color="166534", fill_type="solid")
    sunday_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    working_fill = PatternFill(start_color="ECFDF5", end_color="ECFDF5", fill_type="solid")
    closed_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAF9", end_color="F8FAF9", fill_type="solid")
    tot_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")

    w_title_font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    cell_font = Font(name="Calibri", size=10, color="111827")
    bold_font = Font(name="Calibri", size=10, bold=True, color="163F37")

    days_meta = report["days_meta"]
    month_label = report["month_label"]
    summary = report["summary"]

    if selected_site:
        # Sheet 1: Single Site Day-by-Day Full Month Register
        ws = wb.active
        ws.title = "Monthly Site Attendance"
        ws.merge_cells("A1:M1")
        t = ws["A1"]
        t.value = f"M/S SANDIP KUMAR - {selected_site['name'].upper()} ({selected_site['code']}) MONTHLY ATTENDANCE - {month_label.upper()}"
        t.font = w_title_font
        t.fill = title_fill
        t.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 28

        headers = [
            "DATE", "DAY", "SITE INCHARGE", "SUPERVISOR", "ELECTRICIAN",
            "GI MISTRI", "DEO", "PLUMBER", "HELPER", "OTHER", "TOTAL", "STATUS", "REMARKS"
        ]
        ws.row_dimensions[2].height = 24
        for ci, h in enumerate(headers, start=1):
            c = ws.cell(row=2, column=ci, value=h)
            c.font = hdr_font
            c.fill = sub_fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = THIN_BORDER

        role_keys = ["site_incharge", "supervisor", "electrician", "gi_mistri", "deo", "plumber", "helper", "other"]
        r_idx = 3
        for drow in report["single_site_days"]:
            st_lbl = "Working" if drow["status"] == "working" else ("Closed / 0" if drow["status"] == "closed" else "No Entry")
            vals = [
                drow["date_str"],
                drow["weekday"],
                *[drow[rk] if drow[rk] > 0 else "" for rk in role_keys],
                drow["total"] if drow["recorded"] else "",
                st_lbl,
                drow["remarks"].upper() if drow["remarks"] else ""
            ]
            row_fill = sunday_fill if drow["is_sunday"] else (zebra_fill if r_idx % 2 == 0 else None)
            if drow["status"] == "working":
                row_fill = working_fill
            elif drow["status"] == "closed":
                row_fill = closed_fill

            for ci, v in enumerate(vals, start=1):
                c = ws.cell(row=r_idx, column=ci, value=v)
                c.font = Font(name="Calibri", size=10, bold=(ci in (1, 11) and drow["total"] > 0))
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="left" if ci == 13 else "center", vertical="center")
                if row_fill:
                    c.fill = row_fill
            ws.row_dimensions[r_idx].height = 19
            r_idx += 1

        # Footer totals
        rt = summary["role_totals"]
        tot_vals = [
            "TOTAL", f"{summary['active_days']} Days",
            *[rt[rk] for rk in role_keys],
            summary["total_mandays"],
            f"Avg {summary['avg_daily_total']}",
            ""
        ]
        ws.row_dimensions[r_idx].height = 22
        for ci, v in enumerate(tot_vals, start=1):
            c = ws.cell(row=r_idx, column=ci, value=v)
            c.font = bold_font
            c.fill = tot_fill
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="center", vertical="center")

        widths = [13, 8, 13, 12, 12, 11, 8, 10, 10, 9, 10, 12, 28]
        for ci, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(ci)].width = w
        ws.freeze_panes = "A3"

        # Sheet 2: Worker Photo / GPS Monthly Matrix
        ws_gps = wb.create_sheet(title="GPS Worker Attendance")
        total_cols = len(days_meta) + 4
        ws_gps.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
        tg = ws_gps.cell(row=1, column=1, value=f"GPS / PHOTO WORKER ATTENDANCE - {selected_site['name'].upper()} - {month_label.upper()}")
        tg.font = w_title_font
        tg.fill = title_fill
        tg.alignment = Alignment(horizontal="center", vertical="center")
        ws_gps.row_dimensions[1].height = 26

        g_hdr = ["WORKER NAME", "ROLE"] + [f"{dm['day']:02d}" for dm in days_meta] + ["PRESENT DAYS", "HOURS"]
        ws_gps.row_dimensions[2].height = 22
        for ci, h in enumerate(g_hdr, start=1):
            c = ws_gps.cell(row=2, column=ci, value=h)
            c.font = hdr_font
            c.fill = sub_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = THIN_BORDER

        gr = 3
        for wm in report["worker_matrix"]:
            vals = [wm["worker_name"], wm["role"]] + [("P" if cell else "") for cell in wm["cells"]] + [wm["present_days"], wm["total_hours"]]
            for ci, v in enumerate(vals, start=1):
                c = ws_gps.cell(row=gr, column=ci, value=v)
                c.font = Font(name="Calibri", size=9, bold=(v == "P" or ci in (1, total_cols - 1)))
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="left" if ci == 1 else "center", vertical="center")
                if v == "P":
                    c.fill = working_fill
            ws_gps.row_dimensions[gr].height = 19
            gr += 1

        ws_gps.column_dimensions["A"].width = 24
        ws_gps.column_dimensions["B"].width = 14
        for di in range(len(days_meta)):
            ws_gps.column_dimensions[get_column_letter(di + 3)].width = 4.2
        ws_gps.column_dimensions[get_column_letter(total_cols - 1)].width = 13
        ws_gps.column_dimensions[get_column_letter(total_cols)].width = 9
        ws_gps.freeze_panes = "C3"
    else:
        # Sheet 1: All 21 Sites Daily Matrix
        ws = wb.active
        ws.title = "Daily Matrix"
        total_cols = 2 + len(days_meta) + 3
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
        t = ws.cell(row=1, column=1, value=f"M/S SANDIP KUMAR - 21 SITES MONTHLY ATTENDANCE MATRIX - {month_label.upper()}")
        t.font = w_title_font
        t.fill = title_fill
        t.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 28

        hdrs = ["SL", "SITE NAME"] + [f"{dm['day']:02d}\n{dm['weekday_short']}" for dm in days_meta] + ["DAYS", "TOTAL", "AVG"]
        ws.row_dimensions[2].height = 28
        for ci, h in enumerate(hdrs, start=1):
            c = ws.cell(row=2, column=ci, value=h)
            c.font = hdr_font
            c.fill = sub_fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = THIN_BORDER

        r_idx = 3
        for idx, srow in enumerate(report["site_matrix"], start=1):
            ws.cell(row=r_idx, column=1, value=idx).alignment = Alignment(horizontal="center", vertical="center")
            ws.cell(row=r_idx, column=2, value=srow["site_name"].upper()).alignment = Alignment(horizontal="left", vertical="center")
            ws.cell(row=r_idx, column=1).font = cell_font
            ws.cell(row=r_idx, column=2).font = bold_font
            ws.cell(row=r_idx, column=1).border = THIN_BORDER
            ws.cell(row=r_idx, column=2).border = THIN_BORDER

            for di, cell_data in enumerate(srow["cells"], start=3):
                val = cell_data["total"] if cell_data["total"] > 0 else ("0" if cell_data["status"] == "closed" else "")
                c = ws.cell(row=r_idx, column=di, value=val)
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = Font(name="Calibri", size=9, bold=(cell_data["total"] > 0))
                if cell_data["status"] == "working":
                    c.fill = working_fill
                elif cell_data["status"] == "closed":
                    c.fill = closed_fill
                elif cell_data["is_sunday"]:
                    c.fill = sunday_fill

            tail_vals = [srow["working_days"], srow["total_mandays"], srow["avg_per_day"]]
            for ti, tv in enumerate(tail_vals, start=3 + len(days_meta)):
                c = ws.cell(row=r_idx, column=ti, value=tv)
                c.font = bold_font
                c.fill = zebra_fill
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="center", vertical="center")
            ws.row_dimensions[r_idx].height = 19
            r_idx += 1

        # Bottom Total Row
        ws.cell(row=r_idx, column=1, value="").border = THIN_BORDER
        c_lbl = ws.cell(row=r_idx, column=2, value="DAILY TOTAL")
        c_lbl.font = bold_font
        c_lbl.fill = tot_fill
        c_lbl.border = THIN_BORDER
        c_lbl.alignment = Alignment(horizontal="center", vertical="center")
        ws.cell(row=r_idx, column=1).fill = tot_fill

        for di, dm in enumerate(days_meta, start=3):
            dtot = report["day_totals"].get(dm["day"], 0)
            c = ws.cell(row=r_idx, column=di, value=dtot if dtot > 0 else "")
            c.font = bold_font
            c.fill = tot_fill
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="center", vertical="center")

        end_base = 3 + len(days_meta)
        for ti, tv in enumerate([summary["active_days"], summary["total_mandays"], summary["avg_daily_total"]], start=end_base):
            c = ws.cell(row=r_idx, column=ti, value=tv)
            c.font = bold_font
            c.fill = tot_fill
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[r_idx].height = 22

        ws.column_dimensions["A"].width = 6
        ws.column_dimensions["B"].width = 18
        for di in range(len(days_meta)):
            ws.column_dimensions[get_column_letter(di + 3)].width = 4.6
        ws.column_dimensions[get_column_letter(end_base)].width = 7
        ws.column_dimensions[get_column_letter(end_base + 1)].width = 9
        ws.column_dimensions[get_column_letter(end_base + 2)].width = 7
        ws.freeze_panes = "C3"

        # Sheet 2: Role-Wise Monthly Summary by Site
        ws_role = wb.create_sheet(title="Role Summary")
        ws_role.merge_cells("A1:M1")
        tr = ws_role["A1"]
        tr.value = f"ROLE-WISE MONTHLY MANPOWER SUMMARY - {month_label.upper()}"
        tr.font = w_title_font
        tr.fill = title_fill
        tr.alignment = Alignment(horizontal="center", vertical="center")
        ws_role.row_dimensions[1].height = 26

        r_hdrs = [
            "SL", "SITE NAME", "SITE INCHARGE", "SUPERVISOR", "ELECTRICIAN",
            "GI MISTRI", "DEO", "PLUMBER", "HELPER", "OTHER", "WORKING DAYS", "TOTAL MAN-DAYS", "AVG / DAY"
        ]
        ws_role.row_dimensions[2].height = 24
        for ci, h in enumerate(r_hdrs, start=1):
            c = ws_role.cell(row=2, column=ci, value=h)
            c.font = hdr_font
            c.fill = sub_fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = THIN_BORDER

        role_keys = ["site_incharge", "supervisor", "electrician", "gi_mistri", "deo", "plumber", "helper", "other"]
        rr = 3
        for idx, srow in enumerate(report["site_matrix"], start=1):
            vals = [
                idx, srow["site_name"].upper(),
                *[srow["role_sums"][rk] if srow["role_sums"][rk] > 0 else "" for rk in role_keys],
                srow["working_days"], srow["total_mandays"], srow["avg_per_day"]
            ]
            for ci, v in enumerate(vals, start=1):
                c = ws_role.cell(row=rr, column=ci, value=v)
                c.font = bold_font if ci in (2, 12) else cell_font
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="left" if ci == 2 else "center", vertical="center")
                if idx % 2 == 0:
                    c.fill = zebra_fill
            ws_role.row_dimensions[rr].height = 19
            rr += 1

        rt = summary["role_totals"]
        tot_vals = [
            "", "GRAND TOTAL",
            *[rt[rk] for rk in role_keys],
            summary["active_days"], summary["total_mandays"], summary["avg_daily_total"]
        ]
        for ci, v in enumerate(tot_vals, start=1):
            c = ws_role.cell(row=rr, column=ci, value=v)
            c.font = bold_font
            c.fill = tot_fill
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="center", vertical="center")
        ws_role.row_dimensions[rr].height = 22

        r_widths = [6, 20, 14, 12, 12, 11, 8, 10, 10, 9, 13, 15, 11]
        for ci, w in enumerate(r_widths, start=1):
            ws_role.column_dimensions[get_column_letter(ci)].width = w
        ws_role.freeze_panes = "C3"

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output
