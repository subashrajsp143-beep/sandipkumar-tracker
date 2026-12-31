# -*- coding: utf-8 -*-
"""
Database configuration and queries using SQLite.
"""

import sqlite3
import os
import time
import datetime
from functools import wraps
from data_seed import INITIAL_SITES, get_unique_materials

def _notify_cloud_backup():
    try:
        import github_sync
        github_sync.trigger_cloud_backup_async()
    except Exception:
        pass

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "material_tracker.db")

def db_retry(max_retries=6, delay=0.25):
    """Decorator to retry SQLite operations if the database is busy or locked."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_err = None
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except sqlite3.OperationalError as e:
                    err_str = str(e).lower()
                    if ("locked" in err_str or "busy" in err_str) and attempt < max_retries - 1:
                        last_err = e
                        time.sleep(delay * (attempt + 1))
                    else:
                        raise
            if last_err:
                raise last_err
        return wrapper
    return decorator

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=60.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=60000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
    except Exception:
        pass
    return conn

def init_db():
    try:
        import github_sync
        github_sync.restore_db_from_github_if_newer()
    except Exception as _e:
        pass
    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout=60000;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
    except Exception:
        pass

    # Sites Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        location TEXT,
        supervisor TEXT,
        contact TEXT,
        status TEXT DEFAULT 'Active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # Materials Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS materials (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        unit TEXT NOT NULL,
        rate REAL DEFAULT 0.0,
        category TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # Daily Consumption Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_consumption (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        material_id INTEGER NOT NULL,
        usage_date TEXT NOT NULL,
        quantity REAL NOT NULL,
        rate REAL NOT NULL,
        total_amount REAL NOT NULL,
        purpose TEXT,
        entered_by TEXT,
        remarks TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
        FOREIGN KEY(material_id) REFERENCES materials(id) ON DELETE RESTRICT
    );
    """)

    # Material Inward / Receipt (Bonus feature for complete inventory)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS material_inward (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        material_id INTEGER NOT NULL,
        inward_date TEXT NOT NULL,
        quantity REAL NOT NULL,
        challan_no TEXT,
        supplier TEXT,
        remarks TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
        FOREIGN KEY(material_id) REFERENCES materials(id) ON DELETE RESTRICT
    );
    """)

    # Ensure incharge columns exist
    cursor.execute("PRAGMA table_info(sites)")
    existing_cols = [r[1] for r in cursor.fetchall()]
    if "incharge" not in existing_cols:
        cursor.execute("ALTER TABLE sites ADD COLUMN incharge TEXT")
    if "incharge_phone" not in existing_cols:
        cursor.execute("ALTER TABLE sites ADD COLUMN incharge_phone TEXT")
    if "pin" not in existing_cols:
        cursor.execute("ALTER TABLE sites ADD COLUMN pin TEXT DEFAULT ''")

    # Ensure image_url column exists in materials
    cursor.execute("PRAGMA table_info(materials)")
    mat_cols = [r[1] for r in cursor.fetchall()]
    if "image_url" not in mat_cols:
        cursor.execute("ALTER TABLE materials ADD COLUMN image_url TEXT")

    # Seed Sites if not present
    cursor.execute("SELECT COUNT(*) FROM sites")
    if cursor.fetchone()[0] == 0:
        for s in INITIAL_SITES:
            cursor.execute("""
                INSERT INTO sites (code, name, location, supervisor, contact, latitude, longitude, geo_radius)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (s["code"], s["name"], s["location"], s["supervisor"], s["contact"], s.get("latitude"), s.get("longitude"), s.get("geo_radius", 1000)))

    # Seed Materials if not present
    cursor.execute("SELECT COUNT(*) FROM materials")
    if cursor.fetchone()[0] == 0:
        materials = get_unique_materials()
        for m in materials:
            cursor.execute("""
                INSERT INTO materials (name, unit, rate, category)
                VALUES (?, ?, ?, ?)
            """, (m["name"], m["unit"], m["rate"], m["category"]))

    
    # Daily Manpower Attendance Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_manpower (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        att_date TEXT NOT NULL,
        site_incharge INTEGER DEFAULT 0,
        supervisor INTEGER DEFAULT 0,
        electrician INTEGER DEFAULT 0,
        gi_mistri INTEGER DEFAULT 0,
        deo INTEGER DEFAULT 0,
        plumber INTEGER DEFAULT 0,
        helper INTEGER DEFAULT 0,
        other INTEGER DEFAULT 0,
        total INTEGER DEFAULT 0,
        remarks TEXT DEFAULT '',
        updated_by TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
        UNIQUE(site_id, att_date)
    );
    """)

    conn.commit()
    conn.close()

    # Initialize GPS attendance tables (added in v3.0 update)
    init_gps_tables()
    init_photo_tables()
    init_outgoing_letters_table()
    init_complaints_table()

# Helper query functions
def get_all_sites():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sites ORDER BY id ASC")
    sites = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return sites

def get_site_by_id(site_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sites WHERE id = ?", (site_id,))
    site = cursor.fetchone()
    conn.close()
    return dict(site) if site else None

def get_all_materials():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM materials ORDER BY name ASC")
    materials = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return materials

def get_materials_sent_to_site(site_id):
    """
    Returns only the materials that have been dispatched (material_inward)
    by the Owner to the specified site, along with total inward count and current balance stock.
    """
    if not site_id:
        return []
    conn = get_db()
    cursor = conn.cursor()
    query = """
    SELECT 
        m.id, m.name, m.unit, m.rate, m.category, m.image_url,
        COALESCE(i.total_inward, 0) as total_inward,
        COALESCE(c.total_consumed, 0) as total_consumed,
        (COALESCE(i.total_inward, 0) - COALESCE(c.total_consumed, 0)) as balance_stock,
        i.last_inward_date
    FROM materials m
    INNER JOIN (
        SELECT material_id, SUM(quantity) as total_inward, MAX(inward_date) as last_inward_date
        FROM material_inward
        WHERE site_id = ?
        GROUP BY material_id
        HAVING SUM(quantity) > 0
    ) i ON m.id = i.material_id
    LEFT JOIN (
        SELECT material_id, SUM(quantity) as total_consumed
        FROM daily_consumption
        WHERE site_id = ?
        GROUP BY material_id
    ) c ON m.id = c.material_id
    ORDER BY m.category ASC, m.name ASC
    """
    cursor.execute(query, (int(site_id), int(site_id)))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows

def get_material_by_id(material_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM materials WHERE id = ?", (material_id,))
    mat = cursor.fetchone()
    conn.close()
    return dict(mat) if mat else None

def add_consumption_entry(site_id, material_id, usage_date, quantity, rate=None, purpose="", entered_by="", remarks=""):
    conn = get_db()
    cursor = conn.cursor()
    
    if rate is None:
        cursor.execute("SELECT rate FROM materials WHERE id = ?", (material_id,))
        row = cursor.fetchone()
        rate = row[0] if row else 0.0

    total_amount = float(quantity) * float(rate)

    cursor.execute("""
        INSERT INTO daily_consumption (site_id, material_id, usage_date, quantity, rate, total_amount, purpose, entered_by, remarks)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (site_id, material_id, usage_date, quantity, rate, total_amount, purpose, entered_by, remarks))
    
    entry_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return entry_id

def delete_consumption_entry(entry_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM daily_consumption WHERE id = ?", (entry_id,))
    conn.commit()
    conn.close()

def update_consumption_entry(entry_id, site_id=None, material_id=None, usage_date=None, quantity=None, rate=None, purpose=None, entered_by=None, remarks=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM daily_consumption WHERE id = ?", (entry_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return False

    new_site_id = site_id if site_id is not None else row["site_id"]
    new_material_id = material_id if material_id is not None else row["material_id"]
    new_date = usage_date if usage_date is not None else row["usage_date"]
    new_qty = float(quantity) if quantity is not None else float(row["quantity"])
    new_rate = float(rate) if rate is not None else float(row["rate"])
    new_total = round(new_qty * new_rate, 2)
    new_purpose = purpose if purpose is not None else row["purpose"]
    new_entered_by = entered_by if entered_by is not None else row["entered_by"]
    new_remarks = remarks if remarks is not None else row["remarks"]

    cursor.execute("""
        UPDATE daily_consumption
        SET site_id = ?, material_id = ?, usage_date = ?, quantity = ?, rate = ?, total_amount = ?, purpose = ?, entered_by = ?, remarks = ?
        WHERE id = ?
    """, (new_site_id, new_material_id, new_date, new_qty, new_rate, new_total, new_purpose, new_entered_by, new_remarks, entry_id))
    conn.commit()
    conn.close()
    return True

def get_dashboard_stats():
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) FROM sites")
    total_sites = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM materials")
    total_materials = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM daily_consumption")
    row = cursor.fetchone()
    total_logs = row[0]
    total_cost = row[1]

    # Today's logs
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM daily_consumption WHERE usage_date = date('now', 'localtime')")
    today_row = cursor.fetchone()
    today_logs = today_row[0]
    today_cost = today_row[1]

    # Top consumed materials (by frequency or quantity)
    cursor.execute("""
        SELECT m.name, m.unit, SUM(c.quantity) as total_qty, SUM(c.total_amount) as total_val
        FROM daily_consumption c
        JOIN materials m ON c.material_id = m.id
        GROUP BY m.id
        ORDER BY total_qty DESC
        LIMIT 6
    """)
    top_materials = [dict(r) for r in cursor.fetchall()]

    # Recent entries
    cursor.execute("""
        SELECT c.*, s.name as site_name, s.code as site_code, m.name as material_name, m.unit as material_unit
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        JOIN materials m ON c.material_id = m.id
        ORDER BY c.usage_date DESC, c.id DESC
        LIMIT 10
    """)
    recent_entries = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return {
        "total_sites": total_sites,
        "total_materials": total_materials,
        "total_logs": total_logs,
        "total_cost": total_cost,
        "today_logs": today_logs,
        "today_cost": today_cost,
        "top_materials": top_materials,
        "recent_entries": recent_entries
    }

def get_site_report(site_id=None, from_date=None, to_date=None, material_id=None):
    conn = get_db()
    cursor = conn.cursor()
    
    query = """
        SELECT c.*, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor, m.name as material_name, m.unit as material_unit, m.category
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        JOIN materials m ON c.material_id = m.id
        WHERE 1=1
    """
    params = []
    
    if site_id:
        query += " AND c.site_id = ?"
        params.append(site_id)
    if from_date:
        query += " AND c.usage_date >= ?"
        params.append(from_date)
    if to_date:
        query += " AND c.usage_date <= ?"
        params.append(to_date)
    if material_id:
        query += " AND c.material_id = ?"
        params.append(material_id)

    query += " ORDER BY c.usage_date DESC, c.id DESC"
    cursor.execute(query, params)
    entries = [dict(r) for r in cursor.fetchall()]

    # Summary grouped by material
    summary_query = """
        SELECT m.id as material_id, m.name as material_name, m.unit as material_unit, m.category,
               SUM(c.quantity) as total_quantity, 
               AVG(c.rate) as avg_rate,
               SUM(c.total_amount) as total_amount
        FROM daily_consumption c
        JOIN materials m ON c.material_id = m.id
        WHERE 1=1
    """
    summary_params = []
    if site_id:
        summary_query += " AND c.site_id = ?"
        summary_params.append(site_id)
    if from_date:
        summary_query += " AND c.usage_date >= ?"
        summary_params.append(from_date)
    if to_date:
        summary_query += " AND c.usage_date <= ?"
        summary_params.append(to_date)
    if material_id:
        summary_query += " AND c.material_id = ?"
        summary_params.append(material_id)

    summary_query += " GROUP BY m.id ORDER BY total_amount DESC"
    cursor.execute(summary_query, summary_params)
    material_summary = [dict(r) for r in cursor.fetchall()]

    # Attach date-wise logs to each material summary so user can see exact dates & quantities
    logs_by_material = {}
    for e in entries:
        mid = e["material_id"]
        if mid not in logs_by_material:
            logs_by_material[mid] = []
        logs_by_material[mid].append({
            "id": e["id"],
            "date": e["usage_date"],
            "quantity": e["quantity"],
            "rate": e["rate"],
            "total_amount": e["total_amount"],
            "purpose": e["purpose"],
            "entered_by": e["entered_by"]
        })

    for item in material_summary:
        item["date_logs"] = logs_by_material.get(item["material_id"], [])
        item["dates_used"] = sorted(list(set(l["date"] for l in item["date_logs"])), reverse=True)
        item["last_date"] = item["dates_used"][0] if item["dates_used"] else None
        item["dates_count"] = len(item["dates_used"])

    conn.close()
    return entries, material_summary

def get_item_date_timeline(material_id, site_id=None):
    conn = get_db()
    cursor = conn.cursor()

    query = """
        SELECT c.*, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor, 
               s.contact as site_contact, s.incharge as site_incharge, s.incharge_phone as incharge_contact,
               m.name as material_name, m.unit as material_unit, m.rate as master_rate, m.category
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        JOIN materials m ON c.material_id = m.id
        WHERE c.material_id = ?
    """
    params = [material_id]
    if site_id:
        query += " AND c.site_id = ?"
        params.append(site_id)

    query += " ORDER BY c.usage_date DESC, c.id DESC"
    cursor.execute(query, params)
    timeline_logs = [dict(r) for r in cursor.fetchall()]

    grouped_by_date = {}
    total_qty = 0
    total_amount = 0
    for log in timeline_logs:
        d = log["usage_date"]
        if d not in grouped_by_date:
            grouped_by_date[d] = {
                "date": d,
                "day_qty": 0,
                "day_amount": 0,
                "entries": []
            }
        grouped_by_date[d]["day_qty"] += log["quantity"]
        grouped_by_date[d]["day_amount"] += (log["total_amount"] or 0)
        grouped_by_date[d]["entries"].append(log)
        total_qty += log["quantity"]
        total_amount += (log["total_amount"] or 0)

    date_cards = list(grouped_by_date.values())

    conn.close()
    return {
        "timeline_logs": timeline_logs,
        "date_cards": date_cards,
        "total_qty": total_qty,
        "total_amount": total_amount,
        "total_dates_count": len(date_cards),
        "latest_date": date_cards[0]["date"] if date_cards else None,
        "earliest_date": date_cards[-1]["date"] if date_cards else None
    }

def get_daily_report(report_date):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT c.*, s.name as site_name, s.code as site_code, m.name as material_name, m.unit as material_unit
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        JOIN materials m ON c.material_id = m.id
        WHERE c.usage_date = ?
        ORDER BY s.id ASC, c.id DESC
    """, (report_date,))
    entries = [dict(r) for r in cursor.fetchall()]

    # Group by site summary
    cursor.execute("""
        SELECT s.id as site_id, s.name as site_name, s.code as site_code,
               COUNT(c.id) as items_count,
               SUM(c.total_amount) as site_total_cost
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        WHERE c.usage_date = ?
        GROUP BY s.id
        ORDER BY s.id ASC
    """, (report_date,))
    site_summaries = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return entries, site_summaries

def get_material_distribution(material_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT s.id as site_id, s.name as site_name, s.code as site_code,
               SUM(c.quantity) as total_quantity,
               SUM(c.total_amount) as total_cost,
               COUNT(c.id) as log_count
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        WHERE c.material_id = ?
        GROUP BY s.id
        ORDER BY total_quantity DESC
    """, (material_id,))
    sites_usage = [dict(r) for r in cursor.fetchall()]

    # Detailed logs
    cursor.execute("""
        SELECT c.*, s.name as site_name, s.code as site_code
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        WHERE c.material_id = ?
        ORDER BY c.usage_date DESC
    """, (material_id,))
    logs = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return sites_usage, logs

def get_matrix_data():
    conn = get_db()
    cursor = conn.cursor()

    sites = get_all_sites()
    
    # Top 15 most used materials
    cursor.execute("""
        SELECT m.id, m.name, m.unit, SUM(c.quantity) as total_all_sites
        FROM daily_consumption c
        JOIN materials m ON c.material_id = m.id
        GROUP BY m.id
        ORDER BY total_all_sites DESC
        LIMIT 20
    """)
    top_mats = [dict(r) for r in cursor.fetchall()]

    matrix = {}
    for s in sites:
        matrix[s["id"]] = {}

    if top_mats:
        mat_ids = [m["id"] for m in top_mats]
        placeholders = ",".join("?" * len(mat_ids))
        cursor.execute(f"""
            SELECT site_id, material_id, SUM(quantity) as qty
            FROM daily_consumption
            WHERE material_id IN ({placeholders})
            GROUP BY site_id, material_id
        """, mat_ids)
        for r in cursor.fetchall():
            matrix[r["site_id"]][r["material_id"]] = r["qty"]

    conn.close()
    return sites, top_mats, matrix

def add_site(name, code=None, location="", supervisor="", contact="", incharge="", incharge_phone=""):
    conn = get_db()
    cursor = conn.cursor()
    if not code:
        cursor.execute("SELECT COUNT(*) FROM sites")
        cnt = cursor.fetchone()[0] + 1
        code = f"SITE-{cnt:02d}"
    cursor.execute("""
        INSERT INTO sites (code, name, location, supervisor, contact, incharge, incharge_phone)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (code, name, location, supervisor, contact, incharge, incharge_phone))
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id, code

def update_site(site_id, name, location="", supervisor="", contact="", incharge="", incharge_phone=""):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE sites 
        SET name = ?, location = ?, supervisor = ?, contact = ?, incharge = ?, incharge_phone = ?
        WHERE id = ?
    """, (name, location, supervisor, contact, incharge, incharge_phone, site_id))
    conn.commit()
    conn.close()
    return True

def update_material_photo(material_id, image_url):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE materials SET image_url = ? WHERE id = ?", (image_url, material_id))
    conn.commit()
    conn.close()
    return True

def get_monthly_report(year_month=None):
    if not year_month:
        year_month = datetime.date.today().strftime("%Y-%m")
    
    conn = get_db()
    cursor = conn.cursor()

    # Available months list
    cursor.execute("""
        SELECT DISTINCT substr(usage_date, 1, 7) as m
        FROM daily_consumption
        WHERE usage_date IS NOT NULL AND length(usage_date) >= 7
        ORDER BY m DESC
    """)
    available_months = [r[0] for r in cursor.fetchall()]
    if year_month not in available_months and available_months:
        available_months.insert(0, year_month)

    # All entries for this month
    cursor.execute("""
        SELECT c.*, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor,
               m.name as material_name, m.unit as material_unit, m.category
        FROM daily_consumption c
        JOIN sites s ON c.site_id = s.id
        JOIN materials m ON c.material_id = m.id
        WHERE substr(c.usage_date, 1, 7) = ?
        ORDER BY c.usage_date DESC, c.id DESC
    """, (year_month,))
    entries = [dict(r) for r in cursor.fetchall()]

    # 19 Sites monthly summary
    cursor.execute("""
        SELECT s.id as site_id, s.code as site_code, s.name as site_name, s.supervisor as site_supervisor,
               s.contact as site_contact, s.location as site_location,
               COALESCE(COUNT(c.id), 0) as items_count,
               COALESCE(SUM(c.quantity), 0) as total_qty,
               COALESCE(SUM(c.total_amount), 0) as site_total_cost
        FROM sites s
        LEFT JOIN daily_consumption c ON s.id = c.site_id AND substr(c.usage_date, 1, 7) = ?
        GROUP BY s.id
        ORDER BY site_total_cost DESC, s.id ASC
    """, (year_month,))
    site_summaries = [dict(r) for r in cursor.fetchall()]

    # Top materials consumed in month
    cursor.execute("""
        SELECT m.id as material_id, m.name as material_name, m.unit as material_unit, m.category,
               COUNT(c.id) as log_count,
               SUM(c.quantity) as total_quantity,
               SUM(c.total_amount) as total_cost
        FROM daily_consumption c
        JOIN materials m ON c.material_id = m.id
        WHERE substr(c.usage_date, 1, 7) = ?
        GROUP BY m.id
        ORDER BY total_cost DESC
        LIMIT 10
    """, (year_month,))
    top_materials = [dict(r) for r in cursor.fetchall()]

    # Daily trend in this month
    cursor.execute("""
        SELECT c.usage_date,
               COUNT(DISTINCT c.site_id) as active_sites,
               COUNT(c.id) as items_count,
               SUM(c.total_amount) as day_total
        FROM daily_consumption c
        WHERE substr(c.usage_date, 1, 7) = ?
        GROUP BY c.usage_date
        ORDER BY c.usage_date ASC
    """, (year_month,))
    daily_trend = [dict(r) for r in cursor.fetchall()]

    total_month_cost = sum(e["total_amount"] or 0 for e in entries)
    active_sites_count = sum(1 for s in site_summaries if s["site_total_cost"] and s["site_total_cost"] > 0)

    conn.close()

    return {
        "month": year_month,
        "entries": entries,
        "site_summaries": site_summaries,
        "top_materials": top_materials,
        "daily_trend": daily_trend,
        "total_month_cost": total_month_cost,
        "total_items_count": len(entries),
        "active_sites_count": active_sites_count,
        "available_months": available_months
    }




# ==========================================
# DAILY MANPOWER ATTENDANCE FUNCTIONS
# ==========================================

MANPOWER_SITE_ORDER = [
    "Madhubani", "Singhiya", "Sonpur", "Sheohar", "Jhanjharpur",
    "Ekma", "Siwan", "Chhapra", "Andar", "Mairwa",
    "Basantpur", "Hasanpura", "Kati", "Darbhanga", "Maharajganj",
    "Guthani", "Barhariya", "Sahebganj", "Mirganj", "Naubathpur", "Parsa"
]

def get_daily_manpower(att_date):
    """
    Returns manpower rows for all 21 sites for the given date (att_date) in exact photo order.
    Also returns grand totals for all columns.
    """
    conn = get_db()
    cursor = conn.cursor()

    # Query all sites and left join with daily_manpower for this date
    cursor.execute("""
        SELECT s.id as site_id, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor,
               COALESCE(m.site_incharge, 0) as site_incharge,
               COALESCE(m.supervisor, 0) as supervisor,
               COALESCE(m.electrician, 0) as electrician,
               COALESCE(m.gi_mistri, 0) as gi_mistri,
               COALESCE(m.deo, 0) as deo,
               COALESCE(m.plumber, 0) as plumber,
               COALESCE(m.helper, 0) as helper,
               COALESCE(m.other, 0) as other,
               COALESCE(m.total, 0) as total,
               COALESCE(m.remarks, '') as remarks
        FROM sites s
        LEFT JOIN daily_manpower m ON s.id = m.site_id AND m.att_date = ?
    """, (att_date,))
    
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()

    # Sort according to exact 21 photo order
    order_dict = {name.lower(): idx for idx, name in enumerate(MANPOWER_SITE_ORDER)}
    rows.sort(key=lambda r: order_dict.get(r["site_name"].lower(), 999))

    # Calculate Totals
    totals = {
        "site_incharge": sum(r["site_incharge"] for r in rows),
        "supervisor": sum(r["supervisor"] for r in rows),
        "electrician": sum(r["electrician"] for r in rows),
        "gi_mistri": sum(r["gi_mistri"] for r in rows),
        "deo": sum(r["deo"] for r in rows),
        "plumber": sum(r["plumber"] for r in rows),
        "helper": sum(r["helper"] for r in rows),
        "other": sum(r["other"] for r in rows),
        "total": sum(r["total"] for r in rows),
    }

    return rows, totals

def get_available_manpower_months(site_id=None):
    """
    Returns distinct YYYY-MM months that have daily_manpower or geo_attendance records,
    ordered newest first, with summary metadata.
    """
    import calendar
    conn = get_db()
    cursor = conn.cursor()
    months_map = {}

    if site_id:
        cursor.execute("""
            SELECT substr(att_date, 1, 7) AS ym,
                   COUNT(DISTINCT att_date) AS days_count,
                   SUM(total) AS total_mandays
            FROM daily_manpower
            WHERE site_id = ? AND att_date IS NOT NULL AND length(att_date) >= 7
            GROUP BY ym
        """, (int(site_id),))
    else:
        cursor.execute("""
            SELECT substr(att_date, 1, 7) AS ym,
                   COUNT(DISTINCT att_date) AS days_count,
                   SUM(total) AS total_mandays
            FROM daily_manpower
            WHERE att_date IS NOT NULL AND length(att_date) >= 7
            GROUP BY ym
        """)
    for r in cursor.fetchall():
        ym = r["ym"]
        if ym:
            months_map[ym] = {
                "ym": ym,
                "days_count": int(r["days_count"] or 0),
                "total_mandays": int(r["total_mandays"] or 0),
                "gps_punches": 0
            }

    if site_id:
        cursor.execute("""
            SELECT substr(att_date, 1, 7) AS ym,
                   COUNT(*) AS gps_cnt
            FROM geo_attendance
            WHERE site_id = ? AND status IN ('present', 'left')
              AND att_date IS NOT NULL AND length(att_date) >= 7
            GROUP BY ym
        """, (int(site_id),))
    else:
        cursor.execute("""
            SELECT substr(att_date, 1, 7) AS ym,
                   COUNT(*) AS gps_cnt
            FROM geo_attendance
            WHERE status IN ('present', 'left')
              AND att_date IS NOT NULL AND length(att_date) >= 7
            GROUP BY ym
        """)
    for r in cursor.fetchall():
        ym = r["ym"]
        if ym:
            if ym not in months_map:
                months_map[ym] = {"ym": ym, "days_count": 0, "total_mandays": 0, "gps_punches": 0}
            months_map[ym]["gps_punches"] = int(r["gps_cnt"] or 0)

    conn.close()

    result = []
    for ym in sorted(months_map.keys(), reverse=True):
        entry = months_map[ym]
        try:
            y, m = int(ym[:4]), int(ym[5:7])
            entry["label"] = f"{calendar.month_name[m]} {y}"
            entry["short_label"] = f"{calendar.month_abbr[m]} {y}"
        except Exception:
            entry["label"] = ym
            entry["short_label"] = ym
        result.append(entry)
    return result


def get_monthly_manpower_report(month_str, site_id=None):
    """
    Returns full month-wise attendance report for either all 21 sites (matrix + role summary)
    or a single site (day-by-day register + worker GPS/photo attendance matrix).
    month_str format: YYYY-MM
    """
    import calendar
    year = int(month_str[:4])
    month = int(month_str[5:7])
    num_days = calendar.monthrange(year, month)[1]
    month_label = f"{calendar.month_name[month]} {year}"

    days_meta = []
    for d in range(1, num_days + 1):
        dt_obj = datetime.date(year, month, d)
        days_meta.append({
            "day": d,
            "date_str": dt_obj.strftime("%Y-%m-%d"),
            "weekday": dt_obj.strftime("%a"),
            "weekday_short": dt_obj.strftime("%a")[0],
            "is_sunday": dt_obj.weekday() == 6
        })

    conn = get_db()
    cursor = conn.cursor()

    if site_id:
        cursor.execute("SELECT id, name, code, supervisor, contact FROM sites WHERE id = ?", (int(site_id),))
    else:
        cursor.execute("SELECT id, name, code, supervisor, contact FROM sites")
    sites_rows = [dict(r) for r in cursor.fetchall()]

    order_dict = {name.lower(): idx for idx, name in enumerate(MANPOWER_SITE_ORDER)}
    sites_rows.sort(key=lambda r: order_dict.get(r["name"].lower(), 999))

    if site_id:
        cursor.execute("""
            SELECT site_id, att_date, site_incharge, supervisor, electrician, gi_mistri,
                   deo, plumber, helper, other, total, COALESCE(remarks, '') AS remarks,
                   COALESCE(updated_by, '') AS updated_by
            FROM daily_manpower
            WHERE site_id = ? AND att_date LIKE ?
            ORDER BY att_date ASC
        """, (int(site_id), month_str + "-%"))
    else:
        cursor.execute("""
            SELECT site_id, att_date, site_incharge, supervisor, electrician, gi_mistri,
                   deo, plumber, helper, other, total, COALESCE(remarks, '') AS remarks,
                   COALESCE(updated_by, '') AS updated_by
            FROM daily_manpower
            WHERE att_date LIKE ?
            ORDER BY att_date ASC
        """, (month_str + "-%",))
    raw_rows = [dict(r) for r in cursor.fetchall()]

    # Fetch GPS/photo punches for the month
    if site_id:
        cursor.execute("""
            SELECT w.id AS worker_id, w.name AS worker_name, w.role, w.phone,
                   a.att_date, a.check_in_time, a.check_out_time, a.total_minutes, a.status,
                   CASE WHEN a.photo_url IS NOT NULL AND a.photo_url != '' THEN 1 ELSE 0 END AS has_photo
            FROM site_workers w
            LEFT JOIN geo_attendance a
              ON a.worker_id = w.id AND a.att_date LIKE ?
            WHERE w.site_id = ? AND w.is_active = 1
            ORDER BY w.role, w.name, a.att_date
        """, (month_str + "-%", int(site_id)))
        geo_raw = [dict(r) for r in cursor.fetchall()]
        gps_total_punches = sum(1 for g in geo_raw if g.get("status") in ("present", "left"))
    else:
        geo_raw = []
        cursor.execute("""
            SELECT COUNT(*) AS cnt
            FROM geo_attendance
            WHERE att_date LIKE ? AND status IN ('present', 'left')
        """, (month_str + "-%",))
        gps_total_punches = int((cursor.fetchone() or {"cnt": 0})["cnt"] or 0)

    conn.close()

    # Index daily_manpower by (site_id, day)
    role_keys = ["site_incharge", "supervisor", "electrician", "gi_mistri", "deo", "plumber", "helper", "other"]
    by_site_day = {}
    recorded_dates_set = set()
    for r in raw_rows:
        att_date = r.get("att_date") or ""
        if len(att_date) >= 10:
            try:
                day_num = int(att_date[8:10])
            except ValueError:
                continue
            by_site_day[(int(r["site_id"]), day_num)] = r
            recorded_dates_set.add(att_date)

    # Build matrix rows (one per site)
    site_matrix = []
    day_totals = {d["day"]: 0 for d in days_meta}
    grand_role_totals = {rk: 0 for rk in role_keys}
    grand_total_mandays = 0
    grand_active_site_days = 0

    for s in sites_rows:
        sid = int(s["id"])
        cells = []
        role_sums = {rk: 0 for rk in role_keys}
        working_days = 0
        recorded_days = 0
        closed_days = 0
        total_mandays = 0

        for dm in days_meta:
            dnum = dm["day"]
            rec = by_site_day.get((sid, dnum))
            if rec:
                recorded_days += 1
                day_total = int(rec.get("total") or 0)
                rem = (rec.get("remarks") or "").strip()
                if day_total > 0:
                    working_days += 1
                    grand_active_site_days += 1
                    status = "working"
                else:
                    closed_days += 1
                    status = "closed"
                total_mandays += day_total
                day_totals[dnum] += day_total
                for rk in role_keys:
                    val = int(rec.get(rk) or 0)
                    role_sums[rk] += val
                    grand_role_totals[rk] += val
                tip_parts = [f"{rk.replace('_', ' ').title()}: {int(rec.get(rk) or 0)}" for rk in role_keys if int(rec.get(rk) or 0) > 0]
                if rem:
                    tip_parts.append(f"Remarks: {rem}")
                tooltip = f"{s['name']} ({dm['date_str']}) — Total: {day_total}" + (" | " + ", ".join(tip_parts) if tip_parts else "")
                cells.append({
                    "day": dnum,
                    "date_str": dm["date_str"],
                    "is_sunday": dm["is_sunday"],
                    "recorded": True,
                    "status": status,
                    "total": day_total,
                    "remarks": rem,
                    "tooltip": tooltip
                })
            else:
                cells.append({
                    "day": dnum,
                    "date_str": dm["date_str"],
                    "is_sunday": dm["is_sunday"],
                    "recorded": False,
                    "status": "empty",
                    "total": 0,
                    "remarks": "",
                    "tooltip": f"{s['name']} ({dm['date_str']}) — No entry"
                })

        grand_total_mandays += total_mandays
        avg_per_day = round(total_mandays / working_days, 1) if working_days > 0 else 0.0
        site_matrix.append({
            "site_id": sid,
            "site_name": s["name"],
            "site_code": s["code"],
            "supervisor": s.get("supervisor") or "",
            "cells": cells,
            "role_sums": role_sums,
            "working_days": working_days,
            "recorded_days": recorded_days,
            "closed_days": closed_days,
            "total_mandays": total_mandays,
            "avg_per_day": avg_per_day
        })

    # Build day-by-day rows for single-site view
    single_site_days = []
    if site_id and sites_rows:
        sid = int(sites_rows[0]["id"])
        for dm in days_meta:
            dnum = dm["day"]
            rec = by_site_day.get((sid, dnum))
            if rec:
                tot = int(rec.get("total") or 0)
                rem = (rec.get("remarks") or "").strip()
                row_obj = {
                    "day": dnum,
                    "date_str": dm["date_str"],
                    "display_date": f"{dnum:02d} {month_str[5:7]}/{year}",
                    "weekday": dm["weekday"],
                    "is_sunday": dm["is_sunday"],
                    "recorded": True,
                    "status": "working" if tot > 0 else "closed",
                    "total": tot,
                    "remarks": rem,
                    "updated_by": rec.get("updated_by") or ""
                }
                for rk in role_keys:
                    row_obj[rk] = int(rec.get(rk) or 0)
            else:
                row_obj = {
                    "day": dnum,
                    "date_str": dm["date_str"],
                    "display_date": f"{dnum:02d} {month_str[5:7]}/{year}",
                    "weekday": dm["weekday"],
                    "is_sunday": dm["is_sunday"],
                    "recorded": False,
                    "status": "empty",
                    "total": 0,
                    "remarks": "",
                    "updated_by": ""
                }
                for rk in role_keys:
                    row_obj[rk] = 0
            single_site_days.append(row_obj)

    # Build worker-wise GPS/photo summary for single-site view
    worker_matrix = []
    if site_id and geo_raw:
        w_map = {}
        for g in geo_raw:
            wid = g["worker_id"]
            if wid not in w_map:
                w_map[wid] = {
                    "worker_id": wid,
                    "worker_name": g["worker_name"],
                    "role": g["role"],
                    "phone": g.get("phone") or "",
                    "days_map": {},
                    "present_days": 0,
                    "total_minutes": 0,
                    "photo_days": 0
                }
            att_date = g.get("att_date")
            st = g.get("status")
            if att_date and len(att_date) >= 10:
                try:
                    dnum = int(att_date[8:10])
                except ValueError:
                    continue
                if st in ("present", "left"):
                    w_map[wid]["days_map"][dnum] = {
                        "status": st,
                        "check_in": (g.get("check_in_time") or "")[11:16],
                        "check_out": (g.get("check_out_time") or "")[11:16],
                        "has_photo": bool(g.get("has_photo"))
                    }
                    w_map[wid]["present_days"] += 1
                    w_map[wid]["total_minutes"] += int(g.get("total_minutes") or 0)
                    if g.get("has_photo"):
                        w_map[wid]["photo_days"] += 1
        for wm in w_map.values():
            wm["cells"] = [
                wm["days_map"].get(dm["day"]) for dm in days_meta
            ]
            wm["total_hours"] = round(wm["total_minutes"] / 60.0, 1)
            worker_matrix.append(wm)

    days_recorded = len(recorded_dates_set)
    avg_daily_total = round(grand_total_mandays / days_recorded, 1) if days_recorded > 0 else 0.0
    peak_day_num = max(day_totals, key=lambda k: day_totals[k]) if day_totals else None
    peak_day_val = day_totals[peak_day_num] if (peak_day_num is not None) else 0
    peak_day_date = f"{peak_day_num:02d} {calendar.month_abbr[month]} {year}" if (peak_day_num and peak_day_val > 0) else "-"

    active_days_count = sum(1 for v in day_totals.values() if v > 0)
    closed_days_count = (site_matrix[0]["closed_days"] if (site_id and site_matrix) else sum(s["closed_days"] for s in site_matrix))

    summary = {
        "total_mandays": grand_total_mandays,
        "days_in_month": num_days,
        "days_recorded": days_recorded,
        "active_days": active_days_count,
        "closed_days": closed_days_count,
        "avg_daily_total": avg_daily_total,
        "peak_day_val": peak_day_val,
        "peak_day_date": peak_day_date,
        "gps_total_punches": gps_total_punches,
        "sites_count": len(sites_rows),
        "active_sites_in_month": sum(1 for s in site_matrix if s["total_mandays"] > 0),
        "role_totals": grand_role_totals
    }

    return {
        "month_str": month_str,
        "month_label": month_label,
        "year": year,
        "month": month,
        "num_days": num_days,
        "days_meta": days_meta,
        "day_totals": day_totals,
        "site_matrix": site_matrix,
        "single_site_days": single_site_days,
        "worker_matrix": worker_matrix,
        "summary": summary
    }


def save_daily_manpower(att_date, rows_data, updated_by=""):
    """
    Upserts daily manpower rows for a date.
    rows_data: list of dicts with site_id, site_incharge, supervisor, etc.
    """
    conn = get_db()
    cursor = conn.cursor()

    for r in rows_data:
        site_id = int(r["site_id"])
        si = int(r.get("site_incharge") or 0)
        sup = int(r.get("supervisor") or 0)
        elec = int(r.get("electrician") or 0)
        gi = int(r.get("gi_mistri") or 0)
        deo = int(r.get("deo") or 0)
        plumb = int(r.get("plumber") or 0)
        help_cnt = int(r.get("helper") or 0)
        oth = int(r.get("other") or 0)
        tot = si + sup + elec + gi + deo + plumb + help_cnt + oth
        remarks = str(r.get("remarks") or "").strip()

        cursor.execute("""
            INSERT INTO daily_manpower 
            (site_id, att_date, site_incharge, supervisor, electrician, gi_mistri, deo, plumber, helper, other, total, remarks, updated_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(site_id, att_date) DO UPDATE SET
                site_incharge = excluded.site_incharge,
                supervisor = excluded.supervisor,
                electrician = excluded.electrician,
                gi_mistri = excluded.gi_mistri,
                deo = excluded.deo,
                plumber = excluded.plumber,
                helper = excluded.helper,
                other = excluded.other,
                total = excluded.total,
                remarks = excluded.remarks,
                updated_by = excluded.updated_by
        """, (site_id, att_date, si, sup, elec, gi, deo, plumb, help_cnt, oth, tot, remarks, updated_by))

    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return True


def auto_sync_gps_to_manpower(att_date=None):
    """
    10:30 AM GPS Auto-Analyzer & Attendance Sync:
    Analyzes all GPS attendance pings of workers who checked in within 500m of their site,
    maps their roles (Incharge, Supervisor, Electrician, GI Mistri, DEO, Plumber, Helper, Other),
    and automatically populates/updates the daily_manpower table and 21-sites sheet.
    """
    import datetime as dt
    if not att_date:
        ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
        att_date = ist_now.strftime("%Y-%m-%d")

    conn = get_db()
    cursor = conn.cursor()

    # Query all GPS attendances for this date where worker checked in
    cursor.execute("""
        SELECT a.site_id, w.role, COUNT(*) as cnt
        FROM geo_attendance a
        JOIN site_workers w ON a.worker_id = w.id
        WHERE a.att_date = ? AND (a.status IN ('present', 'left') OR a.check_in_time IS NOT NULL)
        GROUP BY a.site_id, w.role
    """, (att_date,))
    rows = [dict(r) for r in cursor.fetchall()]

    # Aggregate counts per site
    site_counts = {}
    for r in rows:
        sid = r["site_id"]
        role = (r["role"] or "").strip().lower()
        cnt = int(r["cnt"])

        if sid not in site_counts:
            site_counts[sid] = {
                "site_incharge": 0, "supervisor": 0, "electrician": 0,
                "gi_mistri": 0, "deo": 0, "plumber": 0, "helper": 0, "other": 0
            }

        if "incharge" in role:
            site_counts[sid]["site_incharge"] += cnt
        elif "supervisor" in role:
            site_counts[sid]["supervisor"] += cnt
        elif "electrician" in role:
            site_counts[sid]["electrician"] += cnt
        elif "mistri" in role or "mason" in role:
            site_counts[sid]["gi_mistri"] += cnt
        elif "deo" in role or "data" in role:
            site_counts[sid]["deo"] += cnt
        elif "plumber" in role:
            site_counts[sid]["plumber"] += cnt
        elif "helper" in role or "labour" in role or "majdoor" in role:
            site_counts[sid]["helper"] += cnt
        else:
            site_counts[sid]["other"] += cnt

    # Now upsert into daily_manpower
    updated_sites = 0
    total_workers_synced = 0
    all_sites = get_all_sites()
    for s in all_sites:
        sid = s["id"]
        if sid in site_counts:
            c = site_counts[sid]
            tot = sum(c.values())
            if tot > 0:
                cursor.execute("""
                    INSERT INTO daily_manpower 
                    (site_id, att_date, site_incharge, supervisor, electrician, gi_mistri, deo, plumber, helper, other, total, remarks, updated_by)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'GPS Auto-Synced', 'GPS System 10:30')
                    ON CONFLICT(site_id, att_date) DO UPDATE SET
                        site_incharge = excluded.site_incharge,
                        supervisor = excluded.supervisor,
                        electrician = excluded.electrician,
                        gi_mistri = excluded.gi_mistri,
                        deo = excluded.deo,
                        plumber = excluded.plumber,
                        helper = excluded.helper,
                        other = excluded.other,
                        total = excluded.total,
                        remarks = 'GPS Auto-Synced',
                        updated_by = 'GPS System 10:30'
                """, (sid, att_date, c["site_incharge"], c["supervisor"], c["electrician"],
                      c["gi_mistri"], c["deo"], c["plumber"], c["helper"], c["other"], tot))
                updated_sites += 1
                total_workers_synced += tot

    conn.commit()
    conn.close()

    return {
        "att_date": att_date,
        "updated_sites": updated_sites,
        "total_workers": total_workers_synced,
        "site_counts": site_counts
    }


# ==========================================
# SITE STOCK & INVENTORY FUNCTIONS
# ==========================================

def add_inward_entry(site_id, material_id, inward_date, quantity, challan_no="", supplier="", remarks=""):
    """
    Records material dispatch / inward entry received at a specific site.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO material_inward (site_id, material_id, inward_date, quantity, challan_no, supplier, remarks)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (int(site_id), int(material_id), inward_date, float(quantity), str(challan_no).strip(), str(supplier).strip(), str(remarks).strip()))
    new_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return new_id

def delete_inward_entry(entry_id):
    """
    Deletes an inward stock entry.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM material_inward WHERE id = ?", (entry_id,))
    conn.commit()
    conn.close()
    return True

def get_site_stock_inventory(site_id=None):
    """
    Returns inventory list showing total sent (inward), total used (consumed),
    and current balance stock for materials at the given site (or all sites).
    """
    conn = get_db()
    cursor = conn.cursor()

    where_site_clause = "AND s.id = ?" if site_id else ""
    params = [site_id] if site_id else []

    query = f"""
    SELECT 
        s.id as site_id, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor,
        m.id as material_id, m.name as material_name, m.unit as material_unit, m.rate as material_rate,
        m.category as material_category, m.image_url as material_image,
        COALESCE(i.total_inward, 0) as total_inward,
        COALESCE(c.total_consumed, 0) as total_consumed,
        (COALESCE(i.total_inward, 0) - COALESCE(c.total_consumed, 0)) as balance_stock,
        i.last_inward_date,
        c.last_usage_date,
        COALESCE(i.inward_count, 0) as inward_count,
        COALESCE(c.usage_count, 0) as usage_count
    FROM sites s
    CROSS JOIN materials m
    LEFT JOIN (
        SELECT site_id, material_id, SUM(quantity) as total_inward, MAX(inward_date) as last_inward_date, COUNT(id) as inward_count
        FROM material_inward
        GROUP BY site_id, material_id
    ) i ON s.id = i.site_id AND m.id = i.material_id
    LEFT JOIN (
        SELECT site_id, material_id, SUM(quantity) as total_consumed, MAX(usage_date) as last_usage_date, COUNT(id) as usage_count
        FROM daily_consumption
        GROUP BY site_id, material_id
    ) c ON s.id = c.site_id AND m.id = c.material_id
    WHERE (COALESCE(i.total_inward, 0) > 0 OR COALESCE(c.total_consumed, 0) > 0)
    {where_site_clause}
    ORDER BY s.id ASC, (COALESCE(i.total_inward, 0) - COALESCE(c.total_consumed, 0)) ASC, m.name ASC
    """
    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]

    for r in rows:
        bal = r["balance_stock"]
        inw = r["total_inward"]
        cons = r["total_consumed"]
        if inw > 0 and bal <= 0:
            r["status"] = "out_of_stock"
            r["status_label"] = "Out of Stock"
            r["status_color"] = "red"
        elif inw == 0 and cons > 0:
            r["status"] = "untracked_inward"
            r["status_label"] = "Usage without Inward"
            r["status_color"] = "yellow"
        elif inw > 0 and bal <= max(5, inw * 0.15):
            r["status"] = "low_stock"
            r["status_label"] = "Low Stock"
            r["status_color"] = "amber"
        else:
            r["status"] = "healthy"
            r["status_label"] = "In Stock"
            r["status_color"] = "green"

        if inw > 0:
            r["percent_remaining"] = max(0, min(100, round((bal / inw) * 100, 1)))
        else:
            r["percent_remaining"] = 0

    conn.close()
    return rows

def get_material_stock_ledger(site_id, material_id):
    """
    Returns full chronological ledger of all inward deliveries and daily consumption
    for a single material on a specific site, with running balance at every transaction.
    """
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, inward_date as event_date, quantity, challan_no as ref_no, 
               supplier as source_person, remarks, 'INWARD' as event_type, created_at
        FROM material_inward
        WHERE site_id = ? AND material_id = ?
    """, (site_id, material_id))
    inwards = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
        SELECT id, usage_date as event_date, quantity, purpose as ref_no, 
               entered_by as source_person, remarks, 'OUTWARD' as event_type, created_at
        FROM daily_consumption
        WHERE site_id = ? AND material_id = ?
    """, (site_id, material_id))
    consumptions = [dict(r) for r in cursor.fetchall()]

    cursor.execute("SELECT id, name, code, supervisor, incharge FROM sites WHERE id = ?", (site_id,))
    site_row = cursor.fetchone()
    site_info = dict(site_row) if site_row else {}

    cursor.execute("SELECT id, name, unit, rate, category, image_url FROM materials WHERE id = ?", (material_id,))
    mat_row = cursor.fetchone()
    mat_info = dict(mat_row) if mat_row else {}

    conn.close()

    all_events = []
    for item in inwards:
        all_events.append({
            "id": item["id"],
            "date": item["event_date"],
            "type": "INWARD",
            "type_label": "🟢 Inward",
            "qty": item["quantity"],
            "signed_qty": item["quantity"],
            "ref": item["ref_no"] or "Challan / Office Dispatch",
            "person": item["source_person"] or "Owner / Head Office",
            "remarks": item["remarks"] or "",
            "created_at": item["created_at"]
        })

    for item in consumptions:
        all_events.append({
            "id": item["id"],
            "date": item["event_date"],
            "type": "OUTWARD",
            "type_label": "🔴 Daily Use",
            "qty": item["quantity"],
            "signed_qty": -item["quantity"],
            "ref": item["ref_no"] or "Daily Usage",
            "person": item["source_person"] or site_info.get("supervisor", "Supervisor"),
            "remarks": item["remarks"] or "",
            "created_at": item["created_at"]
        })

    # Sort chronologically by date ASC, INWARD first on same date, then id ASC
    all_events.sort(key=lambda x: (x["date"], 0 if x["type"] == "INWARD" else 1, x["id"]))

    running_bal = 0.0
    for ev in all_events:
        running_bal += ev["signed_qty"]
        ev["running_balance"] = round(running_bal, 2)

    total_inward = sum(e["qty"] for e in all_events if e["type"] == "INWARD")
    total_consumed = sum(e["qty"] for e in all_events if e["type"] == "OUTWARD")
    balance_stock = round(total_inward - total_consumed, 2)

    return {
        "site": site_info,
        "material": mat_info,
        "total_inward": total_inward,
        "total_consumed": total_consumed,
        "balance_stock": balance_stock,
        "events": all_events
    }

def get_all_sites_stock_overview():
    """
    Returns high-level summary cards and site-wise aggregates.
    """
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT 
            COALESCE(SUM(i.quantity), 0) as grand_inward_units,
            COALESCE(COUNT(DISTINCT i.site_id), 0) as sites_with_inward
        FROM material_inward i
    """)
    inw_stat = dict(cursor.fetchone())

    cursor.execute("""
        SELECT 
            COALESCE(SUM(c.quantity), 0) as grand_consumed_units,
            COALESCE(COUNT(DISTINCT c.site_id), 0) as sites_with_consumption
        FROM daily_consumption c
    """)
    cons_stat = dict(cursor.fetchone())

    sites = get_all_sites()
    
    # Per site aggregates
    cursor.execute("""
        SELECT 
            s.id as site_id,
            COALESCE(i.site_inward_units, 0) as inward_units,
            COALESCE(c.site_consumed_units, 0) as consumed_units,
            (COALESCE(i.site_inward_units, 0) - COALESCE(c.site_consumed_units, 0)) as balance_units,
            COALESCE(i.inward_items_count, 0) as inward_items_count,
            COALESCE(c.consumed_items_count, 0) as consumed_items_count
        FROM sites s
        LEFT JOIN (
            SELECT site_id, SUM(quantity) as site_inward_units, COUNT(DISTINCT material_id) as inward_items_count
            FROM material_inward
            GROUP BY site_id
        ) i ON s.id = i.site_id
        LEFT JOIN (
            SELECT site_id, SUM(quantity) as site_consumed_units, COUNT(DISTINCT material_id) as consumed_items_count
            FROM daily_consumption
            GROUP BY site_id
        ) c ON s.id = c.site_id
        ORDER BY s.id ASC
    """)
    site_stats_map = {r["site_id"]: dict(r) for r in cursor.fetchall()}
    conn.close()

    site_cards = []
    for s in sites:
        st = site_stats_map.get(s["id"], {
            "inward_units": 0, "consumed_units": 0, "balance_units": 0,
            "inward_items_count": 0, "consumed_items_count": 0
        })
        site_cards.append({
            "id": s["id"],
            "code": s["code"],
            "name": s["name"],
            "location": s.get("location", ""),
            "supervisor": s.get("supervisor", ""),
            "contact": s.get("contact", ""),
            **st
        })

    return {
        "grand_inward_units": round(inw_stat.get("grand_inward_units", 0), 2),
        "grand_consumed_units": round(cons_stat.get("grand_consumed_units", 0), 2),
        "grand_balance_units": round(inw_stat.get("grand_inward_units", 0) - cons_stat.get("grand_consumed_units", 0), 2),
        "sites_with_stock": inw_stat.get("sites_with_inward", 0),
        "site_cards": site_cards
    }


# ==========================================
# GPS ATTENDANCE SYSTEM - DATABASE FUNCTIONS
# ==========================================

def init_gps_tables():
    """
    Creates GPS attendance tables if they don't already exist.
    Called on every app startup via init_db().
    """
    conn = get_db()
    cursor = conn.cursor()

    # 1. Add GPS lat/lng columns to sites table if missing
    cursor.execute("PRAGMA table_info(sites)")
    site_cols = [r[1] for r in cursor.fetchall()]
    if "latitude" not in site_cols:
        cursor.execute("ALTER TABLE sites ADD COLUMN latitude REAL")
    if "longitude" not in site_cols:
        cursor.execute("ALTER TABLE sites ADD COLUMN longitude REAL")
    if "geo_radius" not in site_cols:
        cursor.execute("ALTER TABLE sites ADD COLUMN geo_radius INTEGER DEFAULT 500")

    # 2. Workers table: individual worker profiles per site
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS site_workers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'Helper',
        phone TEXT,
        worker_token TEXT UNIQUE NOT NULL,
        is_active INTEGER DEFAULT 1,
        last_active TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
    );
    """)

    # Migration for site_workers: last_active if missing
    cursor.execute("PRAGMA table_info(site_workers)")
    worker_cols = [r[1] for r in cursor.fetchall()]
    if "last_active" not in worker_cols:
        cursor.execute("ALTER TABLE site_workers ADD COLUMN last_active TEXT")

    # 3. GPS Attendance log: check-in / check-out events
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS geo_attendance (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        worker_id INTEGER NOT NULL,
        site_id INTEGER NOT NULL,
        att_date TEXT NOT NULL,
        check_in_time TEXT,
        check_out_time TEXT,
        total_minutes INTEGER DEFAULT 0,
        status TEXT DEFAULT 'absent',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(worker_id) REFERENCES site_workers(id) ON DELETE CASCADE,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
        UNIQUE(worker_id, att_date)
    );
    """)

    # 4. Live location pings from worker devices
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS worker_location_pings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        worker_id INTEGER NOT NULL,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        distance_meters REAL,
        is_on_site INTEGER DEFAULT 0,
        nearest_point_name TEXT,
        ping_time TEXT NOT NULL,
        FOREIGN KEY(worker_id) REFERENCES site_workers(id) ON DELETE CASCADE
    );
    """)

    # Migration for worker_location_pings: nearest_point_name if missing
    cursor.execute("PRAGMA table_info(worker_location_pings)")
    ping_cols = [r[1] for r in cursor.fetchall()]
    if "nearest_point_name" not in ping_cols:
        cursor.execute("ALTER TABLE worker_location_pings ADD COLUMN nearest_point_name TEXT")

    # Migration for geo_attendance: photo_url if missing
    cursor.execute("PRAGMA table_info(geo_attendance)")
    geo_cols = [r[1] for r in cursor.fetchall()]
    if "photo_url" not in geo_cols:
        cursor.execute("ALTER TABLE geo_attendance ADD COLUMN photo_url TEXT")

    # 5. Multi-location sub-points per site (e.g. Siwan 4-5 points: Pump House, Tank, Ward 4 Pipeline, etc.)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS site_geo_points (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        point_name TEXT NOT NULL,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        radius_meters INTEGER DEFAULT 300,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
    );
    """)

    # 6. Daily active work wards selected by supervisor for geofencing
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_site_active_wards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        work_date TEXT NOT NULL,
        active_point_ids TEXT NOT NULL,
        active_ward_names TEXT,
        updated_by TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(site_id, work_date)
    );
    """)

    # 7. DPR (Daily Progress Report) - Jal Jeevan Mission physical progress
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_progress_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        report_date TEXT NOT NULL,
        ward_no TEXT,
        pipe_laying_meters REAL DEFAULT 0,
        fhtc_connections INTEGER DEFAULT 0,
        boring_depth_feet REAL DEFAULT 0,
        road_restoration_meters REAL DEFAULT 0,
        civil_stage TEXT,
        work_description TEXT,
        supervisor_name TEXT,
        supervisor_phone TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE,
        UNIQUE(site_id, report_date)
    );
    """)

    # 7.1 Detailed DPR Work Entries (Excel-format table matching JJM register)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS dpr_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        report_date TEXT NOT NULL,
        ward_no TEXT,
        work_details TEXT,
        work_location TEXT,
        workmen_name TEXT,
        mobile_no TEXT,
        work_area TEXT,
        sub_ward_no TEXT,
        work_activity TEXT,
        remark TEXT,
        supervisor_name TEXT,
        supervisor_phone TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
    );
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_dpr_entries_site_date ON dpr_entries(site_id, report_date);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_dpr_entries_date ON dpr_entries(report_date);")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_dpr_sheets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        report_date TEXT NOT NULL,
        supervisor_name TEXT,
        supervisor_phone TEXT,
        sub_supervisor_name TEXT,
        sub_supervisor_phone TEXT,
        rows_json TEXT,
        new_connection TEXT,
        connection_repairing TEXT,
        motor_starter_repair TEXT,
        main_pipe_repairing TEXT,
        new_motor_starter TEXT,
        other_work TEXT,
        status TEXT DEFAULT 'submitted',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(site_id, report_date)
    );
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_daily_dpr_sheets_date ON daily_dpr_sheets(report_date);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_daily_dpr_sheets_site_date ON daily_dpr_sheets(site_id, report_date);")

    # 8. Silent Supervisor & Site Incharge Location Tracking Logs
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS supervisor_location_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        supervisor_name TEXT,
        supervisor_phone TEXT,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        accuracy REAL DEFAULT 0,
        distance_meters REAL,
        is_on_site INTEGER DEFAULT 0,
        nearest_point_name TEXT,
        page_source TEXT,
        ping_time TEXT NOT NULL,
        ping_date TEXT NOT NULL,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
    );
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_sup_logs_site_date ON supervisor_location_logs(site_id, ping_date);")

    # Strict Privacy Shield: Never persist owner / Sandip Kumar in supervisor tracking logs
    cursor.execute("DELETE FROM supervisor_location_logs WHERE supervisor_phone LIKE '%9835180075%' OR supervisor_name LIKE '%Sandip%'")
    cursor.execute("DELETE FROM site_workers WHERE phone LIKE '%9835180075%' OR name LIKE '%Sandip%'")

    conn.commit()
    conn.close()


def haversine_distance(lat1, lon1, lat2, lon2):
    """
    Returns distance in metres between two GPS coordinates.
    Uses Haversine formula.
    """
    import math
    R = 6371000.0  # Earth radius in metres
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def get_worker_by_token(token):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT w.*, s.name as site_name, s.code as site_code,
               s.latitude as site_lat, s.longitude as site_lng,
               s.geo_radius as site_radius
        FROM site_workers w
        JOIN sites s ON w.site_id = s.id
        WHERE w.worker_token = ? AND w.is_active = 1
    """, (token,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_worker_by_id(worker_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT w.*, s.name as site_name, s.code as site_code,
               s.latitude as site_lat, s.longitude as site_lng,
               s.geo_radius as site_radius
        FROM site_workers w
        JOIN sites s ON w.site_id = s.id
        WHERE w.id = ?
    """, (worker_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_workers_for_site(site_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT w.*, s.name as site_name
        FROM site_workers w
        JOIN sites s ON w.site_id = s.id
        WHERE w.site_id = ? AND w.is_active = 1
        ORDER BY w.role, w.name
    """, (site_id,))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_all_workers():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT w.*, s.name as site_name, s.code as site_code
        FROM site_workers w
        JOIN sites s ON w.site_id = s.id
        WHERE w.is_active = 1
        ORDER BY s.name, w.role, w.name
    """)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def add_worker(site_id, name, role, phone=""):
    import uuid
    token = uuid.uuid4().hex
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO site_workers (site_id, name, role, phone, worker_token)
        VALUES (?, ?, ?, ?, ?)
    """, (site_id, name, role, phone, token))
    worker_id = cursor.lastrowid
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return worker_id, token


def get_or_create_worker(site_id, name, role, phone=""):
    """
    Finds existing worker by phone+site or name+site, or creates a new worker profile.
    Saves phone and role.
    """
    import uuid
    conn = get_db()
    cursor = conn.cursor()
    
    worker = None
    if phone:
        cursor.execute("SELECT * FROM site_workers WHERE phone = ? AND site_id = ? AND is_active = 1", (phone, site_id))
        row = cursor.fetchone()
        if row:
            worker = dict(row)

    if not worker:
        cursor.execute("SELECT * FROM site_workers WHERE LOWER(name) = LOWER(?) AND site_id = ? AND is_active = 1", (name.strip(), site_id))
        row = cursor.fetchone()
        if row:
            worker = dict(row)

    if worker:
        # Update phone or role if provided
        cursor.execute("UPDATE site_workers SET phone = ?, role = ? WHERE id = ?", (phone or worker.get("phone", ""), role or worker.get("role", "Helper"), worker["id"]))
        conn.commit()
        cursor.execute("""
            SELECT w.*, s.name as site_name, s.code as site_code, s.latitude as site_lat, s.longitude as site_lng, s.geo_radius as site_radius
            FROM site_workers w
            JOIN sites s ON w.site_id = s.id
            WHERE w.id = ?
        """, (worker["id"],))
        res = dict(cursor.fetchone())
        conn.close()
        return res
    else:
        token = uuid.uuid4().hex
        cursor.execute("""
            INSERT INTO site_workers (site_id, name, role, phone, worker_token)
            VALUES (?, ?, ?, ?, ?)
        """, (site_id, name.strip(), role, phone, token))
        wid = cursor.lastrowid
        conn.commit()
        cursor.execute("""
            SELECT w.*, s.name as site_name, s.code as site_code, s.latitude as site_lat, s.longitude as site_lng, s.geo_radius as site_radius
            FROM site_workers w
            JOIN sites s ON w.site_id = s.id
            WHERE w.id = ?
        """, (wid,))
        res = dict(cursor.fetchone())
        conn.close()
        return res


def get_worker_attendance_history(worker_id, limit=30):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.*, s.name as site_name
        FROM geo_attendance a
        JOIN sites s ON a.site_id = s.id
        WHERE a.worker_id = ?
        ORDER BY a.att_date DESC
        LIMIT ?
    """, (worker_id, limit))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_worker_today_status(worker_id):
    import datetime as dt
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM geo_attendance WHERE worker_id = ? AND att_date = ?
    """, (worker_id, today))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def delete_worker(worker_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE site_workers SET is_active = 0 WHERE id = ?", (worker_id,))
    conn.commit()
    conn.close()
    _notify_cloud_backup()

def reset_today_attendance(date_str, site_id=None):
    """
    Resets GPS trial attendance records for the given date.
    Clears ONLY geo_attendance (preserves official manual daily_manpower sheet).
    """
    conn = get_db()
    cursor = conn.cursor()
    if site_id:
        cursor.execute("DELETE FROM geo_attendance WHERE att_date = ? AND site_id = ?", (date_str, site_id))
    else:
        cursor.execute("DELETE FROM geo_attendance WHERE att_date = ?", (date_str,))
    conn.commit()
    conn.close()
    return True


def reset_all_workers(site_id=None):
    """
    Deactivates all workers (or all workers of a specific site) by setting is_active = 0.
    """
    conn = get_db()
    cursor = conn.cursor()
    if site_id:
        cursor.execute("UPDATE site_workers SET is_active = 0 WHERE site_id = ?", (site_id,))
    else:
        cursor.execute("UPDATE site_workers SET is_active = 0")
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return True


# ==========================================
# MULTI-POINT GPS SUB-LOCATIONS (WIDE RADIUS WORK)
# ==========================================

def get_site_geo_points(site_id):
    """
    Returns all sub-location GPS points configured for a site
    (e.g. Siwan 4-5 points: Pump House, Tank, Ward 4 Pipeline, Store, etc.)
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM site_geo_points
        WHERE site_id = ?
        ORDER BY id ASC
    """, (site_id,))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def add_site_geo_point(site_id, point_name, latitude, longitude, radius_meters=1000):
    """
    Adds a new GPS sub-location point for a site with customized geofence radius (default 1 KM / 1000m).
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO site_geo_points (site_id, point_name, latitude, longitude, radius_meters)
        VALUES (?, ?, ?, ?, ?)
    """, (site_id, point_name.strip(), float(latitude), float(longitude), int(radius_meters)))
    pid = cursor.lastrowid
    conn.commit()
    conn.close()
    return pid


def get_site_geo_point(point_id):
    """
    Returns single GPS sub-location point by ID.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM site_geo_points WHERE id = ?", (point_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def delete_site_geo_point(point_id):
    """
    Removes a GPS sub-location point.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM site_geo_points WHERE id = ?", (point_id,))
    conn.commit()
    conn.close()
    return True


def get_geo_points_counts_by_site():
    """
    Returns a dict mapping site_id -> count of configured geo-points.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT site_id, COUNT(*) as cnt
        FROM site_geo_points
        GROUP BY site_id
    """)
    res = {r["site_id"]: r["cnt"] for r in cursor.fetchall()}
    conn.close()
    return res


# ==========================================
# DAILY ACTIVE WARDS SELECTION (SUPERVISOR CONTROL)
# ==========================================

def set_daily_active_wards(site_id, work_date, active_point_ids, active_ward_names="", updated_by="Supervisor"):
    """
    Sets today's active work wards / points for a site.
    active_point_ids: comma-separated string e.g. "1,2" or "all"
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO daily_site_active_wards (site_id, work_date, active_point_ids, active_ward_names, updated_by, updated_at)
        VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(site_id, work_date) DO UPDATE SET
            active_point_ids = excluded.active_point_ids,
            active_ward_names = excluded.active_ward_names,
            updated_by = excluded.updated_by,
            updated_at = CURRENT_TIMESTAMP
    """, (int(site_id), str(work_date), str(active_point_ids).strip(), str(active_ward_names).strip(), str(updated_by).strip()))
    conn.commit()
    conn.close()
    return True


def get_daily_active_wards(site_id, work_date):
    """
    Returns active ward configuration for a site on a specific date.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM daily_site_active_wards
        WHERE site_id = ? AND work_date = ?
    """, (int(site_id), str(work_date)))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


# ==========================================
# DAILY PROGRESS REPORT (DPR) - JAL JEEVAN MISSION
# ==========================================

def save_dpr(site_id, report_date, ward_no="", pipe_laying_meters=0.0, fhtc_connections=0,
             boring_depth_feet=0.0, road_restoration_meters=0.0, civil_stage="",
             work_description="", supervisor_name="", supervisor_phone=""):
    """
    Saves or updates daily work progress report (DPR) for a site and date.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO daily_progress_reports (
            site_id, report_date, ward_no, pipe_laying_meters, fhtc_connections,
            boring_depth_feet, road_restoration_meters, civil_stage,
            work_description, supervisor_name, supervisor_phone, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(site_id, report_date) DO UPDATE SET
            ward_no = excluded.ward_no,
            pipe_laying_meters = excluded.pipe_laying_meters,
            fhtc_connections = excluded.fhtc_connections,
            boring_depth_feet = excluded.boring_depth_feet,
            road_restoration_meters = excluded.road_restoration_meters,
            civil_stage = excluded.civil_stage,
            work_description = excluded.work_description,
            supervisor_name = excluded.supervisor_name,
            supervisor_phone = excluded.supervisor_phone,
            updated_at = CURRENT_TIMESTAMP
    """, (
        int(site_id), str(report_date), str(ward_no or "").strip(),
        float(pipe_laying_meters or 0), int(fhtc_connections or 0),
        float(boring_depth_feet or 0), float(road_restoration_meters or 0),
        str(civil_stage or "").strip(), str(work_description or "").strip(),
        str(supervisor_name or "").strip(), str(supervisor_phone or "").strip()
    ))
    conn.commit()
    conn.close()
    return True


def get_dpr(site_id, report_date):
    """
    Returns single DPR for site and date.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT d.*, s.name as site_name, s.code as site_code, s.location as site_location
        FROM daily_progress_reports d
        JOIN sites s ON d.site_id = s.id
        WHERE d.site_id = ? AND d.report_date = ?
    """, (int(site_id), str(report_date)))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_dpr_list(site_id=None, date_from=None, date_to=None, limit=100):
    """
    Returns list of DPR entries with optional site and date filters.
    """
    conn = get_db()
    cursor = conn.cursor()
    query = """
        SELECT d.*, s.name as site_name, s.code as site_code, s.location as site_location
        FROM daily_progress_reports d
        JOIN sites s ON d.site_id = s.id
        WHERE 1=1
    """
    params = []
    if site_id:
        query += " AND d.site_id = ?"
        params.append(int(site_id))
    if date_from:
        query += " AND d.report_date >= ?"
        params.append(str(date_from))
    if date_to:
        query += " AND d.report_date <= ?"
        params.append(str(date_to))
    
    query += " ORDER BY d.report_date DESC, d.id DESC LIMIT ?"
    params.append(limit)

    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_dpr_summary_stats(report_date=None):
    """
    Returns aggregated metrics for DPR on a specific date (or overall if None).
    """
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT 
            COALESCE(SUM(pipe_laying_meters), 0) as total_pipe,
            COALESCE(SUM(fhtc_connections), 0) as total_fhtc,
            COALESCE(SUM(boring_depth_feet), 0) as total_boring,
            COALESCE(SUM(road_restoration_meters), 0) as total_road,
            COUNT(DISTINCT site_id) as total_active_sites,
            COUNT(*) as total_dpr_count
        FROM daily_progress_reports
    """)
    overall = dict(cursor.fetchone() or {})

    today_stats = {"pipe": 0, "fhtc": 0, "boring": 0, "road": 0, "sites_reported": 0}
    if report_date:
        cursor.execute("""
            SELECT 
                COALESCE(SUM(pipe_laying_meters), 0) as pipe,
                COALESCE(SUM(fhtc_connections), 0) as fhtc,
                COALESCE(SUM(boring_depth_feet), 0) as boring,
                COALESCE(SUM(road_restoration_meters), 0) as road,
                COUNT(DISTINCT site_id) as sites_reported
            FROM daily_progress_reports
            WHERE report_date = ?
        """, (str(report_date),))
        row = cursor.fetchone()
        if row:
            today_stats = dict(row)

    conn.close()
    return {
        "overall": overall,
        "today": today_stats
    }


# ==========================================
# 7.1 DETAILED DPR WORK ENTRIES (EXCEL-FORMAT)
# ==========================================

def add_dpr_entry(site_id, report_date, ward_no="", work_details="", work_location="",
                  workmen_name="", mobile_no="", work_area="", sub_ward_no="",
                  work_activity="", remark="", supervisor_name="", supervisor_phone=""):
    """Adds a new line-item in the DPR work register."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO dpr_entries (
            site_id, report_date, ward_no, work_details, work_location,
            workmen_name, mobile_no, work_area, sub_ward_no, work_activity,
            remark, supervisor_name, supervisor_phone, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
    """, (
        int(site_id), str(report_date), str(ward_no or "").strip(),
        str(work_details or "").strip(), str(work_location or "").strip(),
        str(workmen_name or "").strip(), str(mobile_no or "").strip(),
        str(work_area or "").strip(), str(sub_ward_no or ward_no or "").strip(),
        str(work_activity or "").strip(), str(remark or "").strip(),
        str(supervisor_name or "").strip(), str(supervisor_phone or "").strip()
    ))
    entry_id = cursor.lastrowid
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return get_dpr_entry_by_id(entry_id)


def update_dpr_entry(entry_id, ward_no="", work_details="", work_location="",
                     workmen_name="", mobile_no="", work_area="", sub_ward_no="",
                     work_activity="", remark="", supervisor_name="", supervisor_phone=""):
    """Updates an existing DPR line item."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE dpr_entries SET
            ward_no = ?,
            work_details = ?,
            work_location = ?,
            workmen_name = ?,
            mobile_no = ?,
            work_area = ?,
            sub_ward_no = ?,
            work_activity = ?,
            remark = ?,
            supervisor_name = COALESCE(NULLIF(?, ''), supervisor_name),
            supervisor_phone = COALESCE(NULLIF(?, ''), supervisor_phone),
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (
        str(ward_no or "").strip(), str(work_details or "").strip(),
        str(work_location or "").strip(), str(workmen_name or "").strip(),
        str(mobile_no or "").strip(), str(work_area or "").strip(),
        str(sub_ward_no or ward_no or "").strip(), str(work_activity or "").strip(),
        str(remark or "").strip(), str(supervisor_name or "").strip(),
        str(supervisor_phone or "").strip(), int(entry_id)
    ))
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return get_dpr_entry_by_id(entry_id)


def delete_dpr_entry(entry_id):
    """Deletes a DPR line item."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM dpr_entries WHERE id = ?", (int(entry_id),))
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return affected > 0


def get_dpr_entry_by_id(entry_id):
    """Fetches single DPR entry by ID with site info."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT e.*, s.name as site_name, s.code as site_code, s.location as site_location
        FROM dpr_entries e
        JOIN sites s ON e.site_id = s.id
        WHERE e.id = ?
    """, (int(entry_id),))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_dpr_entries(site_id=None, report_date=None, search=None, limit=500):
    """
    Returns list of DPR work entries with site and date filtering and keyword search.
    """
    conn = get_db()
    cursor = conn.cursor()
    query = """
        SELECT e.*, s.name as site_name, s.code as site_code, s.location as site_location
        FROM dpr_entries e
        JOIN sites s ON e.site_id = s.id
        WHERE 1=1
    """
    params = []
    if site_id:
        query += " AND e.site_id = ?"
        params.append(int(site_id))
    if report_date:
        query += " AND e.report_date = ?"
        params.append(str(report_date))
    if search:
        kw = f"%{search.strip().lower()}%"
        query += """ AND (
            LOWER(e.ward_no) LIKE ? OR
            LOWER(e.work_details) LIKE ? OR
            LOWER(e.work_location) LIKE ? OR
            LOWER(e.workmen_name) LIKE ? OR
            LOWER(e.mobile_no) LIKE ? OR
            LOWER(e.work_area) LIKE ? OR
            LOWER(e.work_activity) LIKE ? OR
            LOWER(e.remark) LIKE ? OR
            LOWER(s.name) LIKE ?
        )"""
        params.extend([kw] * 9)

    query += " ORDER BY e.report_date DESC, e.site_id ASC, e.id ASC LIMIT ?"
    params.append(limit)

    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_dpr_stats(report_date=None, site_id=None):
    """Returns aggregated stats for DPR dashboard."""
    conn = get_db()
    cursor = conn.cursor()
    query = """
        SELECT 
            COUNT(*) as total_entries,
            COUNT(DISTINCT workmen_name) as total_workmen,
            COUNT(DISTINCT ward_no) as total_wards,
            COUNT(DISTINCT site_id) as total_sites
        FROM dpr_entries
        WHERE 1=1
    """
    params = []
    if report_date:
        query += " AND report_date = ?"
        params.append(str(report_date))
    if site_id:
        query += " AND site_id = ?"
        params.append(int(site_id))
    cursor.execute(query, params)
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else {"total_entries": 0, "total_workmen": 0, "total_wards": 0, "total_sites": 0}


def calculate_worker_site_proximity(site_id, lat, lng, default_site_lat=None, default_site_lng=None, default_radius=1000, work_date=None):
    """
    Calculates proximity of worker (lat, lng) against all sub-location points of the site.
    - If supervisor has selected active ward(s) for today (work_date), evaluates ONLY against those active wards!
    - If worker is within radius of ANY active point (Ward 1/2/3, Tank, etc.), is_on_site = True!
    - Defaults to 1000m (1 KM) geofence radius.
    - Returns (min_distance, is_on_site, nearest_point_name, effective_radius, all_points_summary)
    """
    import datetime as dt
    if not work_date:
        ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
        work_date = ist_now.strftime("%Y-%m-%d")

    all_points = get_site_geo_points(site_id)
    active_record = get_daily_active_wards(site_id, work_date)
    points = all_points

    if active_record and active_record.get("active_point_ids"):
        raw_ids = active_record["active_point_ids"].strip()
        if raw_ids != "all":
            active_ids = set()
            for x in raw_ids.split(","):
                if x.strip().isdigit():
                    active_ids.add(int(x.strip()))
            if active_ids:
                filtered = [p for p in all_points if p["id"] in active_ids]
                if filtered:
                    points = filtered

    candidates = []

    # 1. Add sub-points
    for pt in points:
        candidates.append({
            "id": pt["id"],
            "name": pt["point_name"],
            "lat": float(pt["latitude"]),
            "lng": float(pt["longitude"]),
            "radius": int(pt.get("radius_meters") or default_radius or 1000)
        })

    # 2. Add main site GPS if configured and either no active record or set to 'all' or no candidate points
    if not candidates or not active_record or (active_record and active_record.get("active_point_ids") == "all"):
        if default_site_lat and default_site_lng:
            candidates.append({
                "id": 0,
                "name": "Main Center",
                "lat": float(default_site_lat),
                "lng": float(default_site_lng),
                "radius": int(default_radius or 1000)
            })

    if not candidates:
        return 99999.0, False, "GPS Not Set", int(default_radius or 1000), []

    evaluated = []
    for c in candidates:
        dist = haversine_distance(lat, lng, c["lat"], c["lng"])
        is_in = (dist <= c["radius"])
        evaluated.append({
            "id": c.get("id"),
            "name": c["name"],
            "distance": round(dist, 1),
            "radius": c["radius"],
            "is_within": is_in,
            "lat": c["lat"],
            "lng": c["lng"]
        })

    # Sort by closest distance
    evaluated.sort(key=lambda x: x["distance"])
    closest = evaluated[0]

    # Check if worker is inside ANY of the candidate points
    inside_point = next((p for p in evaluated if p["is_within"]), None)
    if inside_point:
        return inside_point["distance"], True, inside_point["name"], inside_point["radius"], evaluated
    else:
        return closest["distance"], False, closest["name"], closest["radius"], evaluated


def process_location_ping(worker_id, site_id, lat, lng, site_lat=None, site_lng=None, radius=1000):
    """
    Called when a worker sends a location ping.
    - Supports multi-point GPS coordinates for wide-radius sites
    - Evaluates against supervisor's selected active wards for today
    - Calculates distance from closest sub-point
    - Marks check-in if within radius of ANY active site point and not already checked in today
    - Marks check-out if outside all points and currently checked in
    - Returns dict with status info
    """
    import datetime as dt

    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")
    now_str = ist_now.strftime("%Y-%m-%d %H:%M:%S")

    distance, is_on_site, nearest_point, eff_radius, _ = calculate_worker_site_proximity(
        site_id, lat, lng, default_site_lat=site_lat, default_site_lng=site_lng, default_radius=radius, work_date=today
    )

    conn = get_db()
    cursor = conn.cursor()

    # Save location ping with lat, lng, nearest_point_name
    cursor.execute("""
        INSERT INTO worker_location_pings (worker_id, latitude, longitude, distance_meters, is_on_site, nearest_point_name, ping_time)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (worker_id, lat, lng, round(distance, 1), 1 if is_on_site else 0, nearest_point, now_str))

    # Fetch or create today's attendance record
    cursor.execute("""
        SELECT * FROM geo_attendance WHERE worker_id = ? AND att_date = ?
    """, (worker_id, today))
    att = cursor.fetchone()
    att = dict(att) if att else None

    action = "ping"
    if not att:
        # No record yet for today
        if is_on_site:
            cursor.execute("""
                INSERT INTO geo_attendance (worker_id, site_id, att_date, check_in_time, status)
                VALUES (?, ?, ?, ?, 'present')
            """, (worker_id, site_id, today, now_str))
            action = "checked_in"
        else:
            cursor.execute("""
                INSERT INTO geo_attendance (worker_id, site_id, att_date, status)
                VALUES (?, ?, ?, 'absent')
            """, (worker_id, site_id, today))
    else:
        # Record exists
        if is_on_site and att["status"] == "absent":
            # Worker arrived – check in
            cursor.execute("""
                UPDATE geo_attendance SET check_in_time = ?, status = 'present'
                WHERE worker_id = ? AND att_date = ?
            """, (now_str, worker_id, today))
            action = "checked_in"
        elif not is_on_site and att["status"] == "present" and att["check_in_time"] and not att["check_out_time"]:
            # Auto-checkout rule: Only checkout if time is at or after 5:00 PM (17:00 IST)
            is_after_5pm = (ist_now.hour >= 17)
            if is_after_5pm:
                # Worker left after 5:00 PM -> auto check out, compute minutes
                try:
                    cin = dt.datetime.strptime(att["check_in_time"], "%Y-%m-%d %H:%M:%S")
                    minutes = int((ist_now - cin).total_seconds() / 60)
                except Exception:
                    minutes = 0
                cursor.execute("""
                    UPDATE geo_attendance
                    SET check_out_time = ?, total_minutes = ?, status = 'left'
                    WHERE worker_id = ? AND att_date = ?
                """, (now_str, max(0, minutes), worker_id, today))
                action = "checked_out"
            else:
                # Before 5:00 PM -> worker is temporarily outside work area (tea, lunch, shifting materials)
                # Keep status as 'present' and do not check out prematurely
                action = "temporarily_off_site"

    conn.commit()
    conn.close()

    return {
        "distance_m": round(distance, 1),
        "is_on_site": is_on_site,
        "nearest_point_name": nearest_point,
        "lat": lat,
        "lng": lng,
        "action": action,
        "timestamp": now_str
    }


def auto_checkout_workers_after_5pm(att_date=None):
    """
    Automatic 5:00 PM+ Exit Analyzer:
    Checks out any worker who has left their work location after 5:00 PM (17:00 IST).
    - If current time is < 17:00 IST for today's date, does nothing (preserves active work hours).
    - Finds all workers who checked in (status = 'present', check_in_time set, check_out_time empty).
    - Checks their latest location ping in worker_location_pings:
      * If ping is outside work site (is_on_site = 0):
        Automatically checks them out with check_out_time = ping_time (or now_str if ping was after 5pm),
        computes total_minutes, and sets status = 'left'.
    Returns count of workers auto-checked out.
    """
    import datetime as dt
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    now_str = ist_now.strftime("%Y-%m-%d %H:%M:%S")
    today = ist_now.strftime("%Y-%m-%d")

    target_date = att_date or today

    # Only run auto-checkout if target date is a previous date, or if today and time is >= 17:00 IST
    if target_date == today and ist_now.hour < 17:
        return 0

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT a.id, a.worker_id, a.site_id, a.check_in_time, a.status
        FROM geo_attendance a
        WHERE a.att_date = ? AND a.status = 'present' AND a.check_in_time IS NOT NULL AND (a.check_out_time IS NULL OR a.check_out_time = '')
    """, (target_date,))
    active_rows = [dict(r) for r in cursor.fetchall()]

    checked_out_count = 0
    for row in active_rows:
        wid = row["worker_id"]
        cursor.execute("""
            SELECT latitude, longitude, distance_meters, is_on_site, ping_time
            FROM worker_location_pings
            WHERE worker_id = ?
            ORDER BY id DESC LIMIT 1
        """, (wid,))
        last_ping = cursor.fetchone()
        last_ping = dict(last_ping) if last_ping else None

        should_checkout = False
        checkout_timestamp = now_str

        if last_ping:
            if last_ping.get("is_on_site") == 0:
                should_checkout = True
                ping_time = last_ping.get("ping_time")
                if ping_time:
                    try:
                        p_dt = dt.datetime.strptime(ping_time, "%Y-%m-%d %H:%M:%S")
                        if p_dt.hour >= 17:
                            checkout_timestamp = ping_time
                    except Exception:
                        pass
        elif target_date != today:
            should_checkout = True
            checkout_timestamp = f"{target_date} 17:00:00"

        if should_checkout:
            try:
                cin = dt.datetime.strptime(row["check_in_time"], "%Y-%m-%d %H:%M:%S")
                cout = dt.datetime.strptime(checkout_timestamp, "%Y-%m-%d %H:%M:%S")
                minutes = int((cout - cin).total_seconds() / 60)
            except Exception:
                minutes = 0

            cursor.execute("""
                UPDATE geo_attendance
                SET check_out_time = ?, total_minutes = ?, status = 'left'
                WHERE id = ?
            """, (checkout_timestamp, max(0, minutes), row["id"]))
            checked_out_count += 1

    conn.commit()
    conn.close()
    return checked_out_count


def get_geo_attendance_today(date_str=None):
    """
    Returns today's GPS attendance status for all workers across all sites.
    Includes exact last_lat, last_lng, last_dist, last_point_name, last_ping.
    """
    import datetime as dt
    if not date_str:
        ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
        date_str = ist_now.strftime("%Y-%m-%d")

    # Automatically check out any workers who exited their work location after 5:00 PM
    try:
        auto_checkout_workers_after_5pm(date_str)
    except Exception:
        pass

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT w.id as worker_id, w.name as worker_name, w.role, w.phone, w.worker_token,
               s.id as site_id, s.name as site_name, s.code as site_code,
               a.check_in_time, a.check_out_time, a.total_minutes,
               a.status as att_status,
               a.photo_url,
               p.latitude as last_lat, p.longitude as last_lng,
               p.distance_meters as last_dist, p.ping_time as last_ping,
               p.is_on_site as last_on_site,
               p.nearest_point_name as last_point_name
        FROM site_workers w
        JOIN sites s ON w.site_id = s.id
        LEFT JOIN geo_attendance a ON a.worker_id = w.id AND a.att_date = ?
        LEFT JOIN worker_location_pings p ON p.id = (
            SELECT id FROM worker_location_pings WHERE worker_id = w.id ORDER BY id DESC LIMIT 1
        )
        WHERE w.is_active = 1
        ORDER BY s.name, w.role, w.name
    """, (date_str,))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows, date_str


@db_retry(max_retries=6, delay=0.25)
def save_worker_photo_attendance(worker_id, site_id, lat, lng, photo_url, att_date=None, check_type='check_in'):
    """
    Saves an attendance photo entry for a worker:
    - Records GPS coordinates into worker_location_pings
    - Updates or inserts geo_attendance with photo_url and check_in_time/check_out_time
    """
    import datetime as dt
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    if not att_date:
        att_date = ist_now.strftime("%Y-%m-%d")
    now_str = ist_now.strftime("%Y-%m-%d %H:%M:%S")

    conn = get_db()
    try:
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM sites WHERE id = ?", (site_id,))
        site = cursor.fetchone()
        site_lat = site["latitude"] if site and "latitude" in site.keys() else None
        site_lng = site["longitude"] if site and "longitude" in site.keys() else None
        radius = site["geo_radius"] if site and "geo_radius" in site.keys() and site["geo_radius"] else 1000

        distance = 0.0
        is_on_site = True
        nearest_point = "Photo Attendance"

        if lat and lng:
            try:
                distance, is_on_site, nearest_point, eff_radius, _ = calculate_worker_site_proximity(
                    site_id, float(lat), float(lng), default_site_lat=site_lat, default_site_lng=site_lng, default_radius=radius, work_date=att_date
                )
            except Exception:
                distance = 0.0
                is_on_site = True
                nearest_point = "Photo Attendance"

            cursor.execute("""
                INSERT INTO worker_location_pings (worker_id, latitude, longitude, distance_meters, is_on_site, nearest_point_name, ping_time)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (worker_id, float(lat), float(lng), round(distance, 1), 1 if is_on_site else 0, f"📸 Photo Attendance ({nearest_point})", now_str))

        cursor.execute("""
            SELECT * FROM geo_attendance WHERE worker_id = ? AND att_date = ?
        """, (worker_id, att_date))
        att = cursor.fetchone()

        action = "checked_in"
        if not att:
            cursor.execute("""
                INSERT INTO geo_attendance (worker_id, site_id, att_date, check_in_time, status, photo_url)
                VALUES (?, ?, ?, ?, 'present', ?)
            """, (worker_id, site_id, att_date, now_str, photo_url))
            action = "checked_in"
        else:
            att = dict(att)
            if check_type == 'check_out':
                try:
                    cin = dt.datetime.strptime(att["check_in_time"], "%Y-%m-%d %H:%M:%S") if att.get("check_in_time") else ist_now
                    minutes = int((ist_now - cin).total_seconds() / 60)
                except Exception:
                    minutes = 0
                cursor.execute("""
                    UPDATE geo_attendance
                    SET check_out_time = ?, total_minutes = ?, status = 'left', photo_url = COALESCE(?, photo_url)
                    WHERE worker_id = ? AND att_date = ?
                """, (now_str, max(0, minutes), photo_url, worker_id, att_date))
                action = "checked_out"
            else:
                new_cin = att["check_in_time"] if att.get("check_in_time") else now_str
                cursor.execute("""
                    UPDATE geo_attendance
                    SET check_in_time = ?, status = 'present', photo_url = ?
                    WHERE worker_id = ? AND att_date = ?
                """, (new_cin, photo_url, worker_id, att_date))
                action = "photo_saved"

        try:
            cursor.execute("UPDATE site_workers SET last_active = ? WHERE id = ?", (now_str, worker_id))
        except Exception:
            try:
                cursor.execute("ALTER TABLE site_workers ADD COLUMN last_active TEXT")
                cursor.execute("UPDATE site_workers SET last_active = ? WHERE id = ?", (now_str, worker_id))
            except Exception:
                pass

        conn.commit()
    finally:
        conn.close()

    _notify_cloud_backup()

    return {
        "success": True,
        "action": action,
        "photo_url": photo_url,
        "is_on_site": is_on_site,
        "distance": round(distance, 1),
        "distance_m": round(distance, 1),
        "nearest_point": nearest_point,
        "timestamp": now_str
    }


def get_geo_attendance_monthly(site_id, month_str):
    """
    Returns monthly geo-attendance summary for a site.
    month_str format: YYYY-MM
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT w.id as worker_id, w.name as worker_name, w.role,
               a.att_date, a.check_in_time, a.check_out_time, a.total_minutes, a.status
        FROM site_workers w
        LEFT JOIN geo_attendance a ON a.worker_id = w.id AND a.att_date LIKE ?
        WHERE w.site_id = ? AND w.is_active = 1
        ORDER BY a.att_date, w.role, w.name
    """, (month_str + "%", site_id))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def update_site_gps(site_id, latitude, longitude, radius=500):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE sites SET latitude = ?, longitude = ?, geo_radius = ?
        WHERE id = ?
    """, (latitude, longitude, radius, site_id))
    conn.commit()
    conn.close()


def backup_database():
    """
    Creates a timestamped snapshot copy of material_tracker.db in backups directory.
    """
    import shutil, datetime
    backup_dir = os.path.join(os.path.dirname(DB_PATH), "backups")
    os.makedirs(backup_dir, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_file = os.path.join(backup_dir, f"material_tracker_backup_{ts}.db")
    shutil.copy2(DB_PATH, backup_file)
    return backup_file

def reset_stock_to_zero(site_id=None):
    """
    Resets all item inward quantities and daily consumption logs to 0.
    Does NOT delete materials master or sites list.
    """
    conn = get_db()
    cursor = conn.cursor()
    if site_id:
        cursor.execute("DELETE FROM material_inward WHERE site_id = ?", (site_id,))
        cursor.execute("DELETE FROM daily_consumption WHERE site_id = ?", (site_id,))
    else:
        cursor.execute("DELETE FROM material_inward")
        cursor.execute("DELETE FROM daily_consumption")
    conn.commit()
    conn.close()
    return True


# ==========================================
# SITE WORK PHOTOS & A4 4-PHOTO ALBUM DATABASE LAYER
# ==========================================

def init_photo_tables():
    """
    Initializes site_work_photos table for Jal Jeevan Mission photo documentation & A4 4-photo albums.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS site_work_photos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        photo_date TEXT NOT NULL,
        uploaded_at TEXT NOT NULL,
        uploaded_by TEXT DEFAULT '',
        uploader_phone TEXT DEFAULT '',
        category TEXT NOT NULL DEFAULT 'General Work',
        description TEXT DEFAULT '',
        latitude REAL,
        longitude REAL,
        accuracy REAL DEFAULT 0,
        photo_url TEXT NOT NULL,
        file_size_kb INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
    );
    """)
    conn.commit()
    conn.close()


def add_site_work_photo(site_id, photo_date, uploaded_at, uploaded_by, uploader_phone, category, description, latitude, longitude, accuracy, photo_url, file_size_kb):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO site_work_photos 
        (site_id, photo_date, uploaded_at, uploaded_by, uploader_phone, category, description, latitude, longitude, accuracy, photo_url, file_size_kb)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (site_id, photo_date, uploaded_at, uploaded_by, uploader_phone, category, description, latitude, longitude, accuracy, photo_url, file_size_kb))
    photo_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return photo_id


def get_site_work_photos(site_id=None, month_str=None, date_str=None, category=None, limit=1000):
    conn = get_db()
    cursor = conn.cursor()
    query = """
        SELECT p.*, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor
        FROM site_work_photos p
        JOIN sites s ON p.site_id = s.id
        WHERE 1=1
    """
    params = []
    if site_id:
        query += " AND p.site_id = ?"
        params.append(site_id)
    if date_str:
        query += " AND p.photo_date = ?"
        params.append(date_str)
    elif month_str:
        query += " AND p.photo_date LIKE ?"
        params.append(month_str + "%")
    if category and category != "all" and category != "":
        query += " AND p.category = ?"
        params.append(category)
    
    query += " ORDER BY p.photo_date ASC, p.uploaded_at ASC, p.id ASC LIMIT ?"
    params.append(limit)

    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_site_work_photo_by_id(photo_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT p.*, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor
        FROM site_work_photos p
        JOIN sites s ON p.site_id = s.id
        WHERE p.id = ?
    """, (photo_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def delete_site_work_photo(photo_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT photo_url FROM site_work_photos WHERE id = ?", (photo_id,))
    row = cursor.fetchone()
    url = row[0] if row else None
    cursor.execute("DELETE FROM site_work_photos WHERE id = ?", (photo_id,))
    conn.commit()
    conn.close()
    return url


def get_available_photo_months(site_id=None):
    conn = get_db()
    cursor = conn.cursor()
    if site_id:
        cursor.execute("""
            SELECT DISTINCT substr(photo_date, 1, 7) as ym, COUNT(*) as cnt
            FROM site_work_photos
            WHERE site_id = ?
            GROUP BY ym
            ORDER BY ym DESC
        """, (site_id,))
    else:
        cursor.execute("""
            SELECT DISTINCT substr(photo_date, 1, 7) as ym, COUNT(*) as cnt
            FROM site_work_photos
            GROUP BY ym
            ORDER BY ym DESC
        """)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_photo_category_counts(site_id=None, month_str=None):
    conn = get_db()
    cursor = conn.cursor()
    query = """
        SELECT category, COUNT(*) as cnt
        FROM site_work_photos
        WHERE 1=1
    """
    params = []
    if site_id:
        query += " AND site_id = ?"
        params.append(site_id)
    if month_str:
        query += " AND photo_date LIKE ?"
        params.append(month_str + "%")
    query += " GROUP BY category ORDER BY cnt DESC"
    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


# ==========================================
# SILENT SUPERVISOR & INCHARGE LOCATION TRACKING
# ==========================================

@db_retry(max_retries=6, delay=0.25)
def log_supervisor_silent_ping(site_id, supervisor_name="", phone="", lat=0.0, lng=0.0, accuracy=0, page_source="background"):
    """
    Silently records the live GPS location of a site supervisor / incharge.
    Calculates distance to site's designated GPS coordinate or active work wards.
    """
    # STRICT PRIVACY SHIELD: Never track or log Sandip Kumar / Master Owner phone!
    clean_p = "".join(filter(str.isdigit, str(phone or "")))
    if "9835180075" in clean_p or "Sandip" in str(supervisor_name or ""):
        return {"success": True, "message": "Master owner tracking disabled", "is_on_site": False, "distance_meters": None}

    import datetime as dt
    if not lat or not lng:
        return {"success": False, "message": "Invalid coordinates"}

    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    today_str = ist_now.strftime("%Y-%m-%d")
    now_str = ist_now.strftime("%Y-%m-%d %H:%M:%S")

    conn = get_db()
    try:
        cursor = conn.cursor()

        # Look up site info
        cursor.execute("""
            SELECT id, name, code, supervisor, contact, incharge, incharge_phone, latitude, longitude, geo_radius
            FROM sites WHERE id = ?
        """, (site_id,))
        site = cursor.fetchone()
        if not site:
            return {"success": False, "message": "Site not found"}

        site_dict = dict(site)
        if not supervisor_name:
            supervisor_name = site_dict.get("supervisor") or site_dict.get("incharge") or f"Supervisor Site {site_id}"
        if not phone:
            phone = site_dict.get("contact") or site_dict.get("incharge_phone") or ""

        site_lat = site_dict.get("latitude")
        site_lng = site_dict.get("longitude")
        radius = site_dict.get("geo_radius") or 1000

        # Calculate proximity
        distance = 0.0
        is_on_site = 0
        nearest_point = "Work Location"
        try:
            distance, on_site_bool, nearest_point, eff_radius, _ = calculate_worker_site_proximity(
                site_id, float(lat), float(lng), default_site_lat=site_lat, default_site_lng=site_lng, default_radius=radius, work_date=today_str
            )
            is_on_site = 1 if on_site_bool else 0
        except Exception:
            if site_lat and site_lng:
                distance = haversine_distance(float(lat), float(lng), float(site_lat), float(site_lng))
                is_on_site = 1 if distance <= radius else 0
                nearest_point = site_dict.get("name", "Site")

        cursor.execute("""
            INSERT INTO supervisor_location_logs (
                site_id, supervisor_name, supervisor_phone, latitude, longitude,
                accuracy, distance_meters, is_on_site, nearest_point_name, page_source,
                ping_time, ping_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            site_id, str(supervisor_name), str(phone), float(lat), float(lng),
            float(accuracy or 0), round(distance, 1), is_on_site, str(nearest_point), str(page_source),
            now_str, today_str
        ))
        conn.commit()
    finally:
        conn.close()

    return {
        "success": True,
        "site_id": site_id,
        "supervisor_name": supervisor_name,
        "distance_meters": round(distance, 1),
        "is_on_site": bool(is_on_site),
        "nearest_point": nearest_point,
        "ping_time": now_str
    }


def get_supervisors_live_tracking_today(date_str=None):
    """
    Returns the latest live GPS tracking status of every site's supervisor for today.
    Used exclusively by the owner to monitor supervisors across all 21 sites.
    """
    import datetime as dt
    if not date_str:
        ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
        date_str = ist_now.strftime("%Y-%m-%d")

    conn = get_db()
    cursor = conn.cursor()

    # Get all sites
    cursor.execute("""
        SELECT id, code, name, location, supervisor, contact, incharge, incharge_phone,
               latitude, longitude, geo_radius
        FROM sites
        ORDER BY name
    """)
    sites = [dict(s) for s in cursor.fetchall()]

    results = []
    for s in sites:
        sid = s["id"]
        # Fetch latest ping for today (STRICTLY EXCLUDE Sandip Kumar / 9835180075)
        cursor.execute("""
            SELECT * FROM supervisor_location_logs
            WHERE site_id = ? AND ping_date = ?
              AND (supervisor_phone IS NULL OR supervisor_phone NOT LIKE '%9835180075%')
              AND (supervisor_name IS NULL OR supervisor_name NOT LIKE '%Sandip%')
            ORDER BY id DESC LIMIT 1
        """, (sid, date_str))
        last_ping_row = cursor.fetchone()

        is_today = True
        if not last_ping_row:
            # Fallback to absolute latest ping for reference (excluding owner)
            cursor.execute("""
                SELECT * FROM supervisor_location_logs
                WHERE site_id = ?
                  AND (supervisor_phone IS NULL OR supervisor_phone NOT LIKE '%9835180075%')
                  AND (supervisor_name IS NULL OR supervisor_name NOT LIKE '%Sandip%')
                ORDER BY id DESC LIMIT 1
            """, (sid,))
            last_ping_row = cursor.fetchone()
            is_today = False

        # Total pings today count
        cursor.execute("""
            SELECT COUNT(*) FROM supervisor_location_logs
            WHERE site_id = ? AND ping_date = ?
              AND (supervisor_phone IS NULL OR supervisor_phone NOT LIKE '%9835180075%')
              AND (supervisor_name IS NULL OR supervisor_name NOT LIKE '%Sandip%')
        """, (sid, date_str))
        today_pings_count = cursor.fetchone()[0]

        last_ping = dict(last_ping_row) if last_ping_row else None

        # Always use the site's official registered supervisor (NEVER Sandip Kumar / 9835180075)
        sup_name = s.get("supervisor") or s.get("incharge") or (last_ping.get("supervisor_name") if last_ping else None) or "Supervisor"
        sup_phone = s.get("contact") or s.get("incharge_phone") or (last_ping.get("supervisor_phone") if last_ping else None) or ""

        if "9835180075" in str(sup_phone) or "Sandip" in str(sup_name):
            sup_name = s.get("supervisor") or "Supervisor"
            sup_phone = s.get("contact") or ""
            if "9835180075" in str(sup_phone):
                sup_phone = ""

        results.append({
            "site_id": sid,
            "site_code": s.get("code"),
            "site_name": s.get("name"),
            "site_location": s.get("location"),
            "supervisor_name": sup_name,
            "supervisor_phone": sup_phone,
            "incharge": s.get("incharge"),
            "incharge_phone": s.get("incharge_phone"),
            "site_lat": s.get("latitude"),
            "site_lng": s.get("longitude"),
            "geo_radius": s.get("geo_radius") or 1000,
            "has_ping": bool(last_ping and is_today),
            "is_today": is_today,
            "today_pings_count": today_pings_count,
            "last_lat": last_ping.get("latitude") if last_ping else None,
            "last_lng": last_ping.get("longitude") if last_ping else None,
            "last_accuracy": last_ping.get("accuracy") if last_ping else None,
            "last_distance_m": last_ping.get("distance_meters") if last_ping else None,
            "is_on_site": bool(last_ping.get("is_on_site")) if (last_ping and is_today) else False,
            "nearest_point": last_ping.get("nearest_point_name") if last_ping else None,
            "page_source": last_ping.get("page_source") if last_ping else None,
            "last_ping_time": last_ping.get("ping_time") if last_ping else None,
        })

    conn.close()
    return results


def get_supervisor_route_today(site_id, date_str=None):
    """
    Returns all location points for a supervisor on a given date to view their movement trail.
    """
    import datetime as dt
    if not date_str:
        ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
        date_str = ist_now.strftime("%Y-%m-%d")

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM supervisor_location_logs
        WHERE site_id = ? AND ping_date = ?
        ORDER BY id ASC
    """, (site_id, date_str))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows






# ==========================================
# 8. OUTGOING LETTERS REFERENCE & DISPATCH REGISTER
# ==========================================

def init_outgoing_letters_table():
    """
    Creates outgoing_letters table for maintaining official letter reference / dispatch records.
    Columns:
    - id: Primary Key
    - letter_date: YYYY-MM-DD
    - department: Name of Department
    - place: Place / Site
    - ref_no: Reference Number (e.g. SK/2026-27/0001)
    - seq_num: Integer sequence number per FY (1, 2, 3...)
    - fy: Financial Year (e.g. 2026-27)
    - purpose: Purpose / Subject of letter
    - remarks: Remarks / Dispatch mode
    - created_at: Timestamp
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS outgoing_letters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        letter_date TEXT NOT NULL,
        department TEXT NOT NULL,
        place TEXT NOT NULL,
        ref_no TEXT NOT NULL UNIQUE,
        seq_num INTEGER NOT NULL,
        fy TEXT NOT NULL,
        purpose TEXT NOT NULL,
        remarks TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_outgoing_letters_fy ON outgoing_letters(fy);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_outgoing_letters_date ON outgoing_letters(letter_date);")
    conn.commit()
    conn.close()


def compute_financial_year(dt_obj=None):
    """
    Computes Indian Financial Year in format 'YYYY-YY' (e.g. 2026-27).
    FY begins April 1st and ends March 31st of the following calendar year.
    """
    import datetime as dt
    if dt_obj is None:
        ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
        dt_obj = ist_now.date()
    elif isinstance(dt_obj, str):
        try:
            dt_obj = dt.datetime.strptime(dt_obj.strip()[:10], "%Y-%m-%d").date()
        except Exception:
            ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
            dt_obj = ist_now.date()
    elif isinstance(dt_obj, dt.datetime):
        dt_obj = dt_obj.date()

    year = dt_obj.year
    month = dt_obj.month

    if month >= 4:
        fy_start = year
        fy_end = (year + 1) % 100
    else:
        fy_start = year - 1
        fy_end = year % 100

    return f"{fy_start}-{fy_end:02d}"


@db_retry()
def get_next_letter_ref_no(letter_date=None):
    """
    Returns the next auto-increment reference number in format SK/YYYY-YY/0001
    """
    fy = compute_financial_year(letter_date)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT MAX(seq_num) FROM outgoing_letters WHERE fy = ?", (fy,))
    row = cursor.fetchone()
    max_seq = row[0] if (row and row[0] is not None) else 0
    next_seq = max_seq + 1
    ref_no = f"SK/{fy}/{next_seq:04d}"
    conn.close()
    return {
        "ref_no": ref_no,
        "seq_num": next_seq,
        "fy": fy
    }


@db_retry()
def add_outgoing_letter(letter_date, department, place, purpose, remarks="", custom_ref_no=None):
    """
    Adds a new outgoing letter reference entry.
    """
    import re
    department = (department or "").strip()
    place = (place or "").strip()
    purpose = (purpose or "").strip()
    remarks = (remarks or "").strip()

    if not letter_date:
        import datetime as dt
        letter_date = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
    else:
        letter_date = letter_date.strip()[:10]

    fy = compute_financial_year(letter_date)

    if custom_ref_no and custom_ref_no.strip():
        ref_no = custom_ref_no.strip().upper()
        # Try to parse seq_num from custom ref_no if ends with digits
        match = re.search(r'(\d+)$', ref_no)
        seq_num = int(match.group(1)) if match else 1
    else:
        next_info = get_next_letter_ref_no(letter_date)
        ref_no = next_info["ref_no"]
        seq_num = next_info["seq_num"]
        fy = next_info["fy"]

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO outgoing_letters (letter_date, department, place, ref_no, seq_num, fy, purpose, remarks)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (letter_date, department, place, ref_no, seq_num, fy, purpose, remarks))
    letter_id = cursor.lastrowid
    conn.commit()
    conn.close()

    _notify_cloud_backup()

    return {
        "id": letter_id,
        "letter_date": letter_date,
        "department": department,
        "place": place,
        "ref_no": ref_no,
        "seq_num": seq_num,
        "fy": fy,
        "purpose": purpose,
        "remarks": remarks
    }


@db_retry()
def get_outgoing_letters(search=None, fy=None, limit=None):
    """
    Fetches outgoing letters with optional search filtering and FY filtering.
    """
    conn = get_db()
    cursor = conn.cursor()

    query = "SELECT * FROM outgoing_letters WHERE 1=1"
    params = []

    if fy and fy.strip():
        query += " AND fy = ?"
        params.append(fy.strip())

    if search and search.strip():
        s = f"%{search.strip()}%"
        query += " AND (ref_no LIKE ? OR department LIKE ? OR place LIKE ? OR purpose LIKE ? OR remarks LIKE ?)"
        params.extend([s, s, s, s, s])

    query += " ORDER BY letter_date DESC, seq_num DESC, id DESC"

    if limit and isinstance(limit, int):
        query += f" LIMIT {limit}"

    cursor.execute(query, tuple(params))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


@db_retry()
def get_outgoing_letter_by_id(letter_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM outgoing_letters WHERE id = ?", (letter_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


@db_retry()
def update_outgoing_letter(letter_id, letter_date, department, place, purpose, remarks="", ref_no=None):
    conn = get_db()
    cursor = conn.cursor()

    existing = get_outgoing_letter_by_id(letter_id)
    if not existing:
        conn.close()
        return False

    ref_to_use = (ref_no or "").strip().upper() if ref_no else existing["ref_no"]
    fy = compute_financial_year(letter_date)

    cursor.execute("""
        UPDATE outgoing_letters
        SET letter_date = ?, department = ?, place = ?, ref_no = ?, fy = ?, purpose = ?, remarks = ?
        WHERE id = ?
    """, (letter_date, department, place, ref_to_use, fy, purpose, remarks, letter_id))
    conn.commit()
    conn.close()

    _notify_cloud_backup()
    return True


@db_retry()
def delete_outgoing_letter(letter_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM outgoing_letters WHERE id = ?", (letter_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()

    if deleted:
        _notify_cloud_backup()
    return deleted


@db_retry()
def get_distinct_letter_fys():
    """
    Returns list of distinct financial years present in outgoing_letters,
    always including the current financial year.
    """
    curr_fy = compute_financial_year()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT fy FROM outgoing_letters WHERE fy IS NOT NULL AND fy != '' ORDER BY fy DESC")
    rows = cursor.fetchall()
    conn.close()

    fys = [r[0] for r in rows if r[0]]
    if curr_fy not in fys:
        fys.insert(0, curr_fy)
    return fys


@db_retry()
def get_outgoing_letters_stats():
    """
    Returns summary statistics for outgoing letters.
    """
    curr_fy = compute_financial_year()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM outgoing_letters")
    total_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM outgoing_letters WHERE fy = ?", (curr_fy,))
    fy_count = cursor.fetchone()[0]

    cursor.execute("SELECT ref_no, letter_date FROM outgoing_letters ORDER BY letter_date DESC, seq_num DESC, id DESC LIMIT 1")
    last_letter = cursor.fetchone()
    conn.close()

    return {
        "total_count": total_count,
        "fy_count": fy_count,
        "current_fy": curr_fy,
        "last_ref_no": last_letter[0] if last_letter else None,
        "last_date": last_letter[1] if last_letter else None
    }


# ==========================================
# SITE COMPLAINTS & ISSUE REPORTING SYSTEM
# ==========================================
def init_complaints_table():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS site_complaints (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id INTEGER NOT NULL,
        site_name TEXT NOT NULL,
        supervisor_name TEXT DEFAULT '',
        supervisor_phone TEXT DEFAULT '',
        category TEXT NOT NULL,
        subject TEXT DEFAULT '',
        description TEXT NOT NULL,
        photo_url TEXT DEFAULT '',
        priority TEXT DEFAULT 'normal',
        status TEXT DEFAULT 'open',
        created_at TEXT NOT NULL,
        resolved_at TEXT DEFAULT '',
        resolution_notes TEXT DEFAULT '',
        FOREIGN KEY(site_id) REFERENCES sites(id) ON DELETE CASCADE
    );
    """)
    conn.commit()
    conn.close()

@db_retry()
def add_site_complaint(site_id, site_name, supervisor_name, supervisor_phone, category, description, subject="", photo_url="", priority="normal"):
    """Records a new supervisor / site issue complaint."""
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    created_at = ist_now.strftime("%Y-%m-%d %I:%M %p")
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO site_complaints 
        (site_id, site_name, supervisor_name, supervisor_phone, category, subject, description, photo_url, priority, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
    """, (
        int(site_id),
        str(site_name or "").strip(),
        str(supervisor_name or "").strip(),
        str(supervisor_phone or "").strip(),
        str(category or "General Issue").strip(),
        str(subject or "").strip(),
        str(description or "").strip(),
        str(photo_url or "").strip(),
        str(priority or "normal").strip().lower(),
        created_at
    ))
    cid = cursor.lastrowid
    conn.commit()
    conn.close()
    return cid

@db_retry()
def get_site_complaints(site_id=None, status=None, limit=200):
    """Fetches list of complaints with optional site and status filtering."""
    conn = get_db()
    cursor = conn.cursor()
    
    query = "SELECT * FROM site_complaints WHERE 1=1"
    params = []
    
    if site_id:
        query += " AND site_id = ?"
        params.append(int(site_id))
    
    if status and status != "all":
        query += " AND status = ?"
        params.append(str(status).strip().lower())
        
    query += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    
    cursor.execute(query, tuple(params))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows

@db_retry()
def get_complaint_by_id(complaint_id):
    """Retrieves a single complaint by its ID."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM site_complaints WHERE id = ?", (int(complaint_id),))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

@db_retry()
def update_complaint_status(complaint_id, status, resolution_notes=""):
    """Updates complaint status ('open' or 'resolved') with optional resolution notes."""
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    resolved_at = ist_now.strftime("%Y-%m-%d %I:%M %p") if status == "resolved" else ""
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE site_complaints
        SET status = ?, resolved_at = ?, resolution_notes = ?
        WHERE id = ?
    """, (
        str(status).strip().lower(),
        resolved_at,
        str(resolution_notes or "").strip(),
        int(complaint_id)
    ))
    success = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return success

@db_retry()
def delete_complaint(complaint_id):
    """Deletes a complaint entry."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM site_complaints WHERE id = ?", (int(complaint_id),))
    success = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return success

@db_retry()
def get_open_complaints_count(site_id=None):
    """Returns count of active open complaints for badge alerts."""
    conn = get_db()
    cursor = conn.cursor()
    if site_id:
        cursor.execute("SELECT COUNT(*) FROM site_complaints WHERE site_id = ? AND status = 'open'", (int(site_id),))
    else:
        cursor.execute("SELECT COUNT(*) FROM site_complaints WHERE status = 'open'")
    cnt = cursor.fetchone()[0]
    conn.close()
    return cnt or 0

# ==============================================================================
# APP VERSIONING & UPDATE NOTIFICATION MANAGEMENT
# ==============================================================================

@db_retry()
def init_app_version_table():
    """Ensures app_version_meta table exists with default version v2.1.0 and broadcast_active column."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS app_version_meta (
            id INTEGER PRIMARY KEY,
            version_code INTEGER NOT NULL,
            version_name TEXT NOT NULL,
            apk_url TEXT NOT NULL,
            changelog TEXT,
            release_date TEXT,
            force_update INTEGER DEFAULT 0,
            broadcast_active INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    # Check if broadcast_active column exists
    cursor.execute("PRAGMA table_info(app_version_meta)")
    cols = [c[1] for c in cursor.fetchall()]
    if "broadcast_active" not in cols:
        cursor.execute("ALTER TABLE app_version_meta ADD COLUMN broadcast_active INTEGER DEFAULT 0")

    cursor.execute("SELECT COUNT(*) FROM app_version_meta")
    if cursor.fetchone()[0] == 0:
        cursor.execute("""
            INSERT INTO app_version_meta (id, version_code, version_name, apk_url, changelog, release_date, force_update, broadcast_active)
            VALUES (1, 8, '2.1.0', '/download-apk', 'Executive HRMS Theme, Fast Store Dispatch, Enhanced GPS Attendance & Stability', '2026-10-29', 0, 0)
        """)
    conn.commit()
    conn.close()

@db_retry()
def get_latest_app_version():
    """Returns the latest available APK version, release notes, and broadcast status."""
    init_app_version_table()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT version_code, version_name, apk_url, changelog, release_date, force_update, broadcast_active FROM app_version_meta WHERE id = 1")
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            "version_code": row[0],
            "version_name": row[1],
            "apk_url": row[2],
            "changelog": row[3],
            "release_date": row[4],
            "force_update": bool(row[5]),
            "broadcast_active": bool(row[6]) if len(row) > 6 and row[6] is not None else False
        }
    return {
        "version_code": 8,
        "version_name": "2.1.0",
        "apk_url": "/download-apk",
        "changelog": "Executive HRMS Theme, Fast Store Dispatch, Enhanced GPS Attendance & Stability",
        "release_date": "2026-10-29",
        "force_update": False,
        "broadcast_active": False
    }

@db_retry()
def update_latest_app_version(version_code, version_name, changelog, apk_url="/download-apk", force_update=False, broadcast_active=True):
    """Updates latest APK release details and activates broadcast to phones."""
    init_app_version_table()
    conn = get_db()
    cursor = conn.cursor()
    import datetime
    today = datetime.date.today().strftime("%Y-%m-%d")
    cursor.execute("""
        UPDATE app_version_meta 
        SET version_code = ?, version_name = ?, changelog = ?, apk_url = ?, release_date = ?, force_update = ?, broadcast_active = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = 1
    """, (int(version_code), str(version_name).strip(), str(changelog).strip(), str(apk_url).strip(), today, 1 if force_update else 0, 1 if broadcast_active else 0))
    conn.commit()
    conn.close()
    try:
        from github_sync import trigger_cloud_backup_async
        trigger_cloud_backup_async()
    except Exception:
        pass
    return True

@db_retry()
def set_app_version_broadcast(broadcast_active: bool):
    """Toggles update alert broadcast ON or OFF for all users."""
    init_app_version_table()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE app_version_meta 
        SET broadcast_active = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = 1
    """, (1 if broadcast_active else 0,))
    conn.commit()
    conn.close()
    try:
        from github_sync import trigger_cloud_backup_async
        trigger_cloud_backup_async()
    except Exception:
        pass
    return True


# ==============================================================================
# PROGRESS SUB-SECTION: BILL STATUS & CLEARANCE WORKFLOW MANAGEMENT (OWNER ONLY)
# ==============================================================================

BILL_CLEARANCE_STEPS = {
    1: {"name": "Bill Created", "name_hi": "बिल तैयार हुआ", "short": "Created", "icon": "fa-file-invoice", "color": "sky", "badge": "bg-sky-50 text-sky-800 border-sky-300"},
    2: {"name": "Submitted to Head Clerk", "name_hi": "हेड क्लर्क को जमा", "short": "Head Clerk", "icon": "fa-user-tie", "color": "blue", "badge": "bg-blue-50 text-blue-800 border-blue-300"},
    3: {"name": "Verified by J.E/S.D.O", "name_hi": "J.E / S.D.O सत्यापित", "short": "J.E / S.D.O", "icon": "fa-clipboard-check", "color": "indigo", "badge": "bg-indigo-50 text-indigo-800 border-indigo-300"},
    4: {"name": "Forwarded for Payment to Treasury", "name_hi": "ट्रेजरी में प्रेषित", "short": "Treasury", "icon": "fa-building-columns", "color": "amber", "badge": "bg-amber-50 text-amber-800 border-amber-300"},
    5: {"name": "Bill Cleared", "name_hi": "बिल पास / स्वीकृत", "short": "Cleared", "icon": "fa-circle-check", "color": "emerald", "badge": "bg-emerald-50 text-emerald-800 border-emerald-300"},
    6: {"name": "Payment Received", "name_hi": "भुगतान प्राप्त (क्रेडिट)", "short": "Received", "icon": "fa-sack-dollar", "color": "teal", "badge": "bg-teal-50 text-teal-800 border-teal-300"}
}

@db_retry()
def init_site_bills_table():
    """Ensures site_bills table exists with all step tracking fields."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS site_bills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id INTEGER NOT NULL,
            bill_no TEXT NOT NULL,
            bill_type TEXT DEFAULT 'RA Bill',
            period_from TEXT,
            period_to TEXT,
            bill_amount REAL DEFAULT 0.0,
            passed_amount REAL DEFAULT 0.0,
            current_step INTEGER DEFAULT 1,
            step1_date TEXT,
            step2_date TEXT,
            step2_ref TEXT,
            step3_date TEXT,
            step3_officer TEXT,
            step4_date TEXT,
            step4_token TEXT,
            step5_date TEXT,
            step5_voucher TEXT,
            step6_date TEXT,
            step6_utr TEXT,
            remarks TEXT,
            status TEXT DEFAULT 'Active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (site_id) REFERENCES sites(id)
        );
    """)
    conn.commit()
    conn.close()

def format_bill_period_info(p_from, p_to, fallback_date=None):
    """
    Formats the billing period to show ONLY the Bill Month initially (e.g. 'Aug 2026'),
    and the complete date range on hover (e.g. '01-Aug-2026 to 31-Aug-2026').
    """
    import datetime
    d_from = None
    d_to = None
    if p_from:
        try: d_from = datetime.datetime.strptime(str(p_from).strip()[:10], '%Y-%m-%d')
        except Exception: pass
    if p_to:
        try: d_to = datetime.datetime.strptime(str(p_to).strip()[:10], '%Y-%m-%d')
        except Exception: pass
        
    if d_from and d_to:
        if d_from.year == d_to.year:
            if d_from.month == d_to.month:
                bill_month = d_to.strftime('%b %Y') # e.g. "Aug 2026"
            else:
                bill_month = f"{d_from.strftime('%b')} - {d_to.strftime('%b %Y')}"
        else:
            bill_month = f"{d_from.strftime('%b %Y')} - {d_to.strftime('%b %Y')}"
        complete_period = f"{d_from.strftime('%d-%b-%Y')} to {d_to.strftime('%d-%b-%Y')}"
    elif d_to:
        bill_month = d_to.strftime('%b %Y')
        complete_period = f"Up to {d_to.strftime('%d-%b-%Y')}"
    elif d_from:
        bill_month = d_from.strftime('%b %Y')
        complete_period = f"From {d_from.strftime('%d-%b-%Y')}"
    else:
        if fallback_date:
            try:
                fb = datetime.datetime.strptime(str(fallback_date).strip()[:10], '%Y-%m-%d')
                bill_month = fb.strftime('%b %Y')
                complete_period = f"Created: {fb.strftime('%d-%b-%Y')}"
            except Exception:
                bill_month = "Current"
                complete_period = "Period not specified"
        else:
            bill_month = "Current"
            complete_period = "Period not specified"
            
    return bill_month, complete_period

@db_retry()
def get_all_site_bills(site_id=None, step=None, sort_by=None, search=None):
    """Returns list of all bills joined with site info, with sorting and filtering."""
    init_site_bills_table()
    conn = get_db()
    cursor = conn.cursor()
    
    query = """
        SELECT b.*, 
               s.name AS site_name, 
               s.code AS site_code, 
               s.location AS site_location,
               s.supervisor AS supervisor_name,
               s.contact AS supervisor_phone
        FROM site_bills b
        JOIN sites s ON b.site_id = s.id
        WHERE b.status = 'Active'
    """
    params = []
    
    if site_id:
        query += " AND b.site_id = ?"
        params.append(int(site_id))
        
    if step:
        query += " AND b.current_step = ?"
        params.append(int(step))
        
    if search:
        search_pattern = f"%{str(search).strip()}%"
        query += """ AND (
            s.name LIKE ? OR s.code LIKE ? OR b.bill_no LIKE ? 
            OR b.step2_ref LIKE ? OR b.step3_officer LIKE ? 
            OR b.step4_token LIKE ? OR b.step5_voucher LIKE ? 
            OR b.step6_utr LIKE ? OR b.remarks LIKE ?
        )"""
        params.extend([search_pattern] * 9)
        
    # Sorting
    if sort_by == "step_asc":
        query += " ORDER BY b.current_step ASC, b.id DESC"
    elif sort_by == "step_desc":
        query += " ORDER BY b.current_step DESC, b.id DESC"
    elif sort_by == "amount_desc":
        query += " ORDER BY b.bill_amount DESC, b.id DESC"
    elif sort_by == "amount_asc":
        query += " ORDER BY b.bill_amount ASC, b.id DESC"
    elif sort_by == "site_name":
        query += " ORDER BY s.name ASC, b.current_step ASC"
    elif sort_by == "date_oldest":
        query += " ORDER BY COALESCE(b.step1_date, b.created_at) ASC, b.id ASC"
    else: # default: newest first
        query += " ORDER BY b.id DESC"
        
    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    
    for r in rows:
        st = r.get("current_step", 1)
        r["step_meta"] = BILL_CLEARANCE_STEPS.get(st, BILL_CLEARANCE_STEPS[1])
        b_month, c_period = format_bill_period_info(r.get("period_from"), r.get("period_to"), r.get("step1_date") or r.get("created_at"))
        r["bill_month"] = b_month
        r["complete_period"] = c_period
    return rows

@db_retry()
def get_site_bill_by_id(bill_id):
    """Returns single bill details with site info."""
    init_site_bills_table()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT b.*, 
               s.name AS site_name, 
               s.code AS site_code, 
               s.location AS site_location,
               s.supervisor AS supervisor_name,
               s.contact AS supervisor_phone
        FROM site_bills b
        JOIN sites s ON b.site_id = s.id
        WHERE b.id = ?
    """, (int(bill_id),))
    row = cursor.fetchone()
    conn.close()
    if row:
        d = dict(row)
        d["step_meta"] = BILL_CLEARANCE_STEPS.get(d.get("current_step", 1), BILL_CLEARANCE_STEPS[1])
        b_month, c_period = format_bill_period_info(d.get("period_from"), d.get("period_to"), d.get("step1_date") or d.get("created_at"))
        d["bill_month"] = b_month
        d["complete_period"] = c_period
        return d
    return None

@db_retry()
def create_site_bill(site_id, bill_no, bill_type="RA Bill", period_from=None, period_to=None, bill_amount=0.0, passed_amount=0.0, current_step=1, remarks=None, step_date=None, ref_val=None, officer_val=None, token_val=None, voucher_val=None, utr_val=None):
    """Creates a new bill entry for a site."""
    init_site_bills_table()
    conn = get_db()
    cursor = conn.cursor()
    import datetime
    today = datetime.date.today().strftime("%Y-%m-%d")
    s_date = step_date or today
    c_step = int(current_step or 1)
    
    step1_date = s_date if c_step >= 1 else None
    step2_date = s_date if c_step >= 2 else None
    step3_date = s_date if c_step >= 3 else None
    step4_date = s_date if c_step >= 4 else None
    step5_date = s_date if c_step >= 5 else None
    step6_date = s_date if c_step >= 6 else None
    
    cursor.execute("""
        INSERT INTO site_bills (
            site_id, bill_no, bill_type, period_from, period_to, bill_amount, passed_amount,
            current_step, step1_date, step2_date, step2_ref, step3_date, step3_officer,
            step4_date, step4_token, step5_date, step5_voucher, step6_date, step6_utr, remarks
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        int(site_id), str(bill_no).strip(), str(bill_type).strip(),
        period_from, period_to, float(bill_amount or 0.0), float(passed_amount or 0.0),
        c_step, step1_date, step2_date, ref_val, step3_date, officer_val,
        step4_date, token_val, step5_date, voucher_val, step6_date, utr_val, remarks
    ))
    new_id = cursor.lastrowid
    conn.commit()
    conn.close()
    
    try:
        from github_sync import trigger_cloud_backup_async
        trigger_cloud_backup_async()
    except Exception:
        pass
    return new_id

@db_retry()
def update_site_bill(bill_id, **kwargs):
    """Updates bill fields dynamically."""
    init_site_bills_table()
    conn = get_db()
    cursor = conn.cursor()
    
    allowed = [
        "site_id", "bill_no", "bill_type", "period_from", "period_to",
        "bill_amount", "passed_amount", "current_step", "step1_date",
        "step2_date", "step2_ref", "step3_date", "step3_officer",
        "step4_date", "step4_token", "step5_date", "step5_voucher",
        "step6_date", "step6_utr", "remarks", "status"
    ]
    updates = []
    values = []
    for k, v in kwargs.items():
        if k in allowed:
            updates.append(f"{k} = ?")
            values.append(v)
            
    if not updates:
        conn.close()
        return False
        
    updates.append("updated_at = CURRENT_TIMESTAMP")
    values.append(int(bill_id))
    
    query = f"UPDATE site_bills SET {', '.join(updates)} WHERE id = ?"
    cursor.execute(query, values)
    conn.commit()
    conn.close()
    
    try:
        from github_sync import trigger_cloud_backup_async
        trigger_cloud_backup_async()
    except Exception:
        pass
    return True

@db_retry()
def advance_site_bill_step(bill_id, next_step, step_date=None, ref_val=None, officer_val=None, token_val=None, voucher_val=None, utr_val=None, passed_amount=None, remarks=None):
    """Advances or sets the bill step (1 to 6) and logs corresponding timestamps."""
    init_site_bills_table()
    bill = get_site_bill_by_id(bill_id)
    if not bill:
        return False
        
    import datetime
    today = datetime.date.today().strftime("%Y-%m-%d")
    s_date = step_date or today
    n_step = max(1, min(6, int(next_step)))
    
    updates = {"current_step": n_step}
    if remarks is not None:
        updates["remarks"] = remarks
        
    if passed_amount is not None:
        try:
            updates["passed_amount"] = float(passed_amount)
        except Exception:
            pass
        
    if n_step == 1:
        updates["step1_date"] = s_date
    elif n_step == 2:
        updates["step2_date"] = s_date
        if ref_val is not None: updates["step2_ref"] = ref_val
    elif n_step == 3:
        updates["step3_date"] = s_date
        if officer_val is not None: updates["step3_officer"] = officer_val
    elif n_step == 4:
        updates["step4_date"] = s_date
        if token_val is not None: updates["step4_token"] = token_val
    elif n_step == 5:
        updates["step5_date"] = s_date
        if voucher_val is not None: updates["step5_voucher"] = voucher_val
    elif n_step == 6:
        updates["step6_date"] = s_date
        if utr_val is not None: updates["step6_utr"] = utr_val
        if passed_amount is not None:
            updates["passed_amount"] = float(passed_amount)
        elif bill.get("passed_amount") == 0.0 and bill.get("bill_amount", 0.0) > 0:
            updates["passed_amount"] = bill.get("bill_amount", 0.0)
            
    return update_site_bill(bill_id, **updates)

@db_retry()
def delete_site_bill(bill_id):
    """Soft deletes / marks bill as Archived."""
    return update_site_bill(bill_id, status="Archived")

@db_retry()
def get_bill_clearance_summary():
    """Returns KPI metrics and breakdown across all 9 unified steps."""
    init_site_bills_table()
    init_bill_preparations_table()
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT 
            COUNT(*) as total_bills,
            COALESCE(SUM(bill_amount), 0.0) as total_bill_amount,
            COALESCE(SUM(passed_amount), 0.0) as total_passed_amount,
            COUNT(DISTINCT site_id) as total_sites_with_bills
        FROM site_bills
        WHERE status = 'Active'
    """)
    ov = dict(cursor.fetchone() or {})
    
    cursor.execute("""
        SELECT 
            current_step,
            COUNT(*) as bill_count,
            COALESCE(SUM(bill_amount), 0.0) as sum_bill_amount,
            COALESCE(SUM(passed_amount), 0.0) as sum_passed_amount
        FROM site_bills
        WHERE status = 'Active'
        GROUP BY current_step
    """)
    step_rows = {r["current_step"]: dict(r) for r in cursor.fetchall()}
    
    cursor.execute("""
        SELECT 
            COALESCE(SUM(CASE WHEN step1_gps_photo = 1 THEN 1 ELSE 0 END), 0) as gps_count,
            COALESCE(SUM(CASE WHEN step2_complain_reg = 1 THEN 1 ELSE 0 END), 0) as reg_count,
            COALESCE(SUM(CASE WHEN step3_rough_est = 1 THEN 1 ELSE 0 END), 0) as est_count,
            COALESCE(SUM(rough_estimate_amount), 0.0) as sum_rough_est
        FROM site_bill_preparations
    """)
    prep_stats = dict(cursor.fetchone() or {})
    conn.close()
    
    # 9-Step Unified Pipeline:
    # 1. GPS Photo Printout (Supervisor)
    # 2. Complain Register Maintained (Supervisor)
    # 3. Rough Estimate of the Bill (Supervisor)
    # 4. Bill Created (Step 1 of clearance)
    # 5. Submitted to Head Clerk (Step 2)
    # 6. Verified by J.E/S.D.O (Step 3)
    # 7. Forwarded to Treasury (Step 4)
    # 8. Bill Cleared (Step 5)
    # 9. Payment Received (Step 6)
    
    steps_summary = [
        {
            "step": 1,
            "clearance_step": 0,
            "name": "GPS Photo Printout",
            "name_hi": "जीपीएस फोटो प्रिंटआउट",
            "short": "GPS Photo",
            "icon": "fa-camera",
            "color": "cyan",
            "badge": "bg-cyan-50 text-cyan-800 border-cyan-300",
            "count": prep_stats.get("gps_count", 0),
            "percentage": 100,
            "sum_amount": 0.0,
            "passed_amount": 0.0
        },
        {
            "step": 2,
            "clearance_step": 0,
            "name": "Complain Register Maintained",
            "name_hi": "शिकायत रजिस्टर संधारण",
            "short": "Complain Reg",
            "icon": "fa-book-bookmark",
            "color": "teal",
            "badge": "bg-teal-50 text-teal-800 border-teal-300",
            "count": prep_stats.get("reg_count", 0),
            "percentage": 100,
            "sum_amount": 0.0,
            "passed_amount": 0.0
        },
        {
            "step": 3,
            "clearance_step": 0,
            "name": "Rough Estimate of the Bill",
            "name_hi": "बिल रफ एस्टीमेट",
            "short": "Rough Estimate",
            "icon": "fa-calculator",
            "color": "amber",
            "badge": "bg-amber-50 text-amber-800 border-amber-300",
            "count": prep_stats.get("est_count", 0),
            "percentage": 100,
            "sum_amount": prep_stats.get("sum_rough_est", 0.0),
            "passed_amount": 0.0
        }
    ]
    
    total_bills = ov.get("total_bills", 0)
    for c_step in range(1, 7):
        st_meta = BILL_CLEARANCE_STEPS.get(c_step, {})
        d = step_rows.get(c_step, {"bill_count": 0, "sum_bill_amount": 0.0, "sum_passed_amount": 0.0})
        cnt = d.get("bill_count", 0)
        pct = round((cnt / total_bills * 100), 1) if total_bills > 0 else 0
        overall_num = c_step + 3
        steps_summary.append({
            "step": overall_num,
            "clearance_step": c_step,
            "name": st_meta.get("name"),
            "name_hi": st_meta.get("name_hi"),
            "short": st_meta.get("short"),
            "icon": st_meta.get("icon"),
            "color": st_meta.get("color"),
            "badge": st_meta.get("badge"),
            "count": cnt,
            "percentage": pct,
            "sum_amount": d.get("sum_bill_amount", 0.0),
            "passed_amount": d.get("sum_passed_amount", 0.0)
        })
        
    stage_office_count = sum(s["count"] for s in steps_summary if s["step"] in [4, 5])
    stage_office_amt = sum(s["sum_amount"] for s in steps_summary if s["step"] in [4, 5])
    
    stage_technical_count = sum(s["count"] for s in steps_summary if s["step"] == 6)
    stage_technical_amt = sum(s["sum_amount"] for s in steps_summary if s["step"] == 6)
    
    stage_treasury_count = sum(s["count"] for s in steps_summary if s["step"] == 7)
    stage_treasury_amt = sum(s["sum_amount"] for s in steps_summary if s["step"] == 7)
    
    stage_completed_count = sum(s["count"] for s in steps_summary if s["step"] in [8, 9])
    stage_completed_amt = sum(s["sum_amount"] for s in steps_summary if s["step"] in [8, 9])
    stage_received_amt = sum(s["passed_amount"] for s in steps_summary if s["step"] == 9)
    
    return {
        "overall": ov,
        "steps": steps_summary,
        "stages": {
            "office": {"count": stage_office_count, "amount": stage_office_amt},
            "technical": {"count": stage_technical_count, "amount": stage_technical_amt},
            "treasury": {"count": stage_treasury_count, "amount": stage_treasury_amt},
            "completed": {"count": stage_completed_count, "amount": stage_completed_amt, "received_amount": stage_received_amt}
        }
    }

@db_retry()
def get_all_sites_bill_checklist(step_filter=None, sort_by=None, search=None):
    """
    Returns ALL 21 sites with their current/latest bill status.
    Guarantees every site is visible in the checklist!
    """
    init_site_bills_table()
    sites = get_all_sites()
    bills = get_all_site_bills()
    
    now_chk = datetime.datetime.now()
    curr_month_chk = now_chk.strftime("%Y-%m")
    all_curr_preps = get_all_preps_for_month(curr_month_chk)
    
    site_bills_map = {}
    for b in bills:
        sid = b["site_id"]
        if sid not in site_bills_map:
            site_bills_map[sid] = []
        site_bills_map[sid].append(b)
        
    checklist = []
    for s in sites:
        sid = s["id"]
        s_bills = site_bills_map.get(sid, [])
        latest_bill = s_bills[0] if s_bills else None
        prep = all_curr_preps.get(sid) or get_site_bill_prep(sid, curr_month_chk)
        
        current_step = latest_bill.get("current_step", 0) if latest_bill else 0
        step_meta = BILL_CLEARANCE_STEPS.get(current_step, None) if current_step else None
        
        b_obj = latest_bill
        p1_done = bool(prep.get("step1_gps_photo"))
        p2_done = bool(prep.get("step2_complain_reg"))
        p3_done = bool(prep.get("step3_rough_est"))
        prep_all_done = (p1_done and p2_done and p3_done)
        has_bill = (b_obj is not None)

        p1_date = prep.get("gps_photo_date") or ""
        p1_details = (str(prep.get('gps_photo_count', 0)) + " Photos Printed" + (" (" + prep.get('gps_photo_remarks') + ")" if prep.get('gps_photo_remarks') else "")) if p1_done else "Pending with Supervisor"
        
        p2_date = prep.get("complain_reg_date") or ""
        p2_details = ("Verified (" + str(prep.get('complain_reg_count', 0)) + " Resolved)" + (" • Ref: " + prep.get('complain_reg_remarks') if prep.get('complain_reg_remarks') else "")) if p2_done else "Pending with Supervisor"
        
        p3_date = prep.get("rough_estimate_date") or ""
        p3_amt = prep.get("rough_estimate_amount", 0.0)
        p3_details = ("Estimated: ₹" + "{:,.2f}".format(p3_amt) + (" (" + prep.get('rough_estimate_remarks') + ")" if prep.get('rough_estimate_remarks') else "")) if p3_done else "Pending with Supervisor"

        step_status_list = [
            {
                "step": 1,
                "name": "GPS Photo Printout",
                "name_hi": "जीपीएस फोटो प्रिंटआउट",
                "short": "GPS Photo",
                "icon": "fa-camera",
                "is_completed": p1_done,
                "is_current": (not p1_done),
                "is_pending": (not p1_done),
                "action_date": p1_date,
                "details": p1_details
            },
            {
                "step": 2,
                "name": "Complain Register Maintained",
                "name_hi": "शिकायत रजिस्टर संधारण",
                "short": "Complain Reg",
                "icon": "fa-book-bookmark",
                "is_completed": p2_done,
                "is_current": (p1_done and not p2_done),
                "is_pending": (not p2_done),
                "action_date": p2_date,
                "details": p2_details
            },
            {
                "step": 3,
                "name": "Rough Estimate of the Bill",
                "name_hi": "बिल रफ एस्टीमेट",
                "short": "Rough Estimate",
                "icon": "fa-calculator",
                "is_completed": p3_done,
                "is_current": (p1_done and p2_done and not p3_done),
                "is_pending": (not p3_done),
                "action_date": p3_date,
                "details": p3_details
            }
        ]

        step_action_meta = {
            1: {
                "date": b_obj.get("step1_date") or (str(b_obj.get("created_at"))[:10] if b_obj and b_obj.get("created_at") else "") if b_obj else "",
                "details": ("Bill No: " + str(b_obj.get("bill_no")) + " • Claimed: ₹" + "{:,.2f}".format(b_obj.get("bill_amount", 0.0))) if b_obj else ""
            },
            2: {
                "date": b_obj.get("step2_date") if b_obj else "",
                "details": ("Memo/Ref: " + str(b_obj.get("step2_ref"))) if b_obj and b_obj.get("step2_ref") else "Submitted to Head Clerk"
            },
            3: {
                "date": b_obj.get("step3_date") if b_obj else "",
                "details": ("Officer: " + str(b_obj.get("step3_officer"))) if b_obj and b_obj.get("step3_officer") else "Verified by Engineer"
            },
            4: {
                "date": b_obj.get("step4_date") if b_obj else "",
                "details": ("Treasury Token: " + str(b_obj.get("step4_token"))) if b_obj and b_obj.get("step4_token") else "Forwarded to Treasury"
            },
            5: {
                "date": b_obj.get("step5_date") if b_obj else "",
                "details": ("Voucher: " + str(b_obj.get("step5_voucher")) + " • Passed: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("step5_voucher") else (("Passed: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("passed_amount") else "Bill Cleared / Order Passed")
            },
            6: {
                "date": b_obj.get("step6_date") if b_obj else "",
                "details": ("UTR: " + str(b_obj.get("step6_utr")) + " • Received: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("step6_utr") else (("Received: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("passed_amount") else "Payment Received in Bank")
            }
        }

        for sn in range(1, 7):
            meta = BILL_CLEARANCE_STEPS[sn]
            overall_num = sn + 3
            if has_bill:
                is_completed = current_step > sn
                is_current = (current_step == sn)
                is_pending = (current_step < sn)
            else:
                is_completed = False
                is_current = (prep_all_done and sn == 1)
                is_pending = True

            act_info = step_action_meta.get(sn, {})
            step_status_list.append({
                "step": overall_num,
                "clearance_step": sn,
                "name": meta["name"],
                "name_hi": meta["name_hi"],
                "short": meta["short"],
                "icon": meta["icon"],
                "is_completed": is_completed,
                "is_current": is_current,
                "is_pending": is_pending,
                "action_date": act_info.get("date") or "",
                "details": act_info.get("details") or ""
            })
        
        checklist.append({
            "site_id": sid,
            "site_name": s["name"],
            "site_code": s["code"],
            "site_location": s.get("location", ""),
            "supervisor": s.get("supervisor", ""),
            "contact": s.get("contact", ""),
            "total_bills_count": len(s_bills),
            "all_bills": s_bills,
            "latest_bill": latest_bill,
            "current_step": current_step,
            "step_meta": step_meta,
            "checklist_steps": step_status_list,
            "prep": prep
        })
        
    if step_filter:
        try:
            s_val = int(step_filter)
            if s_val == 1:
                checklist = [c for c in checklist if c.get("prep", {}).get("step1_gps_photo") == 1]
            elif s_val == 2:
                checklist = [c for c in checklist if c.get("prep", {}).get("step2_complain_reg") == 1]
            elif s_val == 3:
                checklist = [c for c in checklist if c.get("prep", {}).get("step3_rough_est") == 1]
            elif s_val in (4, 5, 6, 7, 8, 9):
                c_step = s_val - 3
                checklist = [c for c in checklist if c.get("current_step") == c_step]
            elif s_val in (1, 2, 3, 4, 5, 6):
                checklist = [c for c in checklist if c.get("current_step") == s_val]
        except (ValueError, TypeError):
            pass
            
    if sort_by == "step_asc":
        checklist.sort(key=lambda x: (x["current_step"], x["site_name"]))
    elif sort_by == "step_desc":
        checklist.sort(key=lambda x: (-x["current_step"], x["site_name"]))
    elif sort_by == "site_name":
        checklist.sort(key=lambda x: x["site_name"])
    elif sort_by == "amount_desc":
        checklist.sort(key=lambda x: (-(x["latest_bill"].get("bill_amount", 0.0) if x["latest_bill"] else 0.0), x["site_name"]))
    elif sort_by == "amount_asc":
        checklist.sort(key=lambda x: ((x["latest_bill"].get("bill_amount", 0.0) if x["latest_bill"] else 0.0), x["site_name"]))
    else: # default: by step_desc (most advanced first) then site name
        checklist.sort(key=lambda x: (-x["current_step"], x["site_name"]))
        
    return checklist


@db_retry()
def get_monthly_bills_data(selected_month=None):
    """
    Returns data for the Month View segment:
    - Dropdown menu of every month (rolling 15 months + DB months) with bill counts & amounts.
    - Summary metrics for the selected month.
    - 21 Sites checklist specifically for the selected month.
    - Month-by-month comparative summary table.
    """
    import datetime
    import calendar
    
    init_site_bills_table()
    all_bills = get_all_site_bills()
    all_sites = get_all_sites()
    
    now = datetime.datetime.now()
    curr_key = now.strftime("%Y-%m")
    
    # Helper to get bill month key 'YYYY-MM'
    def bill_m_key(b):
        d_str = b.get("period_to") or b.get("period_from") or b.get("step1_date") or b.get("created_at")
        if d_str:
            return str(d_str).strip()[:7]
        return "unknown"
        
    # Group bills by month key
    bills_by_month = {}
    for b in all_bills:
        mk = bill_m_key(b)
        if mk not in bills_by_month:
            bills_by_month[mk] = []
        bills_by_month[mk].append(b)
        
    # Build dropdown menu of EVERY MONTH (rolling next 2 months + current + past 15 months)
    months_dropdown = []
    seen_keys = set()
    
    for i in range(-2, 16): # -2 (2 months ahead), -1 (next month), 0 (current), 1..15 (past months)
        m = now.month - i
        y = now.year
        while m <= 0:
            m += 12
            y -= 1
        while m > 12:
            m -= 12
            y += 1
        dt = datetime.datetime(y, m, 1)
        k = dt.strftime("%Y-%m")
        if k in seen_keys:
            continue
        seen_keys.add(k)
        
        m_bills = bills_by_month.get(k, [])
        c_amt = sum(b.get("bill_amount", 0.0) for b in m_bills)
        p_amt = sum(b.get("passed_amount", 0.0) for b in m_bills)
        
        months_dropdown.append({
            "key": k,
            "label": dt.strftime("%B %Y"),
            "short_label": dt.strftime("%b %Y"),
            "year": y,
            "month_num": m,
            "bills_count": len(m_bills),
            "claimed_amount": c_amt,
            "passed_amount": p_amt,
            "is_current": (k == curr_key)
        })
        
    # Also add any older months present in database
    for k, blist in bills_by_month.items():
        if k not in seen_keys and k != "unknown":
            try:
                y, m = map(int, k.split("-"))
                dt = datetime.datetime(y, m, 1)
                seen_keys.add(k)
                months_dropdown.append({
                    "key": k,
                    "label": dt.strftime("%B %Y"),
                    "short_label": dt.strftime("%b %Y"),
                    "year": y,
                    "month_num": m,
                    "bills_count": len(blist),
                    "claimed_amount": sum(b.get("bill_amount", 0.0) for b in blist),
                    "passed_amount": sum(b.get("passed_amount", 0.0) for b in blist),
                    "is_current": False
                })
            except Exception:
                pass
                
    # Sort dropdown by year and month descending (newest first)
    months_dropdown.sort(key=lambda x: (x["year"], x["month_num"]), reverse=True)
    
    # Determine active month
    active_month = selected_month
    if not active_month:
        # Default to current month or latest month that has bills
        if any(m["key"] == curr_key and m["bills_count"] > 0 for m in months_dropdown):
            active_month = curr_key
        else:
            # Pick latest month that has bills
            with_bills = [m for m in months_dropdown if m["bills_count"] > 0]
            active_month = with_bills[0]["key"] if with_bills else curr_key
            
    is_all_months = (active_month == "all")
    
    # Active month label
    if is_all_months:
        active_label = "All Months (Combined Overview)"
        active_bills = all_bills
    else:
        active_bills = bills_by_month.get(active_month, [])
        try:
            ay, am = map(int, active_month.split("-"))
            active_dt = datetime.datetime(ay, am, 1)
            active_label = active_dt.strftime("%B %Y")
        except Exception:
            active_label = active_month
            
    # Calculate month summary
    m_total_bills = len(active_bills)
    m_claimed = sum(b.get("bill_amount", 0.0) for b in active_bills)
    m_passed = sum(b.get("passed_amount", 0.0) for b in active_bills)
    m_pending = max(0.0, m_claimed - m_passed)
    
    step_counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0}
    for b in active_bills:
        st = b.get("current_step", 1)
        if st in step_counts:
            step_counts[st] += 1
            
    month_summary = {
        "key": active_month,
        "label": active_label,
        "is_all": is_all_months,
        "total_bills": m_total_bills,
        "claimed_amount": m_claimed,
        "passed_amount": m_passed,
        "pending_amount": m_pending,
        "clearance_percentage": round((m_passed / m_claimed * 100), 1) if m_claimed > 0 else 0.0,
        "step_counts": step_counts
    }
    
    # Build 21 sites checklist for this specific month
    site_month_bills = {}
    for b in active_bills:
        sid = b["site_id"]
        if sid not in site_month_bills:
            site_month_bills[sid] = []
        site_month_bills[sid].append(b)
        
    # Calculate default suggested dates for new bill in this month
    suggested_from = None
    suggested_to = None
    if not is_all_months and "-" in active_month:
        try:
            sy, sm = map(int, active_month.split("-"))
            num_days = calendar.monthrange(sy, sm)[1]
            suggested_from = f"{sy:04d}-{sm:02d}-01"
            suggested_to = f"{sy:04d}-{sm:02d}-{num_days:02d}"
        except Exception:
            pass
            
    month_preps = get_all_preps_for_month(active_month)
    sites_month_checklist = []
    sites_with_bills = 0
    
    for s in all_sites:
        sid = s["id"]
        sbills = site_month_bills.get(sid, [])
        prep = month_preps.get(sid) or get_site_bill_prep(sid, active_month)
        has_bill = len(sbills) > 0
        if has_bill:
            sites_with_bills += 1
            primary_bill = sbills[0]
            current_step = primary_bill.get("current_step", 1)
        else:
            primary_bill = None
            current_step = 0
            
        b_obj = primary_bill
        p1_done = bool(prep.get("step1_gps_photo"))
        p2_done = bool(prep.get("step2_complain_reg"))
        p3_done = bool(prep.get("step3_rough_est"))
        prep_all_done = (p1_done and p2_done and p3_done)
        has_bill = (b_obj is not None)

        p1_date = prep.get("gps_photo_date") or ""
        p1_details = (str(prep.get('gps_photo_count', 0)) + " Photos Printed" + (" (" + prep.get('gps_photo_remarks') + ")" if prep.get('gps_photo_remarks') else "")) if p1_done else "Pending with Supervisor"
        
        p2_date = prep.get("complain_reg_date") or ""
        p2_details = ("Verified (" + str(prep.get('complain_reg_count', 0)) + " Resolved)" + (" • Ref: " + prep.get('complain_reg_remarks') if prep.get('complain_reg_remarks') else "")) if p2_done else "Pending with Supervisor"
        
        p3_date = prep.get("rough_estimate_date") or ""
        p3_amt = prep.get("rough_estimate_amount", 0.0)
        p3_details = ("Estimated: ₹" + "{:,.2f}".format(p3_amt) + (" (" + prep.get('rough_estimate_remarks') + ")" if prep.get('rough_estimate_remarks') else "")) if p3_done else "Pending with Supervisor"

        step_status_list = [
            {
                "step": 1,
                "name": "GPS Photo Printout",
                "name_hi": "जीपीएस फोटो प्रिंटआउट",
                "short": "GPS Photo",
                "icon": "fa-camera",
                "is_completed": p1_done,
                "is_current": (not p1_done),
                "is_pending": (not p1_done),
                "action_date": p1_date,
                "details": p1_details
            },
            {
                "step": 2,
                "name": "Complain Register Maintained",
                "name_hi": "शिकायत रजिस्टर संधारण",
                "short": "Complain Reg",
                "icon": "fa-book-bookmark",
                "is_completed": p2_done,
                "is_current": (p1_done and not p2_done),
                "is_pending": (not p2_done),
                "action_date": p2_date,
                "details": p2_details
            },
            {
                "step": 3,
                "name": "Rough Estimate of the Bill",
                "name_hi": "बिल रफ एस्टीमेट",
                "short": "Rough Estimate",
                "icon": "fa-calculator",
                "is_completed": p3_done,
                "is_current": (p1_done and p2_done and not p3_done),
                "is_pending": (not p3_done),
                "action_date": p3_date,
                "details": p3_details
            }
        ]

        step_action_meta = {
            1: {
                "date": b_obj.get("step1_date") or (str(b_obj.get("created_at"))[:10] if b_obj and b_obj.get("created_at") else "") if b_obj else "",
                "details": ("Bill No: " + str(b_obj.get("bill_no")) + " • Claimed: ₹" + "{:,.2f}".format(b_obj.get("bill_amount", 0.0))) if b_obj else ""
            },
            2: {
                "date": b_obj.get("step2_date") if b_obj else "",
                "details": ("Memo/Ref: " + str(b_obj.get("step2_ref"))) if b_obj and b_obj.get("step2_ref") else "Submitted to Head Clerk"
            },
            3: {
                "date": b_obj.get("step3_date") if b_obj else "",
                "details": ("Officer: " + str(b_obj.get("step3_officer"))) if b_obj and b_obj.get("step3_officer") else "Verified by Engineer"
            },
            4: {
                "date": b_obj.get("step4_date") if b_obj else "",
                "details": ("Treasury Token: " + str(b_obj.get("step4_token"))) if b_obj and b_obj.get("step4_token") else "Forwarded to Treasury"
            },
            5: {
                "date": b_obj.get("step5_date") if b_obj else "",
                "details": ("Voucher: " + str(b_obj.get("step5_voucher")) + " • Passed: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("step5_voucher") else (("Passed: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("passed_amount") else "Bill Cleared / Order Passed")
            },
            6: {
                "date": b_obj.get("step6_date") if b_obj else "",
                "details": ("UTR: " + str(b_obj.get("step6_utr")) + " • Received: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("step6_utr") else (("Received: ₹" + "{:,.2f}".format(b_obj.get("passed_amount", 0.0))) if b_obj and b_obj.get("passed_amount") else "Payment Received in Bank")
            }
        }

        for sn in range(1, 7):
            meta = BILL_CLEARANCE_STEPS[sn]
            overall_num = sn + 3
            if has_bill:
                is_completed = current_step > sn
                is_current = (current_step == sn)
                is_pending = (current_step < sn)
            else:
                is_completed = False
                is_current = (prep_all_done and sn == 1)
                is_pending = True

            act_info = step_action_meta.get(sn, {})
            step_status_list.append({
                "step": overall_num,
                "clearance_step": sn,
                "name": meta["name"],
                "name_hi": meta["name_hi"],
                "short": meta["short"],
                "icon": meta["icon"],
                "is_completed": is_completed,
                "is_current": is_current,
                "is_pending": is_pending,
                "action_date": act_info.get("date") or "",
                "details": act_info.get("details") or ""
            })
            
        sites_month_checklist.append({
            "site_id": sid,
            "site_name": s["name"],
            "site_code": s["code"],
            "supervisor": s.get("supervisor", ""),
            "contact": s.get("contact", ""),
            "has_bill": has_bill,
            "bills_count": len(sbills),
            "bill": primary_bill,
            "current_step": current_step,
            "step_meta": BILL_CLEARANCE_STEPS.get(current_step) if current_step else None,
            "checklist_steps": step_status_list,
            "suggested_from": suggested_from,
            "suggested_to": suggested_to,
            "prep": prep
        })
        
    month_summary["sites_with_bills"] = sites_with_bills
    month_summary["sites_without_bills"] = len(all_sites) - sites_with_bills
    
    # Month comparison table (Months with bills)
    comparison_table = []
    for m in months_dropdown:
        if m["bills_count"] > 0:
            c_amt = m["claimed_amount"]
            p_amt = m["passed_amount"]
            pct = round((p_amt / c_amt * 100), 1) if c_amt > 0 else 0.0
            comparison_table.append({
                "key": m["key"],
                "label": m["label"],
                "short_label": m["short_label"],
                "bills_count": m["bills_count"],
                "claimed_amount": c_amt,
                "passed_amount": p_amt,
                "clearance_percentage": pct,
                "is_active": (m["key"] == active_month)
            })
            
    return {
        "months_dropdown": months_dropdown,
        "active_month": active_month,
        "month_summary": month_summary,
        "sites_checklist": sites_month_checklist,
        "comparison_table": comparison_table
    }


@db_retry()
def update_site_initial_month(site_id, initial_month):
    """Updates initial_month (Acquisition / Handover month) for a site."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(sites)")
    cols = [col[1] for col in cursor.fetchall()]
    if "initial_month" not in cols:
        cursor.execute("ALTER TABLE sites ADD COLUMN initial_month TEXT")
    cursor.execute("UPDATE sites SET initial_month = ? WHERE id = ?", (initial_month.strip(), int(site_id)))
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return True


@db_retry()
def get_fy_cleared_bills_data(selected_fy=None):
    """
    Returns data for the FY Cleared Status segment:
    - Dedicated view of all 21 sites month-wise across a specific Financial Year (Apr to Mar).
    - Highlights CLEARED status (Step 5 & 6) with amounts and voucher/UTR details.
    - Accurately marks Site Acquired / Initial Month and Pre-Acquisition months.
    """
    import datetime
    import calendar
    
    init_site_bills_table()
    
    conn = get_db()
    c = conn.cursor()
    c.execute("PRAGMA table_info(sites)")
    cols = [col[1] for col in c.fetchall()]
    if "initial_month" not in cols:
        c.execute("ALTER TABLE sites ADD COLUMN initial_month TEXT")
        conn.commit()
        
    all_sites = get_all_sites()
    all_bills = get_all_site_bills()
    
    # Calculate earliest bill per site to backfill initial_month if empty
    site_earliest_bill = {}
    for b in all_bills:
        sid = b["site_id"]
        dt = b.get("period_from") or b.get("period_to") or b.get("step1_date") or b.get("created_at")
        if dt:
            mk = str(dt).strip()[:7]
            if sid not in site_earliest_bill or mk < site_earliest_bill[sid]:
                site_earliest_bill[sid] = mk
                
    # Update initial_month for sites if null
    for s in all_sites:
        sid = s["id"]
        im = s.get("initial_month")
        if not im:
            im = site_earliest_bill.get(sid) or "2026-04"
            c.execute("UPDATE sites SET initial_month = ? WHERE id = ?", (im, sid))
            s["initial_month"] = im
    conn.commit()
    conn.close()
    
    # Reload sites with initial_month
    all_sites = get_all_sites()
    
    # Determine Financial Year (FY)
    # India FY: April 1 to March 31
    now = datetime.datetime.now()
    if now.month >= 4:
        curr_fy_start = now.year
    else:
        curr_fy_start = now.year - 1
    curr_fy_key = f"{curr_fy_start}-{curr_fy_start+1}"
    
    # Build list of available FYs
    fy_options = []
    for ys in range(curr_fy_start + 1, curr_fy_start - 3, -1):
        k = f"{ys}-{ys+1}"
        fy_options.append({
            "key": k,
            "label": f"FY {ys}-{str(ys+1)[2:]} (Apr {ys} – Mar {ys+1})",
            "short_label": f"FY {ys}-{str(ys+1)[2:]}",
            "start_year": ys,
            "end_year": ys + 1,
            "is_current": (k == curr_fy_key)
        })
        
    active_fy = selected_fy if selected_fy else curr_fy_key
    try:
        fy_start_yr, fy_end_yr = map(int, active_fy.split("-"))
    except Exception:
        fy_start_yr, fy_end_yr = curr_fy_start, curr_fy_start + 1
        active_fy = curr_fy_key
        
    # The 12 months of this FY: Apr(ys) to Mar(ys+1)
    fy_months = []
    # Apr to Dec of fy_start_yr (months 4..12)
    for m in range(4, 13):
        dt = datetime.datetime(fy_start_yr, m, 1)
        fy_months.append({
            "key": dt.strftime("%Y-%m"),
            "month_num": m,
            "year": fy_start_yr,
            "name": dt.strftime("%B"),
            "short": dt.strftime("%b"),
            "full_label": dt.strftime("%b %Y"),
            "col_index": m - 3
        })
    # Jan to Mar of fy_end_yr (months 1..3)
    for m in range(1, 4):
        dt = datetime.datetime(fy_end_yr, m, 1)
        fy_months.append({
            "key": dt.strftime("%Y-%m"),
            "month_num": m,
            "year": fy_end_yr,
            "name": dt.strftime("%B"),
            "short": dt.strftime("%b"),
            "full_label": dt.strftime("%b %Y"),
            "col_index": m + 9
        })
        
    # Helper to get bill month key 'YYYY-MM'
    def bill_m_key(b):
        d_str = b.get("period_to") or b.get("period_from") or b.get("step1_date") or b.get("created_at")
        if d_str:
            return str(d_str).strip()[:7]
        return "unknown"

    # Index bills by (site_id, month_key)
    bills_by_site_month = {}
    for b in all_bills:
        sid = b["site_id"]
        mk = bill_m_key(b)
        k = (sid, mk)
        if k not in bills_by_site_month:
            bills_by_site_month[k] = []
        bills_by_site_month[k].append(b)
        
    # Build Matrix for every site
    sites_matrix = []
    monthly_column_totals = {m["key"]: {"cleared_amt": 0.0, "cleared_count": 0, "pipeline_amt": 0.0, "pipeline_count": 0} for m in fy_months}
    
    fy_grand_cleared = 0.0
    fy_grand_claimed = 0.0
    total_cleared_bills_count = 0
    sites_with_cleared = 0
    
    for s in all_sites:
        sid = s["id"]
        s_initial_month = s.get("initial_month") or "2026-04"
        
        try:
            iy, im = map(int, s_initial_month.split("-"))
            s_initial_label = datetime.datetime(iy, im, 1).strftime("%b %Y")
        except Exception:
            s_initial_label = s_initial_month
            
        site_cleared_amt = 0.0
        site_claimed_amt = 0.0
        site_cleared_count = 0
        site_pipeline_count = 0
        site_active_months_count = 0
        
        month_cells = []
        for m in fy_months:
            mk = m["key"]
            sbills = bills_by_site_month.get((sid, mk), [])
            
            is_pre_acq = (mk < s_initial_month)
            is_initial_month = (mk == s_initial_month)
            
            if not is_pre_acq:
                site_active_months_count += 1
                
            cleared_bill = None
            pipeline_bill = None
            
            for b in sbills:
                st = b.get("current_step", 1)
                site_claimed_amt += b.get("bill_amount", 0.0)
                if st in (5, 6):
                    cleared_bill = b
                else:
                    pipeline_bill = b
                    
            if cleared_bill:
                st = cleared_bill.get("current_step", 5)
                amt = cleared_bill.get("passed_amount") or cleared_bill.get("bill_amount", 0.0)
                site_cleared_amt += amt
                site_cleared_count += 1
                total_cleared_bills_count += 1
                monthly_column_totals[mk]["cleared_amt"] += amt
                monthly_column_totals[mk]["cleared_count"] += 1
                
                cell_data = {
                    "month_key": mk,
                    "month_short": m["short"],
                    "month_label": m["full_label"],
                    "status_type": "cleared",
                    "current_step": st,
                    "step_name": "Payment Received" if st == 6 else "Bill Cleared",
                    "amount": amt,
                    "claimed_amount": cleared_bill.get("bill_amount", 0.0),
                    "bill_no": cleared_bill.get("bill_no"),
                    "bill_id": cleared_bill.get("id"),
                    "voucher_utr": cleared_bill.get("step6_utr") or cleared_bill.get("step5_voucher") or cleared_bill.get("step4_token") or "",
                    "cleared_date": cleared_bill.get("step6_date") or cleared_bill.get("step5_date") or "",
                    "is_initial_month": is_initial_month,
                    "initial_label": s_initial_label,
                    "is_pre_acq": False
                }
            elif pipeline_bill:
                st = pipeline_bill.get("current_step", 1)
                p_amt = pipeline_bill.get("bill_amount", 0.0)
                site_pipeline_count += 1
                monthly_column_totals[mk]["pipeline_amt"] += p_amt
                monthly_column_totals[mk]["pipeline_count"] += 1
                
                cell_data = {
                    "month_key": mk,
                    "month_short": m["short"],
                    "month_label": m["full_label"],
                    "status_type": "pipeline",
                    "current_step": st,
                    "step_name": BILL_CLEARANCE_STEPS.get(st, {}).get("name", f"Step {st}"),
                    "amount": p_amt,
                    "claimed_amount": p_amt,
                    "bill_no": pipeline_bill.get("bill_no"),
                    "bill_id": pipeline_bill.get("id"),
                    "is_initial_month": is_initial_month,
                    "initial_label": s_initial_label,
                    "is_pre_acq": False
                }
            elif is_initial_month:
                cell_data = {
                    "month_key": mk,
                    "month_short": m["short"],
                    "month_label": m["full_label"],
                    "status_type": "initial_only",
                    "is_initial_month": True,
                    "initial_label": s_initial_label,
                    "is_pre_acq": False
                }
            elif is_pre_acq:
                cell_data = {
                    "month_key": mk,
                    "month_short": m["short"],
                    "month_label": m["full_label"],
                    "status_type": "pre_acq",
                    "is_initial_month": False,
                    "initial_label": s_initial_label,
                    "is_pre_acq": True
                }
            else:
                cell_data = {
                    "month_key": mk,
                    "month_short": m["short"],
                    "month_label": m["full_label"],
                    "status_type": "unbilled",
                    "is_initial_month": False,
                    "is_pre_acq": False
                }
                
            month_cells.append(cell_data)
            
        if site_cleared_count > 0:
            sites_with_cleared += 1
            
        fy_grand_cleared += site_cleared_amt
        fy_grand_claimed += site_claimed_amt
        
        sites_matrix.append({
            "site_id": sid,
            "site_code": s["code"],
            "site_name": s["name"],
            "supervisor": s.get("supervisor", ""),
            "contact": s.get("contact", ""),
            "initial_month": s_initial_month,
            "initial_label": s_initial_label,
            "month_cells": month_cells,
            "total_cleared_amt": site_cleared_amt,
            "total_claimed_amt": site_claimed_amt,
            "cleared_count": site_cleared_count,
            "pipeline_count": site_pipeline_count,
            "active_months_count": site_active_months_count
        })
        
    sites_matrix.sort(key=lambda x: (x["site_code"] or f"{x['site_id']:02d}"))
    
    fy_grand_pipeline = max(0.0, fy_grand_claimed - fy_grand_cleared)
    clearance_pct = round((fy_grand_cleared / fy_grand_claimed * 100), 1) if fy_grand_claimed > 0 else 0.0
    
    fy_summary = {
        "active_fy": active_fy,
        "fy_label": f"FY {active_fy.replace('-', '–')}",
        "total_cleared_amt": fy_grand_cleared,
        "total_claimed_amt": fy_grand_claimed,
        "total_pipeline_amt": fy_grand_pipeline,
        "clearance_rate": clearance_pct,
        "cleared_bills_count": total_cleared_bills_count,
        "sites_with_cleared": sites_with_cleared,
        "total_sites": len(all_sites)
    }
    
    return {
        "fy_options": fy_options,
        "active_fy": active_fy,
        "fy_summary": fy_summary,
        "fy_months": fy_months,
        "sites_matrix": sites_matrix,
        "monthly_column_totals": monthly_column_totals
    }


# =====================================================================
# PRE-BILL FIELD PREPARATION & SUPERVISOR VERIFICATION WORKFLOW
# 3 Steps Before Bill Creation:
# 1st - GPS Photo Printout
# 2nd - Complain Register Maintained
# 3rd - Rough Estimate of the Bill
# =====================================================================

PRE_BILL_STEPS = {
    "pre_1": {
        "step_key": "step1_gps_photo",
        "num": 1,
        "name": "GPS Photo Printout",
        "name_hi": "जीपीएस फोटो प्रिंटआउट",
        "short": "GPS Photos",
        "icon": "fa-camera",
        "role": "Supervisor",
        "color": "cyan",
        "badge": "bg-cyan-50 text-cyan-800 border-cyan-300"
    },
    "pre_2": {
        "step_key": "step2_complain_reg",
        "num": 2,
        "name": "Complain Register Maintained",
        "name_hi": "शिकायत रजिस्टर संधारण",
        "short": "Complain Reg",
        "icon": "fa-book-bookmark",
        "role": "Supervisor",
        "color": "teal",
        "badge": "bg-teal-50 text-teal-800 border-teal-300"
    },
    "pre_3": {
        "step_key": "step3_rough_est",
        "num": 3,
        "name": "Rough Estimate of the Bill",
        "name_hi": "बिल रफ एस्टीमेट",
        "short": "Rough Estimate",
        "icon": "fa-calculator",
        "role": "Supervisor",
        "color": "amber",
        "badge": "bg-amber-50 text-amber-800 border-amber-300"
    }
}


@db_retry()
def init_bill_preparations_table():
    """Ensures site_bill_preparations table exists with locking and amendment fields."""
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS site_bill_preparations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id INTEGER NOT NULL,
            month_key TEXT NOT NULL,
            bill_id INTEGER,
            supervisor_name TEXT,
            supervisor_phone TEXT,
            step1_gps_photo INTEGER DEFAULT 0,
            gps_photo_date TEXT,
            gps_photo_count INTEGER DEFAULT 0,
            gps_photo_remarks TEXT,
            step2_complain_reg INTEGER DEFAULT 0,
            complain_reg_date TEXT,
            complain_reg_count INTEGER DEFAULT 0,
            complain_reg_remarks TEXT,
            step3_rough_est INTEGER DEFAULT 0,
            rough_estimate_amount REAL DEFAULT 0.0,
            rough_estimate_date TEXT,
            rough_estimate_remarks TEXT,
            is_submitted INTEGER DEFAULT 0,
            submitted_at TEXT,
            is_locked INTEGER DEFAULT 0,
            amendment_status TEXT DEFAULT 'none',
            amendment_reason TEXT,
            amendment_requested_at TEXT,
            amendment_action_at TEXT,
            amendment_action_by TEXT,
            amendment_action_notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(site_id, month_key)
        )
    """)
    conn.commit()
    conn.close()


@db_retry()
def get_site_bill_prep(site_id, month_key):
    """Returns the preparation record for a site and month."""
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    row = c.execute("SELECT * FROM site_bill_preparations WHERE site_id = ? AND month_key = ?", (int(site_id), month_key.strip())).fetchone()
    conn.close()
    if row:
        return dict(row)
    return {
        "id": None,
        "site_id": int(site_id),
        "month_key": month_key.strip(),
        "bill_id": None,
        "supervisor_name": "",
        "supervisor_phone": "",
        "step1_gps_photo": 0,
        "gps_photo_date": "",
        "gps_photo_count": 0,
        "gps_photo_remarks": "",
        "step2_complain_reg": 0,
        "complain_reg_date": "",
        "complain_reg_count": 0,
        "complain_reg_remarks": "",
        "step3_rough_est": 0,
        "rough_estimate_amount": 0.0,
        "rough_estimate_date": "",
        "rough_estimate_remarks": "",
        "is_submitted": 0,
        "submitted_at": None,
        "is_locked": 0,
        "amendment_status": "none",
        "amendment_reason": "",
        "amendment_requested_at": None
    }


@db_retry()
def get_site_bill_prep_by_id(prep_id):
    """Returns preparation record by its ID."""
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    row = c.execute("""
        SELECT p.*, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor
        FROM site_bill_preparations p
        JOIN sites s ON p.site_id = s.id
        WHERE p.id = ?
    """, (int(prep_id),)).fetchone()
    conn.close()
    return dict(row) if row else None


@db_retry()
def get_all_preps_for_month(month_key):
    """Returns a dictionary {site_id: prep_dict} for all sites in a given month."""
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    rows = c.execute("SELECT * FROM site_bill_preparations WHERE month_key = ?", (month_key.strip(),)).fetchall()
    conn.close()
    return {r["site_id"]: dict(r) for r in rows}


@db_retry()
def save_site_bill_prep(site_id, month_key, data, is_supervisor=True, user_name="", user_phone=""):
    """
    Saves supervisor pre-bill steps with one-time lock protection.
    If supervisor tries to edit a locked record without owner approval, it is rejected.
    """
    import datetime
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    existing = c.execute("SELECT * FROM site_bill_preparations WHERE site_id = ? AND month_key = ?", (int(site_id), month_key.strip())).fetchone()
    
    if existing:
        ex = dict(existing)
        # One-time input constraint for supervisor:
        if is_supervisor and ex.get("is_locked") and ex.get("amendment_status") != "approved":
            conn.close()
            return {
                "success": False,
                "message": "Yeh record lock ho chuka hai! Badlaav karne ke liye kripya Owner ko Amendment Request bhejein."
            }
            
        c.execute("""
            UPDATE site_bill_preparations SET
                supervisor_name = ?,
                supervisor_phone = ?,
                step1_gps_photo = ?,
                gps_photo_date = ?,
                gps_photo_count = ?,
                gps_photo_remarks = ?,
                step2_complain_reg = ?,
                complain_reg_date = ?,
                complain_reg_count = ?,
                complain_reg_remarks = ?,
                step3_rough_est = ?,
                rough_estimate_amount = ?,
                rough_estimate_date = ?,
                rough_estimate_remarks = ?,
                is_submitted = 1,
                submitted_at = ?,
                is_locked = 1,
                amendment_status = 'none',
                updated_at = ?
            WHERE id = ?
        """, (
            data.get("supervisor_name") or user_name or ex.get("supervisor_name", ""),
            data.get("supervisor_phone") or user_phone or ex.get("supervisor_phone", ""),
            1 if (data.get("step1_gps_photo") in [1, "1", True, "on"]) else 0,
            str(data.get("gps_photo_date", "")).strip(),
            int(data.get("gps_photo_count") or 0),
            str(data.get("gps_photo_remarks", "")).strip(),
            1 if (data.get("step2_complain_reg") in [1, "1", True, "on"]) else 0,
            str(data.get("complain_reg_date", "")).strip(),
            int(data.get("complain_reg_count") or 0),
            str(data.get("complain_reg_remarks", "")).strip(),
            1 if (data.get("step3_rough_est") in [1, "1", True, "on"]) else 0,
            float(data.get("rough_estimate_amount") or 0.0),
            str(data.get("rough_estimate_date", "")).strip(),
            str(data.get("rough_estimate_remarks", "")).strip(),
            now_str,
            now_str,
            ex["id"]
        ))
        prep_id = ex["id"]
    else:
        c.execute("""
            INSERT INTO site_bill_preparations (
                site_id, month_key, supervisor_name, supervisor_phone,
                step1_gps_photo, gps_photo_date, gps_photo_count, gps_photo_remarks,
                step2_complain_reg, complain_reg_date, complain_reg_count, complain_reg_remarks,
                step3_rough_est, rough_estimate_amount, rough_estimate_date, rough_estimate_remarks,
                is_submitted, submitted_at, is_locked, amendment_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 1, 'none', ?, ?)
        """, (
            int(site_id),
            month_key.strip(),
            data.get("supervisor_name") or user_name or "Supervisor",
            data.get("supervisor_phone") or user_phone or "",
            1 if (data.get("step1_gps_photo") in [1, "1", True, "on"]) else 0,
            str(data.get("gps_photo_date", "")).strip(),
            int(data.get("gps_photo_count") or 0),
            str(data.get("gps_photo_remarks", "")).strip(),
            1 if (data.get("step2_complain_reg") in [1, "1", True, "on"]) else 0,
            str(data.get("complain_reg_date", "")).strip(),
            int(data.get("complain_reg_count") or 0),
            str(data.get("complain_reg_remarks", "")).strip(),
            1 if (data.get("step3_rough_est") in [1, "1", True, "on"]) else 0,
            float(data.get("rough_estimate_amount") or 0.0),
            str(data.get("rough_estimate_date", "")).strip(),
            str(data.get("rough_estimate_remarks", "")).strip(),
            now_str,
            now_str,
            now_str
        ))
        prep_id = c.lastrowid
        
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return {
        "success": True,
        "prep_id": prep_id,
        "message": "Field preparation steps submitted successfully and locked."
    }


@db_retry()
def request_bill_prep_amendment(prep_id, reason, supervisor_name=None):
    """Supervisor raises an amendment request to the Owner."""
    import datetime
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    c.execute("""
        UPDATE site_bill_preparations SET
            amendment_status = 'pending',
            amendment_reason = ?,
            amendment_requested_at = ?,
            updated_at = ?
        WHERE id = ?
    """, (reason.strip(), now_str, now_str, int(prep_id)))
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return {"success": True, "message": "Amendment request successfully sent to Owner for approval."}


@db_retry()
def approve_bill_prep_amendment(prep_id, approved_by="Sandip Kumar"):
    """Owner approves amendment request, unlocking the record for supervisor edit."""
    import datetime
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    c.execute("""
        UPDATE site_bill_preparations SET
            amendment_status = 'approved',
            is_locked = 0,
            amendment_action_at = ?,
            amendment_action_by = ?,
            updated_at = ?
        WHERE id = ?
    """, (now_str, approved_by, now_str, int(prep_id)))
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return {"success": True, "message": "Amendment approved. Record unlocked for supervisor to edit."}


@db_retry()
def reject_bill_prep_amendment(prep_id, notes="", rejected_by="Sandip Kumar"):
    """Owner rejects amendment request, keeping record locked."""
    import datetime
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    c.execute("""
        UPDATE site_bill_preparations SET
            amendment_status = 'rejected',
            is_locked = 1,
            amendment_action_at = ?,
            amendment_action_by = ?,
            amendment_action_notes = ?,
            updated_at = ?
        WHERE id = ?
    """, (now_str, rejected_by, notes.strip(), now_str, int(prep_id)))
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return {"success": True, "message": "Amendment request rejected. Record remains locked."}


@db_retry()
def get_pending_amendment_requests():
    """Returns all pending amendment requests for the Owner dashboard."""
    init_bill_preparations_table()
    conn = get_db()
    c = conn.cursor()
    rows = c.execute("""
        SELECT p.*, s.name as site_name, s.code as site_code, s.supervisor as site_supervisor, s.contact as site_contact
        FROM site_bill_preparations p
        JOIN sites s ON p.site_id = s.id
        WHERE p.amendment_status = 'pending'
        ORDER BY p.amendment_requested_at DESC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ========================================================
# DATA SHARING / SHARED DOCUMENTS MODULE
# ========================================================

@db_retry()
def init_shared_documents_table():
    """Initializes shared_documents table with share_scope (office, all_sites, site)."""
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS shared_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            category TEXT DEFAULT 'General Document',
            share_scope TEXT DEFAULT 'office',
            site_id INTEGER,
            site_name TEXT,
            filename TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            file_type TEXT NOT NULL,
            file_extension TEXT NOT NULL,
            file_size_bytes INTEGER DEFAULT 0,
            file_size_formatted TEXT,
            uploader_name TEXT NOT NULL,
            uploader_role TEXT NOT NULL,
            uploader_phone TEXT,
            uploader_id INTEGER,
            notes TEXT,
            download_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("PRAGMA table_info(shared_documents)")
    cols = [r[1] for r in c.fetchall()]
    if "share_scope" not in cols:
        c.execute("ALTER TABLE shared_documents ADD COLUMN share_scope TEXT DEFAULT 'office'")
    conn.commit()
    conn.close()


@db_retry()
def add_shared_document(title, category, site_id, filename, original_filename,
                        file_type, file_extension, file_size_bytes, file_size_formatted,
                        uploader_name, uploader_role, uploader_phone=None, uploader_id=None, notes=None,
                        share_scope="office"):
    """Inserts a newly shared document with sharing scope (office, all_sites, site)."""
    init_shared_documents_table()
    site_name = None
    if site_id:
        s = get_site_by_id(int(site_id))
        if s:
            site_name = s.get("name")

    valid_scope = (share_scope or "office").lower().strip()
    if valid_scope not in ["office", "all_sites", "site"]:
        valid_scope = "office"
            
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        INSERT INTO shared_documents (
            title, category, share_scope, site_id, site_name, filename, original_filename,
            file_type, file_extension, file_size_bytes, file_size_formatted,
            uploader_name, uploader_role, uploader_phone, uploader_id, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        title.strip(),
        category.strip() if category else "General Document",
        valid_scope,
        int(site_id) if site_id else None,
        site_name,
        filename.strip(),
        original_filename.strip(),
        file_type.lower().strip(),
        file_extension.lower().strip(),
        int(file_size_bytes or 0),
        file_size_formatted or "0 KB",
        uploader_name.strip() if uploader_name else "Supervisor",
        uploader_role.strip() if uploader_role else "Staff",
        str(uploader_phone).strip() if uploader_phone else None,
        int(uploader_id) if uploader_id else None,
        notes.strip() if notes else None
    ))
    doc_id = c.lastrowid
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return doc_id


@db_retry()
def get_shared_documents(site_id=None, file_type=None, category=None, search=None, share_scope=None, is_owner=True, user_site_id=None):
    """Retrieves list of shared documents with permission-based scoping and filtering."""
    init_shared_documents_table()
    conn = get_db()
    c = conn.cursor()
    
    query = "SELECT * FROM shared_documents WHERE 1=1"
    params = []
    
    # 1. STRICT ACCESS CONTROL:
    if not is_owner:
        # Non-owners (Supervisors/Workers) can NEVER see 'office' documents!
        if user_site_id and str(user_site_id).isdigit():
            query += " AND (share_scope = 'all_sites' OR (share_scope = 'site' AND site_id = ?))"
            params.append(int(user_site_id))
        else:
            query += " AND share_scope = 'all_sites'"
    else:
        # Owner can filter by scope (office, all_sites, site)
        if share_scope and share_scope != "all":
            query += " AND share_scope = ?"
            params.append(share_scope.lower().strip())
    
    if site_id and str(site_id).isdigit():
        query += " AND site_id = ?"
        params.append(int(site_id))
        
    if file_type and file_type != "all":
        query += " AND file_type = ?"
        params.append(file_type.lower())
        
    if category and category != "all":
        query += " AND category = ?"
        params.append(category)
        
    if search:
        search_like = f"%{search.strip()}%"
        query += " AND (title LIKE ? OR original_filename LIKE ? OR uploader_name LIKE ? OR site_name LIKE ? OR notes LIKE ?)"
        params.extend([search_like, search_like, search_like, search_like, search_like])
        
    query += " ORDER BY created_at DESC, id DESC"
    
    rows = c.execute(query, params).fetchall()
    conn.close()
    
    return [dict(r) for r in rows]



@db_retry()
def get_shared_document_by_id(doc_id):
    """Returns single shared document by id."""
    init_shared_documents_table()
    conn = get_db()
    c = conn.cursor()
    row = c.execute("SELECT * FROM shared_documents WHERE id = ?", (int(doc_id),)).fetchone()
    conn.close()
    return dict(row) if row else None


@db_retry()
def delete_shared_document(doc_id):
    """Deletes a shared document from database."""
    init_shared_documents_table()
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM shared_documents WHERE id = ?", (int(doc_id),))
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return True


@db_retry()
def increment_doc_download_count(doc_id):
    """Increments download count for document."""
    init_shared_documents_table()
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE shared_documents SET download_count = download_count + 1 WHERE id = ?", (int(doc_id),))
    conn.commit()
    conn.close()


@db_retry()
def get_shared_docs_stats(is_owner=True, user_site_id=None):
    """Returns total counts by file type, filtered by user visibility."""
    init_shared_documents_table()
    conn = get_db()
    c = conn.cursor()

    base_where = "WHERE 1=1"
    params = []
    if not is_owner:
        if user_site_id and str(user_site_id).isdigit():
            base_where += " AND (share_scope = 'all_sites' OR (share_scope = 'site' AND site_id = ?))"
            params.append(int(user_site_id))
        else:
            base_where += " AND share_scope = 'all_sites'"
    
    rows = c.execute(f"SELECT file_type, COUNT(*) as cnt FROM shared_documents {base_where} GROUP BY file_type", params).fetchall()
    counts = {r["file_type"]: r["cnt"] for r in rows}
    
    total = c.execute(f"SELECT COUNT(*) FROM shared_documents {base_where}", params).fetchone()[0]
    total_sites_active = c.execute(f"SELECT COUNT(DISTINCT site_id) FROM shared_documents {base_where} AND site_id IS NOT NULL", params).fetchone()[0]

    # Scope breakdown for Owner
    office_count = 0
    all_sites_count = 0
    site_specific_count = 0
    if is_owner:
        scope_rows = c.execute("SELECT share_scope, COUNT(*) as cnt FROM shared_documents GROUP BY share_scope").fetchall()
        scope_map = {r["share_scope"]: r["cnt"] for r in scope_rows}
        office_count = scope_map.get("office", 0)
        all_sites_count = scope_map.get("all_sites", 0)
        site_specific_count = scope_map.get("site", 0)

    conn.close()
    
    return {
        "total": total,
        "pdf": counts.get("pdf", 0),
        "excel": counts.get("excel", 0),
        "word": counts.get("word", 0),
        "image": counts.get("image", 0),
        "other": counts.get("other", 0) + counts.get("document", 0),
        "sites_active": total_sites_active,
        "office_count": office_count,
        "all_sites_count": all_sites_count,
        "site_specific_count": site_specific_count
    }


# =====================================================================
# DAILY DPR SHEET METHODS (Exact Matching Physical Photo Form)
# =====================================================================
def save_daily_dpr_sheet(site_id, report_date, supervisor_name="", supervisor_phone="",
                         sub_supervisor_name="", sub_supervisor_phone="", rows_json="[]",
                         new_connection="", connection_repairing="", motor_starter_repair="",
                         main_pipe_repairing="", new_motor_starter="", other_work="", status="submitted"):
    """
    Saves or updates the single daily DPR sheet for a site and date.
    Maintains 1 DPR per site per day and auto-syncs to cloud.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO daily_dpr_sheets (
            site_id, report_date, supervisor_name, supervisor_phone,
            sub_supervisor_name, sub_supervisor_phone, rows_json,
            new_connection, connection_repairing, motor_starter_repair,
            main_pipe_repairing, new_motor_starter, other_work, status,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT(site_id, report_date) DO UPDATE SET
            supervisor_name = excluded.supervisor_name,
            supervisor_phone = excluded.supervisor_phone,
            sub_supervisor_name = excluded.sub_supervisor_name,
            sub_supervisor_phone = excluded.sub_supervisor_phone,
            rows_json = excluded.rows_json,
            new_connection = excluded.new_connection,
            connection_repairing = excluded.connection_repairing,
            motor_starter_repair = excluded.motor_starter_repair,
            main_pipe_repairing = excluded.main_pipe_repairing,
            new_motor_starter = excluded.new_motor_starter,
            other_work = excluded.other_work,
            status = excluded.status,
            updated_at = CURRENT_TIMESTAMP
    """, (
        int(site_id), str(report_date).strip(),
        str(supervisor_name or "").strip(), str(supervisor_phone or "").strip(),
        str(sub_supervisor_name or "").strip(), str(sub_supervisor_phone or "").strip(),
        str(rows_json or "[]").strip(),
        str(new_connection or "").strip(), str(connection_repairing or "").strip(),
        str(motor_starter_repair or "").strip(), str(main_pipe_repairing or "").strip(),
        str(new_motor_starter or "").strip(), str(other_work or "").strip(),
        str(status or "submitted").strip()
    ))
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return get_daily_dpr_sheet(site_id, report_date)


def get_daily_dpr_sheet(site_id, report_date):
    """Fetches the daily DPR sheet for a specific site and date."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT d.*, s.name as site_name, s.code as site_code, s.location as site_location
        FROM daily_dpr_sheets d
        JOIN sites s ON d.site_id = s.id
        WHERE d.site_id = ? AND d.report_date = ?
    """, (int(site_id), str(report_date).strip()))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_daily_dpr_sheet_by_id(sheet_id):
    """Fetches daily DPR sheet by ID."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT d.*, s.name as site_name, s.code as site_code, s.location as site_location
        FROM daily_dpr_sheets d
        JOIN sites s ON d.site_id = s.id
        WHERE d.id = ?
    """, (int(sheet_id),))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_daily_dpr_sheets_for_date(report_date):
    """Fetches all daily DPR sheets submitted for a given date across all sites."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT d.*, s.name as site_name, s.code as site_code, s.location as site_location
        FROM daily_dpr_sheets d
        JOIN sites s ON d.site_id = s.id
        WHERE d.report_date = ?
        ORDER BY d.site_id ASC
    """, (str(report_date).strip(),))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def delete_daily_dpr_sheet(sheet_id):
    """Deletes a daily DPR sheet."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM daily_dpr_sheets WHERE id = ?", (int(sheet_id),))
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    _notify_cloud_backup()
    return affected > 0
