# -*- coding: utf-8 -*-
"""
Main Flask Web Application for Multi-Site Material Consumption Tracker.
"""

from flask import Flask, render_template, request, jsonify, send_file, redirect, url_for, flash, send_from_directory, session, make_response
import datetime
import os
import uuid
import json
import urllib.request
import urllib.parse
import base64
import re
import io
import database
import exporter
import ocr_extractor
import photo_service

app = Flask(__name__)
app.secret_key = "construction-material-secret-key-19-sites"
app.permanent_session_lifetime = datetime.timedelta(days=365)

def _safe_int(val, default=0):
    """Safely parse int values from forms/JSON without crashing on blank strings."""
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default

def _safe_float(val, default=0.0):
    """Safely parse float values from forms/JSON without crashing on blank strings."""
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default

def _is_master_owner():
    """True only for Head Office Master Owner mode (never when locked to a supervisor site)."""
    user_site_id = session.get("site_id")
    role = session.get("role")
    return (session.get("is_owner", False) or role == "owner" or session.get("worker_phone") == "9835180075") and not user_site_id

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    full_path = os.path.join(UPLOAD_FOLDER, filename)
    if os.path.isfile(full_path):
        return send_from_directory(UPLOAD_FOLDER, filename)
    if filename.startswith("materials/"):
        fallback = os.path.join(UPLOAD_FOLDER, "materials", "fittings.jpg")
        if os.path.isfile(fallback):
            return send_file(fallback, mimetype="image/jpeg")
    return "", 404

# Ensure DB is created on startup
database.init_db()

@app.context_processor
def inject_common():
    if request.endpoint in ("login_page", "logout_user"):
        return {}

    user_site_id = session.get("site_id", None)
    user_role = session.get("role", "guest")
    # Master owner mode is ONLY active if logged in as head-office owner without being locked to a supervisor site
    is_owner_admin = (session.get("is_owner", False) or user_role == "owner") and not user_site_id
    
    all_sites = database.get_all_sites()
    if user_site_id:
        visible_sites = [s for s in all_sites if s["id"] == int(user_site_id)]
    else:
        visible_sites = all_sites

    open_complaints_count = database.get_open_complaints_count(int(user_site_id) if user_site_id else None)
    
    # 7:30 PM - 8:30 PM IST Daily DPR Reminder
    now_ist = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    current_minutes = now_ist.hour * 60 + now_ist.minute
    is_evening_reminder = (current_minutes >= 1170) # After 7:30 PM IST
    
    dpr_pending_for_user = False
    if user_site_id and not is_owner_admin:
        today_ymd = now_ist.strftime("%Y-%m-%d")
        existing_sheet = database.get_daily_dpr_sheet(int(user_site_id), today_ymd)
        dpr_pending_for_user = (existing_sheet is None)

    return {
        "show_dpr_reminder": (is_evening_reminder and dpr_pending_for_user),
        "is_evening_dpr_window": (1170 <= current_minutes <= 1230),
        "current_date": (datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d"),
        "now_year": (datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)).year,
        "user_role": user_role,
        "user_name": session.get("worker_name", ""),
        "user_site_id": user_site_id,
        "user_site_name": session.get("site_name", ""),
        "locked_site_id": int(user_site_id) if user_site_id else None,
        "all_sites_list": visible_sites,
        "is_owner": is_owner_admin,
        "is_master_owner": is_owner_admin,
        "open_complaints_count": open_complaints_count
    }

@app.before_request
def ensure_canonical_and_auth():
    host = request.host.lower()
    if "ms-sandipkumar-tracker.onrender.com" in host or ("sandipkumar-tracker.onrender.com" in host and "-i4ub" not in host):
        url = request.url.replace("ms-sandipkumar-tracker.onrender.com", "sandipkumar-tracker-i4ub.onrender.com").replace("sandipkumar-tracker.onrender.com", "sandipkumar-tracker-i4ub.onrender.com")
        return redirect(url, code=301)

    if request.method == "OPTIONS":
        return None

    # Public paths that never require login
    path = request.path
    if (path.startswith("/static") or 
        path.startswith("/uploads") or 
        path in ["/", "/login", "/api/auth/worker-login", "/api/auth/supervisor-login", "/api/owner/login", 
                 "/api/owner/logout", "/api/owner/status", "/logout", "/manifest.json", "/sw.js", 
                 "/api/live-status", "/api/app-version", "/health", "/ping", "/website", 
                 "/download-apk", "/download/html-templates", "/download/desktop-launcher"] or
        path.startswith("/worker/") or 
        path == "/api/worker/ping"):
        return None

    role = session.get("role")
    is_owner = session.get("is_owner", False) or role == "owner"

    # Allow desktop/API scripts authenticated via Master Admin PIN
    if not role and not is_owner:
        req_pin = (request.headers.get("X-Admin-PIN") or request.args.get("pin") or "").strip()
        if not req_pin and request.is_json:
            req_pin = str((request.get_json(silent=True) or {}).get("pin", "")).strip()
        if req_pin == "Sandip@@12":
            return None

    # If worker is logged in, restrict to worker portal only (privacy protection)
    # BUT if worker role is Data Entry / DEO, allow them to also access daily entry!
    if role == "worker":
        allowed_worker_paths = ["/my-attendance", "/logout", "/api/worker/ping"]
        worker_role = session.get("worker_role", "")
        if worker_role in ["Data Entry", "DEO"]:
            allowed_worker_paths.extend(["/entry", "/daily-entry", "/api/entries", "/api/scan-slip", "/api/parse-text"])
        # Allow workers and staff to access data sharing segment
        if path.startswith("/data-sharing") or path.startswith("/shared-docs") or path.startswith("/api/shared-docs"):
            return None
        if path not in allowed_worker_paths:
            if path.startswith("/api/"):
                return jsonify({"success": False, "message": "Access restricted for worker role."}), 403
            return redirect(url_for("my_attendance_portal"))

    # Require login for ALL non-public application pages, exports, and APIs
    if not role and not is_owner:
        if path.startswith("/api/"):
            return jsonify({"success": False, "message": "Authentication required. Please log in."}), 401
        return redirect(url_for("login_page"))


# Smart Working-Hours Keep-Alive (06:00 AM to 12:00 AM IST) & 10:30 AM GPS Attendance Auto-Sync
def _start_keep_alive_daemon():
    def ping_worker():
        import time
        import urllib.request
        import datetime
        # Wait 45 seconds after boot to let server warm up
        time.sleep(45)
        live_url = "https://sandipkumar-tracker-i4ub.onrender.com/ping"
        last_synced_date = None
        while True:
            try:
                ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
                current_hour = ist_now.hour

                # 1. Active Working Window: 05:00 AM to 11:59 PM IST (hours 5 through 23)
                # Keep server warm and awake so supervisors NEVER see a loading/sleep screen!
                if 5 <= current_hour < 24:
                    try:
                        import ssl
                        ssl_ctx = ssl.create_default_context()
                        ssl_ctx.check_hostname = False
                        ssl_ctx.verify_mode = ssl.CERT_NONE
                        req = urllib.request.Request(
                            live_url,
                            headers={"User-Agent": "SandipTracker-KeepAlive/2.0"}
                        )
                        urllib.request.urlopen(req, timeout=15, context=ssl_ctx)
                    except Exception:
                        pass

                # 2. Check IST time for 10:30 AM Auto-Sync
                today_str = ist_now.strftime("%Y-%m-%d")
                if ist_now.hour == 10 and ist_now.minute >= 30 and last_synced_date != today_str:
                    database.auto_sync_gps_to_manpower(today_str)
                    last_synced_date = today_str
                    print(f"[{ist_now.strftime('%H:%M:%S')}] 10:30 AM GPS Auto-Attendance Sync Completed for {today_str}")
            except Exception as e:
                print(f"Auto-sync worker notice: {e}")

            # Ping every 6 minutes (360s) during daytime (Render idles after 15m; 6m guarantees active state)
            time.sleep(360)

    try:
        import threading
        t = threading.Thread(target=ping_worker, daemon=True)
        t.start()
    except Exception as e:
        print(f"Keep-alive thread notice: {e}")

_start_keep_alive_daemon()


# 0. App Root Landing - Role-Based Smart Router
@app.route("/")
def home_index():
    role = session.get("role")
    if role == "worker":
        return redirect(url_for("my_attendance_portal"))
    elif role == "supervisor":
        sid = session.get("site_id")
        return redirect(url_for("site_stock", site_id=sid) if sid else url_for("site_stock"))
    elif role == "owner" or session.get("is_owner"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login_page"))

# 0.1 Public Showcase Website
@app.route("/website")
def company_website():
    stats = database.get_dashboard_stats()
    sites = database.get_all_sites()
    materials = database.get_all_materials()
    return render_template("website.html", stats=stats, sites=sites, materials=materials)

# 0.2 Universal Login Page
@app.route("/login")
def login_page():
    role = session.get("role")
    is_owner = session.get("is_owner", False)
    if role == "worker":
        return redirect(url_for("my_attendance_portal"))
    elif role == "supervisor":
        return redirect(url_for("site_stock"))
    elif role == "owner" or is_owner:
        return redirect(url_for("dashboard"))
    
    sites = database.get_all_sites()
    resp = make_response(render_template("login.html", sites=sites))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp

# 0.3 Worker Login API
@app.route("/api/auth/worker-login", methods=["POST", "OPTIONS"])
def api_worker_login():
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        site_id = int(data.get("site_id", 0))
        role = data.get("role", "Helper").strip()
        name = data.get("name", "").strip()
        phone = data.get("phone", "").strip()

        norm_phone = re.sub(r"\D", "", str(phone))
        if norm_phone[-10:] == "9835180075":
            session.permanent = True
            session["role"] = "owner"
            session["is_owner"] = True
            session["worker_name"] = "Sandip Kumar"
            session["worker_role"] = "Owner"
            session["worker_phone"] = "9835180075"
            session["site_id"] = None
            session["site_name"] = "All Sites (Master Owner)"
            return jsonify({
                "success": True,
                "is_owner": True,
                "redirect": "/dashboard",
                "message": "Welcome Sandip Kumar! Master Owner Access Granted."
            })

        if not site_id or not name:
            return jsonify({"success": False, "message": "Site and Name are required."}), 400

        worker = database.get_or_create_worker(site_id, name, role, phone)
        session.permanent = True
        session["role"] = "worker"
        session["worker_id"] = worker["id"]
        session["worker_token"] = worker["worker_token"]
        session["worker_name"] = worker["name"]
        session["worker_role"] = worker["role"]
        session["worker_phone"] = worker["phone"]
        session["site_id"] = worker["site_id"]
        session["site_name"] = worker["site_name"]

        return jsonify({"success": True, "worker": worker})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# 0.4 Supervisor Login API (Strict Authorization & Site Isolation)
@app.route("/api/auth/supervisor-login", methods=["POST", "OPTIONS"])
def api_supervisor_login():
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        site_id = int(data.get("site_id", 0))
        role = data.get("role", "Supervisor").strip()
        name = data.get("name", "").strip()
        phone = str(data.get("phone", "")).strip()

        if not site_id:
            return jsonify({"success": False, "message": "Please select a work site."}), 400

        site = database.get_site_by_id(site_id)
        if not site:
            return jsonify({"success": False, "message": "Selected site does not exist."}), 404

        def _clean_ph(p):
            if not p:
                return ""
            d = re.sub(r"\D", "", str(p))
            return d[-10:] if len(d) >= 10 else d

        norm_phone = _clean_ph(phone)

        # Allow Sandip@@12 as phone override if entered
        if phone == "Sandip@@12":
            norm_phone = "9835180075"

        if not norm_phone or len(norm_phone) != 10:
            return jsonify({
                "success": False, 
                "message": "Please enter a valid 10-digit registered mobile number."
            }), 400

        official_name = name
        official_role = role
        is_authorized = False

        # If phone is 9835180075 (Sandip Kumar), grant supervisor access to the SELECTED SITE in Supervisor Mode!
        if norm_phone == "9835180075":
            is_authorized = True
            official_name = f"Sandip Kumar ({site['name']})"
            official_role = "Supervisor"
        else:
            # Match against site's registered supervisor and incharge
            site_sup_phone = _clean_ph(site.get("contact"))
            site_inc_phone = _clean_ph(site.get("incharge_phone"))

            if site_sup_phone and norm_phone == site_sup_phone:
                is_authorized = True
                official_name = site.get("supervisor") or name or "Supervisor"
                official_role = "Supervisor"
            elif site_inc_phone and norm_phone == site_inc_phone:
                is_authorized = True
                official_name = site.get("incharge") or name or "Site Incharge"
                official_role = "Site Incharge"
            else:
                # Check if registered DEO (Data Entry Operator) in site_workers
                workers = database.get_all_workers_for_site(site_id)
                for w in workers:
                    if w.get("role") in ["DEO", "Data Entry"] and _clean_ph(w.get("phone")) == norm_phone and w.get("is_active", 1):
                        is_authorized = True
                        official_name = w.get("name") or name
                        official_role = w.get("role") or role
                        break

        if not is_authorized:
            return jsonify({
                "success": False,
                "message": f"Not an authorized supervisor for {site['name']}"
            }), 403

        # Create or fetch worker record with verified official name and role
        worker = database.get_or_create_worker(site_id, official_name, official_role, norm_phone)
        session.permanent = True
        session["role"] = "supervisor"
        session["is_owner"] = False  # Strictly Supervisor Mode (Single Site View)!
        session["worker_id"] = worker["id"]
        session["worker_token"] = worker["worker_token"]
        session["worker_name"] = official_name
        session["worker_role"] = official_role
        session["worker_phone"] = norm_phone
        session["site_id"] = site["id"]
        session["site_name"] = site["name"]
        session["locked_site_id"] = site["id"]

        # Capture & Process Live GPS Location during Login
        lat = data.get("latitude")
        lng = data.get("longitude")
        location_status = "pending"
        distance_m = None
        is_owner_login = (norm_phone == "9835180075" or official_name == "Sandip Kumar")

        # STRICT PRIVACY: NEVER track GPS or log pings for Master Owner (Sandip Kumar / 9835180075)
        if lat and lng and not is_owner_login:
            try:
                ping_res = database.process_location_ping(
                    worker_id=worker["id"],
                    site_id=worker["site_id"],
                    lat=float(lat),
                    lng=float(lng),
                    site_lat=worker.get("site_lat"),
                    site_lng=worker.get("site_lng"),
                    radius=worker.get("site_radius") or 500
                )
                location_status = "on_site" if ping_res.get("is_on_site") else "off_site"
                distance_m = ping_res.get("distance_m")
            except Exception as pe:
                pass

            try:
                # Silently log supervisor location for Office Work Live Monitor
                database.log_supervisor_silent_ping(
                    site_id=site_id,
                    supervisor_name=official_name,
                    phone=norm_phone,
                    lat=float(lat),
                    lng=float(lng),
                    accuracy=float(data.get("accuracy") or 0),
                    page_source="Supervisor Login"
                )
            except Exception as se:
                pass

        return jsonify({
            "success": True,
            "is_owner": False,
            "redirect": f"/stock?site_id={site_id}",
            "worker": worker,
            "location_status": location_status,
            "distance_m": distance_m
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# 0.5 Worker Dedicated Portal (Only Their Own Attendance & GPS)
@app.route("/my-attendance")
def my_attendance_portal():
    wid = session.get("worker_id")
    if not wid:
        return redirect(url_for("login_page"))
    
    token = session.get("worker_token")
    worker = database.get_worker_by_token(token) if token else None
    if not worker:
        return redirect(url_for("login_page"))

    today_att = database.get_worker_today_status(wid)
    history = database.get_worker_attendance_history(wid, limit=30)

    return render_template(
        "worker_portal.html",
        worker=worker,
        today_att=today_att,
        history=history
    )

def _apply_logout_headers(resp):
    """Expire auth cookies and disable page caching without Clear-Site-Data disk-cache stalls."""
    cookie_name = app.config.get("SESSION_COOKIE_NAME", "session")
    resp.delete_cookie(cookie_name, path="/")
    if cookie_name != "session":
        resp.delete_cookie("session", path="/")
    resp.delete_cookie("remember_token", path="/")
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp

# 0.6 Universal Logout - Instant 1-Click Single-Hop Signout
@app.route("/logout", methods=["GET", "POST"])
def logout_user():
    session.permanent = False
    session.clear()

    if request.method == "POST":
        if request.is_json or "application/json" in request.headers.get("Accept", ""):
            resp = jsonify({"success": True, "redirect": url_for("login_page")})
        else:
            resp = redirect(url_for("login_page"))
    else:
        # Render login page directly on GET /logout so signout completes in 1 network hop instead of 2
        sites = database.get_all_sites()
        resp = make_response(render_template("login.html", sites=sites))

    return _apply_logout_headers(resp)

# 1. Internal Contractor Portal & Tracker Dashboard
@app.route("/dashboard")
@app.route("/portal")
def dashboard():
    user_site_id = session.get("site_id")
    # If in Supervisor Mode (locked to a specific site), never show all-sites owner dashboard
    if user_site_id:
        return redirect(url_for("site_stock", site_id=user_site_id))

    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return redirect(url_for("login_page"))

    stats = database.get_dashboard_stats()
    sites = database.get_all_sites()
    outgoing_letters = database.get_outgoing_letters()
    next_letter_info = database.get_next_letter_ref_no()
    letter_fys = database.get_distinct_letter_fys()
    letters_stats = database.get_outgoing_letters_stats()

    # Get today's manpower summary for the attendance modal
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_ist = (now_utc + datetime.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
    try:
        _, today_att_totals = database.get_daily_manpower(today_ist)
    except Exception:
        today_att_totals = {"total": 0}

    # Get full materials catalog for materials modal
    try:
        all_materials = database.get_all_materials()
    except Exception:
        all_materials = []

    supervisors_tracking = database.get_supervisors_live_tracking_today()

    return render_template(
        "dashboard.html",
        stats=stats,
        sites=sites,
        outgoing_letters=outgoing_letters,
        next_letter_info=next_letter_info,
        letter_fys=letter_fys,
        letters_stats=letters_stats,
        today_att_totals=today_att_totals,
        all_materials=all_materials,
        supervisors_tracking=supervisors_tracking
    )

@app.route("/letters")
def letters_shortcut():
    return redirect("/dashboard#letters")


# 1.05 Outgoing Letters Reference Register APIs & Exporters (Owner Only)
@app.route("/api/letters", methods=["GET", "POST"])
def api_letters():
    if not _is_master_owner():
        return jsonify({"success": False, "message": "Unauthorized! Office Work (Owner) access required."}), 403
    if request.method == "GET":
        fy = request.args.get("fy")
        search = request.args.get("search")
        letters = database.get_outgoing_letters(search=search, fy=fy)
        next_info = database.get_next_letter_ref_no()
        fys = database.get_distinct_letter_fys()
        stats = database.get_outgoing_letters_stats()
        return jsonify({
            "success": True,
            "letters": letters,
            "next_ref_no": next_info["ref_no"],
            "next_seq": next_info["seq_num"],
            "current_fy": next_info["fy"],
            "fys": fys,
            "stats": stats
        })

    # POST: create new letter reference
    try:
        data = request.get_json(silent=True) or request.form
        letter_date = data.get("letter_date") or None
        department = data.get("department") or ""
        place = data.get("place") or ""
        purpose = data.get("purpose") or ""
        remarks = data.get("remarks") or ""
        custom_ref_no = data.get("ref_no") or None

        if not department.strip():
            return jsonify({"success": False, "message": "Department Name is required."}), 400
        if not place.strip():
            return jsonify({"success": False, "message": "Place / Site is required."}), 400
        if not purpose.strip():
            return jsonify({"success": False, "message": "Purpose / Subject is required."}), 400

        res = database.add_outgoing_letter(
            letter_date=letter_date,
            department=department,
            place=place,
            purpose=purpose,
            remarks=remarks,
            custom_ref_no=custom_ref_no
        )
        return jsonify({
            "success": True,
            "message": f"Letter reference no. {res['ref_no']} recorded successfully.",
            "letter": res
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/letters/<int:letter_id>", methods=["GET", "POST", "PUT", "DELETE"])
def api_letter_detail(letter_id):
    if not _is_master_owner():
        return jsonify({"success": False, "message": "Unauthorized! Office Work (Owner) access required."}), 403
    if request.method == "GET":
        letter = database.get_outgoing_letter_by_id(letter_id)
        if not letter:
            return jsonify({"success": False, "message": "Letter record not found."}), 404
        return jsonify({"success": True, "letter": letter})

    if request.method == "DELETE":
        ok = database.delete_outgoing_letter(letter_id)
        if ok:
            return jsonify({"success": True, "message": "Letter record deleted successfully."})
        return jsonify({"success": False, "message": "Failed to delete letter or record does not exist."}), 400

    # POST or PUT: update letter
    try:
        data = request.get_json(silent=True) or request.form
        letter_date = data.get("letter_date")
        department = data.get("department")
        place = data.get("place")
        purpose = data.get("purpose")
        remarks = data.get("remarks", "")
        ref_no = data.get("ref_no")

        if not department or not place or not purpose:
            return jsonify({"success": False, "message": "Department, Place, and Subject are required."}), 400

        ok = database.update_outgoing_letter(
            letter_id=letter_id,
            letter_date=letter_date,
            department=department,
            place=place,
            purpose=purpose,
            remarks=remarks,
            ref_no=ref_no
        )
        if ok:
            return jsonify({"success": True, "message": "Letter record updated successfully."})
        return jsonify({"success": False, "message": "Update failed."}), 400
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/export/letters-excel")
def export_letters_excel():
    if not _is_master_owner():
        return redirect(url_for("dashboard"))
    fy = request.args.get("fy")
    search = request.args.get("search")
    letters = database.get_outgoing_letters(search=search, fy=fy)
    wb_buf = exporter.generate_letters_excel(letters, fy=fy)
    clean_fy = (fy or database.compute_financial_year()).replace("/", "_")
    filename = f"Outgoing_Letters_Register_SK_{clean_fy}.xlsx"
    return send_file(
        wb_buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename
    )


@app.route("/export/letters-pdf")
def export_letters_pdf():
    if not _is_master_owner():
        return redirect(url_for("dashboard"))
    fy = request.args.get("fy")
    search = request.args.get("search")
    letters = database.get_outgoing_letters(search=search, fy=fy)
    pdf_buf = exporter.generate_letters_pdf(letters, fy=fy)
    clean_fy = (fy or database.compute_financial_year()).replace("/", "_")
    filename = f"Outgoing_Letters_Register_SK_{clean_fy}.pdf"
    return send_file(
        pdf_buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename
    )

# 1.1 Download Windows Desktop Launcher BAT
@app.route("/download/desktop-launcher")
def download_desktop_launcher():
    bat_content = f"""@echo off
title M/S SANDIP KUMAR TRACKER
echo Opening M/S Sandip Kumar Tracker...
start {request.host_url}
exit
"""
    return send_file(
        io.BytesIO(bat_content.encode("utf-8")),
        mimetype="application/x-bat",
        as_attachment=True,
        download_name="OPEN_SANDIP_KUMAR_APP.bat"
    )

# 1.2 Download All HTML Templates ZIP Bundle
@app.route("/download/html-templates")
def download_html_templates():
    zip_path = os.path.join(app.root_path, "MS_Sandip_Kumar_HTML_Templates.zip")
    if not os.path.exists(zip_path):
        import zipfile
        templates_dir = os.path.join(app.root_path, "templates")
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for root, dirs, files in os.walk(templates_dir):
                for file in files:
                    if file.endswith('.html'):
                        fp = os.path.join(root, file)
                        arcname = os.path.relpath(fp, app.root_path)
                        zipf.write(fp, arcname)
            extra_html = os.path.join(app.root_path, "growth_green_ui.html")
            if os.path.exists(extra_html):
                zipf.write(extra_html, "growth_green_ui.html")
    return send_file(
        zip_path,
        mimetype="application/zip",
        as_attachment=True,
        download_name="MS_Sandip_Kumar_HTML_Templates.zip"
    )

# 2. Daily Material Usage Entry
@app.route("/entry")
@app.route("/daily-entry")
def daily_entry():
    is_owner = session.get("is_owner", False) or session.get("role") == "owner"
    user_site_id = session.get("site_id")
    sites = database.get_all_sites()
    locked_site = None
    if not is_owner and user_site_id:
        user_site_id = int(user_site_id)
        locked_site = database.get_site_by_id(user_site_id)
        sites = [s for s in sites if s["id"] == user_site_id]
        site_sent = database.get_materials_sent_to_site(user_site_id)
        if site_sent and len(site_sent) > 0:
            materials = site_sent
        else:
            materials = database.get_all_materials()
    else:
        materials = database.get_all_materials()

    if not is_owner:
        # Strict Price Shield: Zero out rates so they never leak to supervisors/DEO via JSON or DOM
        sanitized_materials = []
        for m in materials:
            mc = dict(m)
            mc["rate"] = 0
            sanitized_materials.append(mc)
        materials = sanitized_materials

    today_str = datetime.date.today().strftime("%Y-%m-%d")
    return render_template(
        "daily_entry.html", 
        sites=sites, 
        materials=materials, 
        today=today_str,
        locked_site_id=user_site_id if not is_owner else None,
        locked_site=locked_site,
        is_owner=is_owner
    )

@app.route("/api/entries", methods=["POST"])
def save_entries():
    try:
        data = request.get_json() or {}
        site_id = _safe_int(data.get("site_id"), 0)
        usage_date = data.get("usage_date") or datetime.date.today().strftime("%Y-%m-%d")
        purpose = data.get("purpose", "")
        entered_by = data.get("entered_by", "")
        items = data.get("items", [])

        if not site_id or not items:
            return jsonify({"success": False, "message": "Site aur materials select karna anivarya hai."}), 400

        # Security check: If not owner, prevent posting to other sites
        is_owner = session.get("is_owner", False) or session.get("role") == "owner"
        user_site_id = session.get("site_id")
        if not is_owner and user_site_id:
            if site_id != int(user_site_id):
                return jsonify({"success": False, "message": "❌ Security Restriction: You can only record usage for your authorized site."}), 403

        added_count = 0
        for item in items:
            mat_id = _safe_int(item.get("material_id"), 0)
            qty = _safe_float(item.get("quantity"), 0.0)
            rate = _safe_float(item.get("rate"), 0.0)
            item_remarks = item.get("remarks", "")
            if not mat_id:
                continue

            # Auto-fill standard rate from DB for supervisors / non-owners to maintain accurate financial ledgers
            if not is_owner or rate <= 0:
                mat_info = database.get_material_by_id(mat_id)
                if mat_info and mat_info.get("rate"):
                    rate = float(mat_info["rate"])

            if qty > 0:
                database.add_consumption_entry(
                    site_id=site_id,
                    material_id=mat_id,
                    usage_date=usage_date,
                    quantity=qty,
                    rate=rate,
                    purpose=purpose,
                    entered_by=entered_by,
                    remarks=item_remarks
                )
                added_count += 1

        # Optional: Save DPR (Daily Progress Report) if provided in the voucher
        dpr_data = data.get("dpr")
        if dpr_data and isinstance(dpr_data, dict):
            pipe_len = float(dpr_data.get("pipe_laying_meters", 0) or 0)
            fhtc_cnt = int(dpr_data.get("fhtc_connections", 0) or 0)
            boring_d = float(dpr_data.get("boring_depth_feet", 0) or 0)
            road_res = float(dpr_data.get("road_restoration_meters", 0) or 0)
            ward_n = str(dpr_data.get("ward_no", "")).strip()
            desc = str(dpr_data.get("work_description", "")).strip() or purpose
            if pipe_len > 0 or fhtc_cnt > 0 or boring_d > 0 or road_res > 0 or ward_n or desc:
                database.save_dpr(
                    site_id=site_id,
                    report_date=usage_date,
                    ward_no=ward_n,
                    pipe_laying_meters=pipe_len,
                    fhtc_connections=fhtc_cnt,
                    boring_depth_feet=boring_d,
                    road_restoration_meters=road_res,
                    civil_stage=str(dpr_data.get("civil_stage", "")).strip(),
                    work_description=desc,
                    supervisor_name=entered_by,
                    supervisor_phone=session.get("worker_phone", "")
                )

        return jsonify({"success": True, "message": f"{added_count} material entries safalta-purvak save ho gayi hain!", "count": added_count})
    except Exception as e:
        return jsonify({"success": False, "message": f"Error saving entries: {str(e)}"}), 500

@app.route("/api/entries/<int:entry_id>", methods=["DELETE", "OPTIONS"])
@app.route("/api/entries/<int:entry_id>/delete", methods=["POST", "DELETE", "OPTIONS"])
def delete_entry(entry_id):
    if request.method == "OPTIONS":
        return "", 200
    try:
        # Security: Require Owner PIN (Default: 1234) to delete financial logs
        data = request.get_json(silent=True) or {}
        pin = request.args.get("pin") or data.get("pin") or request.headers.get("X-Admin-PIN")
        is_owner_auth = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075" or (pin and str(pin).strip() in ["Sandip@@12"]))
        if not is_owner_auth:
            return jsonify({"success": False, "message": "❌ Incorrect Password! Only authorized owner can delete entries."}), 403

        database.delete_consumption_entry(entry_id)
        return jsonify({"success": True, "message": "Entry delete ho gayi."})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/entries/<int:entry_id>", methods=["PUT", "POST", "OPTIONS"])
def update_entry(entry_id):
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or request.form
        success = database.update_consumption_entry(
            entry_id=entry_id,
            site_id=data.get("site_id"),
            material_id=data.get("material_id"),
            usage_date=data.get("usage_date"),
            quantity=data.get("quantity"),
            rate=data.get("rate"),
            purpose=data.get("purpose"),
            entered_by=data.get("entered_by"),
            remarks=data.get("remarks")
        )
        if success:
            return jsonify({"success": True, "message": "Entry safalta-purvak update ho gayi!"})
        else:
            return jsonify({"success": False, "message": "Entry nahi mili."}), 404
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# Full Database Backup Export API (JSON)
@app.route("/api/backup", methods=["GET"])
def export_database_backup():
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "❌ Security Restriction: Only authorized owner can download backup."}), 403
    try:
        conn = database.get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM sites ORDER BY id ASC")
        sites = [dict(r) for r in cursor.fetchall()]
        cursor.execute("SELECT * FROM materials ORDER BY id ASC")
        materials = [dict(r) for r in cursor.fetchall()]
        cursor.execute("SELECT * FROM daily_consumption ORDER BY id ASC")
        entries = [dict(r) for r in cursor.fetchall()]
        cursor.execute("SELECT * FROM daily_manpower ORDER BY id ASC")
        manpower = [dict(r) for r in cursor.fetchall()]
        cursor.execute("SELECT * FROM material_inward ORDER BY id ASC")
        inward = [dict(r) for r in cursor.fetchall()]
        conn.close()

        backup_data = {
            "version": "2.0",
            "app": "M/S SANDIP KUMAR MATERIAL TRACKER",
            "exported_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_sites": len(sites),
            "total_materials": len(materials),
            "total_entries": len(entries),
            "total_manpower": len(manpower),
            "total_inward": len(inward),
            "sites": sites,
            "materials": materials,
            "entries": entries,
            "daily_manpower": manpower,
            "material_inward": inward
        }
        resp = jsonify(backup_data)
        resp.headers["Content-Disposition"] = f"attachment; filename=SANDIP_KUMAR_BACKUP_{datetime.date.today().strftime('%Y%m%d')}.json"
        return resp
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# Full Database Restore API
@app.route("/api/restore", methods=["POST", "OPTIONS"])
def restore_database_backup():
    if request.method == "OPTIONS":
        return "", 200
    try:
        backup_file = request.files.get("backup_file")
        if backup_file:
            data = json.load(backup_file)
        else:
            data = request.get_json(silent=True) or {}
        
        entries = data.get("entries", [])
        if not entries:
            return jsonify({"success": False, "message": "Backup file me koi entries nahi mili."}), 400

        conn = database.get_db()
        cursor = conn.cursor()
        for e in entries:
            cursor.execute("SELECT id FROM daily_consumption WHERE id = ?", (e.get("id"),))
            if cursor.fetchone():
                cursor.execute("""
                    UPDATE daily_consumption
                    SET site_id = ?, material_id = ?, usage_date = ?, quantity = ?, rate = ?, total_amount = ?, purpose = ?, entered_by = ?, remarks = ?
                    WHERE id = ?
                """, (e.get("site_id"), e.get("material_id"), e.get("usage_date"), e.get("quantity"), e.get("rate"), e.get("total_amount"), e.get("purpose"), e.get("entered_by"), e.get("remarks"), e.get("id")))
            else:
                cursor.execute("""
                    INSERT INTO daily_consumption (id, site_id, material_id, usage_date, quantity, rate, total_amount, purpose, entered_by, remarks)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (e.get("id"), e.get("site_id"), e.get("material_id"), e.get("usage_date"), e.get("quantity"), e.get("rate"), e.get("total_amount"), e.get("purpose"), e.get("entered_by"), e.get("remarks")))
        conn.commit()
        conn.close()

        return jsonify({"success": True, "message": f"{len(entries)} entries safalta se restore ho gayi!"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# 2.1 AI Photo / Parchi Slip Scanner Endpoint
@app.route("/api/scan-slip", methods=["POST"])
def scan_slip():
    try:
        if "photo" not in request.files:
            return jsonify({"success": False, "message": "Koi photo upload nahi ki gayi."}), 400
        
        file = request.files["photo"]
        if file.filename == "":
            return jsonify({"success": False, "message": "File ka naam khali hai."}), 400

        # Save image file safely
        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in [".jpg", ".jpeg", ".png", ".bmp", ".webp"]:
            ext = ".png"
        
        filename = f"slip_{uuid.uuid4().hex[:10]}{ext}"
        filepath = os.path.join(UPLOAD_FOLDER, filename)
        file.save(filepath)

        # Run native Windows OCR
        lines = ocr_extractor.run_native_ocr(filepath)
        if not lines:
            return jsonify({"success": False, "message": "Photo se text read nahi ho paya. Kripya saaf photo upload karein."})

        # Match with master materials
        detected_items = ocr_extractor.extract_quantities_and_materials(lines)

        return jsonify({
            "success": True,
            "message": f"{len(detected_items)} materials pehchaan liye gaye!",
            "raw_lines": lines,
            "detected_items": detected_items
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Scan error: {str(e)}"}), 500

# 2.2 Quick Text / WhatsApp Message Parser Endpoint
@app.route("/api/parse-text", methods=["POST"])
def parse_text():
    try:
        data = request.get_json() or {}
        raw_text = data.get("text", "")
        if not raw_text.strip():
            return jsonify({"success": False, "message": "Text khali hai."}), 400

        lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
        detected_items = ocr_extractor.extract_quantities_and_materials(lines)

        return jsonify({
            "success": True,
            "message": f"{len(detected_items)} items detect huye!",
            "detected_items": detected_items
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# 2.3 Material Store & Requisition
@app.route("/store")
def material_store():
    is_owner = session.get("is_owner", False) or session.get("role") == "owner"
    user_site_id = session.get("site_id")

    # If owner passed a site_id query param to preview a site's store
    site_filter_id = request.args.get("site_id")

    sites = database.get_all_sites()
    locked_site = None

    if not is_owner:
        # Supervisors ONLY see materials dispatched to their assigned site by the Owner
        if user_site_id:
            user_site_id = int(user_site_id)
            locked_site = database.get_site_by_id(user_site_id)
            sites = [s for s in sites if s["id"] == user_site_id]
            materials = database.get_materials_sent_to_site(user_site_id)
        else:
            sites = []
            materials = []

        # Strict Price Shield: Zero out rates so they never leak to supervisors
        sanitized_materials = []
        for m in materials:
            mc = dict(m)
            mc["rate"] = 0
            sanitized_materials.append(mc)
        materials = sanitized_materials
    elif is_owner and site_filter_id:
        # Owner can filter by a specific site to see what was dispatched to that site
        try:
            site_filter_id = int(site_filter_id)
            locked_site = database.get_site_by_id(site_filter_id)
            materials = database.get_materials_sent_to_site(site_filter_id)
        except Exception:
            materials = database.get_all_materials()
    else:
        # Owner full view: 270+ catalog items
        materials = database.get_all_materials()

    today_str = datetime.date.today().strftime("%Y-%m-%d")
    categories = sorted(list(set(m["category"] for m in materials if m.get("category"))))
    return render_template(
        "store.html", 
        sites=sites, 
        materials=materials, 
        categories=categories, 
        today=today_str,
        locked_site_id=user_site_id if not is_owner else (site_filter_id if site_filter_id else None),
        locked_site=locked_site,
        is_owner=is_owner,
        site_filter_id=site_filter_id
    )

def process_and_save_photo(url_or_path, material_id):
    """
    1. If it's a Google Image search URL (google.com/imgres?...imgurl=...), extract the real image link.
    2. If it's a webpage HTML URL, extract og:image / twitter:image product image.
    3. Download, validate via PIL, and save locally in uploads/materials/ for offline and standalone support.
    """
    if not url_or_path:
        return url_or_path
    
    clean_url = url_or_path.strip()

    # 1. Extract from Google Image search or Ad redirect URL
    if "google." in clean_url or "googleadservices." in clean_url:
        try:
            parsed = urllib.parse.urlparse(clean_url)
            qs = urllib.parse.parse_qs(parsed.query)
            if "imgurl" in qs and qs["imgurl"]:
                clean_url = qs["imgurl"][0]
            elif "adurl" in qs and qs["adurl"]:
                clean_url = qs["adurl"][0]
            elif "url" in qs and qs["url"]:
                clean_url = qs["url"][0]
            elif "q" in qs and qs["q"] and qs["q"][0].startswith("http"):
                clean_url = qs["q"][0]
        except Exception:
            pass

    # 2. If already a local path, keep as is
    if clean_url.startswith("/uploads/"):
        return clean_url

    # 3. If Base64 data URI, decode and save to local JPEG file
    if clean_url.startswith("data:image/"):
        try:
            header, encoded = clean_url.split(",", 1)
            raw_bytes = base64.b64decode(encoded)
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(raw_bytes))
            im = im.convert("RGB")
            fname = f"mat_{material_id}_{uuid.uuid4().hex[:6]}.jpg"
            target_dir = os.path.join(UPLOAD_FOLDER, "materials")
            os.makedirs(target_dir, exist_ok=True)
            fpath = os.path.join(target_dir, fname)
            im.save(fpath, format="JPEG", quality=85, optimize=True)
            return f"/uploads/materials/{fname}"
        except Exception as e:
            print(f"Warning: could not process data:image URI: {e}")
            return clean_url

    # 4. If remote HTTP/HTTPS, download and save locally
    if clean_url.startswith("http://") or clean_url.startswith("https://"):
        try:
            req = urllib.request.Request(
                clean_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"
                }
            )
            resp = urllib.request.urlopen(req, timeout=10)
            data = resp.read()

            # Check if response is an HTML page (user pasted product page link instead of direct image)
            text_preview = data[:500].decode("utf-8", errors="ignore").lower()
            if "<!doctype html" in text_preview or "<html" in text_preview:
                full_html = data.decode("utf-8", errors="ignore")
                found_img = None
                # Check og:image or twitter:image or itemprop="image" or main image tag
                candidates = (
                    re.findall(r'og:image.*?content=[\"\']([^\"\']+)[\"\']', full_html, re.I) +
                    re.findall(r'content=[\"\']([^\"\']+)[\"\'].*?og:image', full_html, re.I) +
                    re.findall(r'itemprop=[\"\']image[\"\'].*?content=[\"\']([^\"\']+)[\"\']', full_html, re.I) +
                    re.findall(r'content=[\"\']([^\"\']+)[\"\'].*?itemprop=[\"\']image[\"\']', full_html, re.I) +
                    re.findall(r'twitter:image.*?content=[\"\']([^\"\']+)[\"\']', full_html, re.I) +
                    re.findall(r'content=[\"\']([^\"\']+)[\"\'].*?twitter:image', full_html, re.I) +
                    re.findall(r'<img[^>]+id=[\"\'](?:main-image|product-image|landingImage)[\"\'][^>]+src=[\"\']([^\"\']+)[\"\']', full_html, re.I) +
                    re.findall(r'<img[^>]+src=[\"\']([^\"\']+(?:product|catalog|large|detail)[^\"\']+\.(?:jpg|jpeg|png|webp))[\"\']', full_html, re.I)
                )
                if candidates:
                    found_img = candidates[0]

                if found_img:
                    # Recursively fetch the actual image URL
                    return process_and_save_photo(urllib.parse.urljoin(clean_url, found_img), material_id)

            # Compress uploaded/fetched material photo into compact Base64 data URI so it persists in DB across Render restarts
            return _image_stream_to_data_uri(io.BytesIO(data))
        except Exception as e:
            print(f"Warning: could not process remote image {clean_url}: {e}")
            return clean_url

    return clean_url

def _image_stream_to_data_uri(stream):
    """Resize and encode an image stream to a compact JPEG data URI for persistent SQLite storage."""
    from PIL import Image
    im = Image.open(stream)
    im = im.convert("RGB")
    im.thumbnail((360, 360), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=75, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

# CORS and Options handler + No-Cache for HTML
@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS, PUT, DELETE"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Admin-PIN"
    if "text/html" in response.headers.get("Content-Type", ""):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# Fast Photo URL Resolver API for Google Ad & Web Links
@app.route("/api/resolve_photo_url", methods=["POST", "OPTIONS"])
def resolve_photo_url():
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        raw_url = data.get("url", "").strip()
        mat_id = data.get("material_id", 0)
        if not raw_url:
            return jsonify({"success": False, "message": "Koi URL nahi mila"}), 400
        
        saved_path = process_and_save_photo(raw_url, mat_id)
        if saved_path and saved_path.startswith("data:image/"):
            return jsonify({"success": True, "image_url": saved_path, "b64": saved_path})
        if saved_path and saved_path.startswith("/uploads/"):
            full_path = os.path.join(app.root_path, saved_path.lstrip("/"))
            if os.path.exists(full_path):
                with open(full_path, "rb") as f:
                    b64 = _image_stream_to_data_uri(f)
                return jsonify({"success": True, "image_url": saved_path, "b64": b64})
        return jsonify({"success": False, "message": "Image extract nahi ho payi"}), 400
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# 2.4 Update Material Photo (Online URL or File Upload)
@app.route("/api/materials/<int:material_id>/photo", methods=["POST", "OPTIONS"])
def update_material_photo(material_id):
    if request.method == "OPTIONS":
        return "", 200
    try:
        # Check if file was uploaded
        if "photo" in request.files and request.files["photo"].filename != "":
            file = request.files["photo"]
            final_image_url = _image_stream_to_data_uri(file.stream)
        else:
            image_url = request.form.get("image_url", "").strip()
            if not image_url and request.is_json:
                image_url = (request.get_json() or {}).get("image_url", "").strip()
            if not image_url:
                return jsonify({"success": False, "message": "Photo URL ya file upload karna anivarya hai."}), 400
            final_image_url = process_and_save_photo(image_url, material_id)

        database.update_material_photo(material_id, final_image_url)

        return jsonify({"success": True, "message": "Material photo safalta se update ho gayi!", "image_url": final_image_url})
    except Exception as e:
        return jsonify({"success": False, "message": f"Error updating photo: {str(e)}"}), 500

# 3. Unified Reports Hub (All-in-One: Daily, Monthly, Site, Material, Matrix)
@app.route("/reports")
def reports_hub():
    is_owner = _is_master_owner()
    user_site_id = session.get("site_id")

    tab = request.args.get("tab", "daily")
    # Supervisors cannot view cross-site material distribution or 21-site matrix
    if not is_owner and user_site_id and tab in ("material", "matrix"):
        tab = "site"

    sites = database.get_all_sites()
    if not is_owner and user_site_id:
        sites = [s for s in sites if s["id"] == int(user_site_id)]

    materials = database.get_all_materials()

    report_date = request.args.get("date", datetime.date.today().strftime("%Y-%m-%d"))
    month_arg = request.args.get("month", datetime.date.today().strftime("%Y-%m"))

    # Daily Data
    daily_entries, site_summaries = [], []
    total_day_cost = 0.0
    if tab == "daily":
        daily_entries, site_summaries = database.get_daily_report(report_date)
        if not is_owner and user_site_id:
            uid = int(user_site_id)
            daily_entries = [e for e in daily_entries if e.get("site_id") == uid]
            site_summaries = [s for s in site_summaries if s.get("id") == uid or s.get("site_id") == uid]
        total_day_cost = sum(s["site_total_cost"] or 0 for s in site_summaries)

    # Monthly Data
    monthly_data = {
        "entries": [], "site_summaries": [], "top_materials": [],
        "daily_trend": [], "total_month_cost": 0.0,
        "total_items_count": 0, "active_sites_count": 0, "available_months": []
    }
    if tab == "monthly":
        monthly_data = database.get_monthly_report(month_arg)
        if not is_owner and user_site_id:
            uid = int(user_site_id)
            monthly_data["entries"] = [e for e in monthly_data["entries"] if e.get("site_id") == uid]
            monthly_data["site_summaries"] = [s for s in monthly_data["site_summaries"] if s.get("site_id") == uid or s.get("id") == uid]
            monthly_data["total_month_cost"] = sum(s.get("site_total_cost") or 0 for s in monthly_data["site_summaries"])
            monthly_data["total_items_count"] = sum(s.get("items_count") or 0 for s in monthly_data["site_summaries"])
            monthly_data["active_sites_count"] = 1 if monthly_data["entries"] else 0

    # Site Wise Data
    site_id_arg = request.args.get("site_id", type=int)
    if not is_owner and user_site_id:
        site_id_arg = int(user_site_id)
    from_date = request.args.get("from_date", "")
    to_date = request.args.get("to_date", "")
    selected_site_id = site_id_arg if site_id_arg else (sites[0]["id"] if sites else None)
    site_entries, site_material_summary = [], []
    selected_site = None
    grand_total = 0.0
    if tab == "site" and selected_site_id:
        selected_site = database.get_site_by_id(selected_site_id)
        site_entries, site_material_summary = database.get_site_report(
            site_id=selected_site_id,
            from_date=from_date if from_date else None,
            to_date=to_date if to_date else None
        )
        grand_total = sum(item["total_amount"] or 0 for item in site_material_summary)

    # Material Wise Data
    mat_id_arg = request.args.get("material_id", type=int)
    selected_mat_id = mat_id_arg if mat_id_arg else (materials[0]["id"] if materials else None)
    selected_material = None
    sites_usage, mat_logs = [], []
    total_qty_all_sites = 0
    total_cost_all_sites = 0
    if tab == "material" and selected_mat_id:
        selected_material = database.get_material_by_id(selected_mat_id)
        sites_usage, mat_logs = database.get_material_distribution(selected_mat_id)
        total_qty_all_sites = sum(u["total_quantity"] or 0 for u in sites_usage)
        total_cost_all_sites = sum(u["total_cost"] or 0 for u in sites_usage)

    # Matrix Data
    matrix_sites, top_mats, matrix = [], [], {}
    if tab == "matrix":
        matrix_sites, top_mats, matrix = database.get_matrix_data()

    return render_template(
        "reports.html",
        active_tab=tab,
        sites=sites,
        materials=materials,
        # Daily
        report_date=report_date,
        entries=daily_entries if tab == "daily" else site_entries,
        site_summaries=site_summaries if tab == "daily" else monthly_data["site_summaries"],
        total_day_cost=total_day_cost,
        # Monthly
        month=month_arg,
        total_month_cost=monthly_data["total_month_cost"],
        active_sites_count=monthly_data["active_sites_count"],
        total_items_count=monthly_data["total_items_count"],
        top_materials=monthly_data["top_materials"],
        daily_trend=monthly_data["daily_trend"],
        available_months=monthly_data["available_months"],
        # Site Wise
        selected_site_id=selected_site_id,
        selected_site=selected_site,
        from_date=from_date,
        to_date=to_date,
        material_summary=site_material_summary,
        grand_total=grand_total,
        # Material Wise
        selected_mat_id=selected_mat_id,
        selected_material=selected_material,
        sites_usage=sites_usage,
        total_qty=total_qty_all_sites,
        total_cost=total_cost_all_sites,
        # Matrix
        matrix_sites=matrix_sites,
        top_mats=top_mats,
        matrix=matrix
    )

# Backwards-compatible report endpoints redirecting to unified reports_hub
@app.route("/reports/sites")
def site_report():
    return redirect(url_for("reports_hub", tab="site", **request.args))

@app.route("/reports/daily")
def daily_report():
    return redirect(url_for("reports_hub", tab="daily", **request.args))

@app.route("/reports/monthly")
def monthly_report():
    return redirect(url_for("reports_hub", tab="monthly", **request.args))

@app.route("/reports/materials")
def material_report():
    return redirect(url_for("reports_hub", tab="material", **request.args))

@app.route("/reports/matrix")
def matrix_report():
    return redirect(url_for("reports_hub", tab="matrix", **request.args))

# 5.1 Dedicated Item Date Timeline (Kab Kab Use Hua)
@app.route("/item-history")
def item_history():
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")

    materials = database.get_all_materials()
    sites = database.get_all_sites()
    mat_id_arg = request.args.get("material_id", type=int)
    site_id_arg = request.args.get("site_id", type=int)

    # Security Lock: If not owner, lock to user's assigned site
    if not is_owner and user_site_id:
        site_id_arg = int(user_site_id)
        sites = [s for s in sites if s["id"] == int(user_site_id)]

    selected_mat_id = mat_id_arg if mat_id_arg else (materials[0]["id"] if materials else None)
    selected_material = database.get_material_by_id(selected_mat_id) if selected_mat_id else None
    selected_site = database.get_site_by_id(site_id_arg) if site_id_arg else None

    history_data = database.get_item_date_timeline(selected_mat_id, site_id=site_id_arg) if selected_mat_id else None

    return render_template(
        "item_history.html",
        materials=materials,
        sites=sites,
        selected_mat_id=selected_mat_id,
        selected_material=selected_material,
        selected_site_id=site_id_arg,
        selected_site=selected_site,
        history=history_data
    )

# 7. Excel Exports
@app.route("/export/site-excel")
def export_site_excel():
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")

    site_id = request.args.get("site_id", type=int)
    if not is_owner and user_site_id:
        site_id = int(user_site_id)
    from_date = request.args.get("from_date", "")
    to_date = request.args.get("to_date", "")
    
    if not site_id:
        return "Site ID is required", 400

    site = database.get_site_by_id(site_id)
    entries, material_summary = database.get_site_report(site_id=site_id, from_date=from_date or None, to_date=to_date or None)
    
    excel_stream = exporter.generate_site_report_excel(
        site_name=site["name"] if site else f"Site_{site_id}",
        entries=entries,
        material_summary=material_summary,
        from_date=from_date,
        to_date=to_date
    )

    filename = f"Material_Report_{site['code'] if site else 'Site'}_{datetime.date.today().strftime('%Y%m%d')}.xlsx"
    return send_file(
        excel_stream,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename
    )

@app.route("/export/daily-excel")
def export_daily_excel():
    report_date = request.args.get("date", datetime.date.today().strftime("%Y-%m-%d"))
    entries, site_summaries = database.get_daily_report(report_date)
    user_site_id = session.get("site_id")
    if not _is_master_owner() and user_site_id:
        uid = int(user_site_id)
        entries = [e for e in entries if e.get("site_id") == uid]
        site_summaries = [s for s in site_summaries if s.get("id") == uid or s.get("site_id") == uid]

    excel_stream = exporter.generate_daily_report_excel(report_date, entries, site_summaries)
    filename = f"Daily_Material_Report_{report_date}.xlsx"
    return send_file(
        excel_stream,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename
    )

@app.route("/export/monthly-excel")
def export_monthly_excel():
    month_arg = request.args.get("month", datetime.date.today().strftime("%Y-%m"))
    report_data = database.get_monthly_report(month_arg)
    entries = report_data["entries"]
    site_summaries = report_data["site_summaries"]
    top_materials = report_data["top_materials"]
    user_site_id = session.get("site_id")
    if not _is_master_owner() and user_site_id:
        uid = int(user_site_id)
        entries = [e for e in entries if e.get("site_id") == uid]
        site_summaries = [s for s in site_summaries if s.get("site_id") == uid or s.get("id") == uid]

    excel_stream = exporter.generate_monthly_report_excel(
        month_str=month_arg,
        entries=entries,
        site_summaries=site_summaries,
        top_materials=top_materials
    )
    filename = f"Monthly_Material_Report_{month_arg}.xlsx"
    return send_file(
        excel_stream,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename
    )

# 8. Sites Master Management
@app.route("/sites")
def sites_list():
    is_owner = session.get("is_owner", False) or session.get("role") == "owner"
    user_site_id = session.get("site_id")

    all_sites = database.get_all_sites()
    if not is_owner and user_site_id:
        sites = [s for s in all_sites if s["id"] == int(user_site_id)]
    else:
        sites = all_sites

    points_counts = database.get_geo_points_counts_by_site()
    return render_template("sites.html", sites=sites, points_counts=points_counts, is_supervisor_view=(not is_owner))

@app.route("/api/sites/<int:site_id>/edit", methods=["POST"])
def edit_site(site_id):
    if not _is_master_owner():
        return jsonify({"success": False, "message": "❌ Security Restriction: Only authorized owner can modify site details."}), 403
    try:
        data = request.form
        name = data.get("name", "").strip()
        location = data.get("location", "").strip()
        supervisor = data.get("supervisor", "").strip()
        contact = data.get("contact", "").strip()
        incharge = data.get("incharge", "").strip()
        incharge_phone = data.get("incharge_phone", "").strip()

        if not name:
            flash("Site name cannot be empty", "error")
            return redirect(url_for("sites_list"))

        conn = database.get_db()
        cursor = conn.cursor()
        pin = data.get("pin", "").strip()
        cursor.execute("""
            UPDATE sites 
            SET name = ?, location = ?, supervisor = ?, contact = ?, incharge = ?, incharge_phone = ?
            WHERE id = ?
        """, (name, location, supervisor, contact, incharge, incharge_phone, site_id))
        conn.commit()
        conn.close()
        flash("Site details safalta se update ho gayi!", "success")
        return redirect(url_for("sites_list"))
    except Exception as e:
        flash(f"Error: {str(e)}", "error")
        return redirect(url_for("sites_list"))

@app.route("/api/sites", methods=["POST"])
def add_site():
    try:
        data = request.form
        name = data.get("name", "").strip()
        code = data.get("code", "").strip()
        location = data.get("location", "").strip()
        supervisor = data.get("supervisor", "").strip()
        contact = data.get("contact", "").strip()
        incharge = data.get("incharge", "").strip()
        incharge_phone = data.get("incharge_phone", "").strip()

        if not _is_master_owner():
            flash("❌ Only authorized owner can add new sites.", "error")
            return redirect(url_for("site_stock"))

        if not name:
            flash("Site name bharna anivarya hai!", "error")
            return redirect(url_for("sites_list"))

        conn = database.get_db()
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
        conn.close()
        flash(f"Nayi Site '{name}' ({code}) safalta se list me jud gayi!", "success")
        return redirect(url_for("sites_list"))
    except Exception as e:
        flash(f"Error adding site: {str(e)}", "error")
        return redirect(url_for("sites_list"))

@app.route("/api/sites/<int:site_id>/delete", methods=["POST"])
def delete_site(site_id):
    if not _is_master_owner():
        flash("❌ Only authorized owner can delete sites.", "error")
        return redirect(url_for("site_stock"))
    try:
        conn = database.get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM daily_consumption WHERE site_id = ?", (site_id,))
        count = cursor.fetchone()[0]
        if count > 0:
            flash(f"Is site par {count} material entries darj hain, isliye ise direct delete nahi kiya ja sakta.", "error")
            conn.close()
            return redirect(url_for("sites_list"))
        
        cursor.execute("DELETE FROM sites WHERE id = ?", (site_id,))
        conn.commit()
        conn.close()
        flash("Site safalta se delete kar di gayi!", "success")
        return redirect(url_for("sites_list"))
    except Exception as e:
        flash(f"Error deleting site: {str(e)}", "error")
        return redirect(url_for("sites_list"))


# 9. Materials Master Management
@app.route("/materials")
def materials_list():
    if not _is_master_owner():
        flash("❌ Rate Master is authorized for Owner only.", "error")
        return redirect(url_for("site_stock"))

    materials = database.get_all_materials()
    return render_template("materials.html", materials=materials)

@app.route("/api/materials", methods=["POST"])
def add_material():
    import sqlite3
    if not _is_master_owner():
        flash("❌ Only authorized owner can add materials.", "error")
        return redirect(url_for("site_stock"))
    try:
        data = request.form
        name = data.get("name", "").strip()
        unit = data.get("unit", "NOS").strip() or "NOS"
        rate = _safe_float(str(data.get("rate", "")).strip(), 0.0)
        category = data.get("category", "General").strip() or "General"

        if not name:
            flash("❌ Material name is required", "error")
            return redirect(url_for("materials_list"))

        conn = database.get_db()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                INSERT INTO materials (name, unit, rate, category, image_url)
                VALUES (?, ?, ?, ?, ?)
            """, (name, unit, rate, category, "/uploads/materials/fittings.jpg"))
            conn.commit()
        except sqlite3.IntegrityError:
            conn.close()
            flash(f"⚠️ Yeh material '{name}' pehle se list me maujood hai!", "error")
            return redirect(url_for("materials_list"))
        conn.close()

        try:
            database._notify_cloud_backup()
        except Exception:
            pass

        flash("✅ Naya material list me safalta se jud gaya!", "success")
        return redirect(url_for("materials_list"))
    except Exception as e:
        flash(f"Error: {str(e)}", "error")
        return redirect(url_for("materials_list"))

@app.route("/api/materials/<int:mat_id>/edit", methods=["POST"])
def edit_material(mat_id):
    if not _is_master_owner():
        flash("❌ Only authorized owner can edit materials.", "error")
        return redirect(url_for("site_stock"))
    try:
        data = request.form
        name = data.get("name", "").strip()
        unit = data.get("unit", "NOS").strip() or "NOS"
        rate = _safe_float(str(data.get("rate", "")).strip(), 0.0)
        category = data.get("category", "General").strip() or "General"

        conn = database.get_db()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE materials SET name = ?, unit = ?, rate = ?, category = ?
            WHERE id = ?
        """, (name, unit, rate, category, mat_id))
        conn.commit()
        conn.close()

        try:
            database._notify_cloud_backup()
        except Exception:
            pass

        flash("✅ Material safalta se update ho gaya!", "success")
        return redirect(url_for("materials_list"))
    except Exception as e:
        flash(f"Error: {str(e)}", "error")
        return redirect(url_for("materials_list"))


# ==========================================
# PWA & OFFLINE CLOUD SYNC ROUTES
# ==========================================
@app.route("/manifest.json")
def pwa_manifest():
    return send_from_directory("static", "manifest.json", mimetype="application/manifest+json")

@app.route("/sw.js")
def pwa_sw():
    response = send_from_directory("static", "sw.js", mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response

@app.route("/download-apk")
def download_apk():
    """Redirects to the latest released Android APK built by GitHub Actions."""
    return redirect("https://github.com/subashrajsp143-beep/sandipkumar-tracker/releases/download/v1.0-apk/SandipKumarTracker.apk")


@app.route("/api/app-version")
def app_version():
    """Returns the latest available Android APK version and release metadata."""
    meta = database.get_latest_app_version()
    apk_url = meta.get("apk_url", "/download-apk")
    if apk_url.startswith("/"):
        apk_url = request.host_url.rstrip("/") + apk_url
    resp = jsonify({
        "status": "ok",
        "version_code": meta.get("version_code", 8),
        "version_name": meta.get("version_name", "2.1.0"),
        "apk_url": apk_url,
        "changelog": meta.get("changelog", "Executive HRMS Theme, Fast Store Dispatch, Enhanced GPS Attendance"),
        "release_date": meta.get("release_date", "2026-10-29"),
        "force_update": meta.get("force_update", False),
        "broadcast_active": meta.get("broadcast_active", False)
    })
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@app.route("/api/app-version/publish", methods=["POST"])
def publish_app_version():
    """Owner-only endpoint to bump the app version and publish release notes to all devices."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    data = request.get_json(silent=True) or {}
    pin = data.get("pin") or request.args.get("pin")
    if not is_owner and str(pin).strip() != "Sandip@@12":
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403

    v_code = data.get("version_code")
    v_name = data.get("version_name")
    changelog = data.get("changelog", "")
    apk_url = data.get("apk_url", "/download-apk")
    force_update = data.get("force_update", False)
    broadcast_active = data.get("broadcast_active", True)

    if not v_code or not v_name:
        return jsonify({"success": False, "message": "Version Code aur Version Name required hain."}), 400

    database.update_latest_app_version(v_code, v_name, changelog, apk_url, force_update, broadcast_active)
    return jsonify({
        "success": True,
        "message": f"Naya Version {v_name} (Code: {v_code}) successfully publish ho gaya hai! Sabhi users ke phone par alert on ho gaya hai."
    })

@app.route("/api/app-version/toggle", methods=["POST"])
def toggle_app_version_broadcast():
    """Owner-only endpoint to toggle update alert broadcast ON or OFF."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    data = request.get_json(silent=True) or {}
    pin = data.get("pin") or request.args.get("pin")
    if not is_owner and str(pin).strip() != "Sandip@@12":
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403

    active = bool(data.get("active", False))
    database.set_app_version_broadcast(active)
    status_txt = "ON (Abhi sabhi phones par alert dikhega)" if active else "OFF (Abhi kisi ko koi alert nahi dikhega)"
    return jsonify({
        "success": True,
        "broadcast_active": active,
        "message": f"App Update Alert successfully {status_txt} kar diya gaya hai."
    })


@app.route("/api/sync/batch", methods=["POST", "OPTIONS"])
def sync_batch_entries():
    if request.method == "OPTIONS":
        return jsonify({"status": "ok"})
    try:
        data = request.get_json() or {}
        entries = data.get("entries", [])
        saved_count = 0
        for e in entries:
            site_id = int(e.get("site_id"))
            items = e.get("items", [])
            usage_date = e.get("usage_date") or datetime.date.today().strftime("%Y-%m-%d")
            purpose = e.get("purpose", "")
            entered_by = e.get("entered_by", "")
            for item in items:
                mat_id = int(item["material_id"])
                qty = float(item["quantity"])
                rate = float(item.get("rate") or 0)
                remarks = item.get("remarks", "")
                if qty > 0:
                    database.add_consumption_entry(
                        site_id=site_id,
                        material_id=mat_id,
                        usage_date=usage_date,
                        quantity=qty,
                        rate=rate,
                        purpose=purpose,
                        entered_by=entered_by,
                        remarks=remarks
                    )
                    saved_count += 1
        return jsonify({"success": True, "saved_count": saved_count, "message": f"{saved_count} offline entries synced!"})
    except Exception as ex:
        return jsonify({"success": False, "error": str(ex)}), 500

@app.route("/api/live-entries", methods=["GET", "OPTIONS"])
def get_live_entries_api():
    if request.method == "OPTIONS":
        return "", 200
    try:
        entries, _ = database.get_site_report()
        return jsonify({"success": True, "entries": entries})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@app.route("/health", methods=["GET"])
@app.route("/ping", methods=["GET"])
def health_ping():
    return jsonify({
        "status": "online",
        "service": "Sandip Kumar Material Tracker",
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }), 200


@app.route("/api/live-status", methods=["GET"])
def live_status():
    try:
        stats = database.get_dashboard_stats()
        return jsonify({
            "status": "online",
            "total_entries": stats.get("total_entries", 0),
            "total_cost": stats.get("total_cost", 0),
            "server_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        })
    except Exception as ex:
        return jsonify({"status": "online", "error": str(ex)})


# ==========================================
# OFFICE WORK (Sandip@@12) AUTHENTICATION
# ==========================================
@app.route("/api/owner/login", methods=["POST", "OPTIONS"])
def owner_login_api():
    if request.method == "OPTIONS":
        return "", 200
    data = request.get_json(silent=True) or {}
    pin = str(data.get("pin", "")).strip()
    if pin in ["Sandip@@12", "9835180075"]:
        session.permanent = True
        session["is_owner"] = True
        session["role"] = "owner"
        session["worker_name"] = "Sandip Kumar"
        return jsonify({"success": True, "is_owner": True, "role": "owner", "message": "🏢 Office Work Active!"})
    return jsonify({"success": False, "is_owner": False, "message": "❌ Incorrect password! Please enter correct Office Work password."}), 401

@app.route("/api/owner/logout", methods=["POST", "GET"])
def owner_logout_api():
    session.permanent = False
    session.clear()
    resp = jsonify({"success": True, "is_owner": False, "message": "Office Work mode ended."})
    return _apply_logout_headers(resp)

@app.route("/api/owner/status", methods=["GET"])
def owner_status_api():
    return jsonify({"is_owner": session.get("is_owner", False)})


# ==========================================
# DAILY MANPOWER ATTENDANCE ROUTES
# ==========================================
@app.route("/attendance")
def attendance_view():
    selected_date = request.args.get("date")
    if not selected_date:
        ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
        selected_date = ist_now.strftime("%Y-%m-%d")

    # Manual Attendance View: Preserves manual entries.
    # Note: GPS auto-sync only runs when user explicitly clicks 'GPS Auto-Sync' button.

    rows, totals = database.get_daily_manpower(selected_date)

    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")
    is_supervisor_view = False
    locked_site = None

    if not is_owner and user_site_id:
        is_supervisor_view = True
        user_site_id = int(user_site_id)
        locked_site = database.get_site_by_id(user_site_id)
        rows = [r for r in rows if r["site_id"] == user_site_id]
        if rows:
            r0 = rows[0]
            totals = {
                "site_incharge": r0.get("site_incharge", 0),
                "supervisor": r0.get("supervisor", 0),
                "electrician": r0.get("electrician", 0),
                "gi_mistri": r0.get("gi_mistri", 0),
                "deo": r0.get("deo", 0),
                "plumber": r0.get("plumber", 0),
                "helper": r0.get("helper", 0),
                "other": r0.get("other", 0),
                "total": r0.get("total", 0)
            }
        else:
            totals = {
                "site_incharge": 0, "supervisor": 0, "electrician": 0,
                "gi_mistri": 0, "deo": 0, "plumber": 0, "helper": 0, "other": 0, "total": 0
            }

    # Format date for red title: DD/MM/YYYY
    try:
        parts = selected_date.split("-")
        formatted_date = f"{parts[2]}/{parts[1]}/{parts[0]}" if len(parts) == 3 else selected_date
    except:
        formatted_date = selected_date

    # Fetch workers & sites for quick photo punch & quick add
    all_sites = database.get_all_sites()
    if is_supervisor_view and user_site_id:
        site_workers = database.get_all_workers_for_site(user_site_id)
        sites = [s for s in all_sites if s["id"] == user_site_id]
    else:
        site_workers = database.get_all_workers()
        sites = all_sites

    # Fetch verified photo attendances for today to show live photo feed on this page
    today_geo_rows, _ = database.get_geo_attendance_today(selected_date)
    if is_supervisor_view and user_site_id:
        today_geo_rows = [r for r in today_geo_rows if r["site_id"] == user_site_id]
    today_photos = [r for r in today_geo_rows if r.get("photo_url")]

    return render_template(
        "attendance.html",
        selected_date=selected_date,
        formatted_date=formatted_date,
        rows=rows,
        totals=totals,
        is_supervisor_view=is_supervisor_view,
        locked_site=locked_site,
        site_workers=site_workers,
        sites=sites,
        today_photos=today_photos
    )

@app.route("/api/attendance", methods=["GET", "POST", "OPTIONS"])
def save_attendance_api():
    if request.method == "OPTIONS":
        return "", 200
    if request.method == "GET":
        att_date = request.args.get("date")
        if not att_date:
            ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
            att_date = ist_now.strftime("%Y-%m-%d")
        rows, totals = database.get_daily_manpower(att_date)
        is_owner = session.get("is_owner", False)
        user_site_id = session.get("site_id")
        if not is_owner and user_site_id:
            rows = [r for r in rows if r["site_id"] == int(user_site_id)]
        return jsonify({"success": True, "date": att_date, "rows": rows, "totals": totals})
    try:
        data = request.get_json(silent=True) or {}
        att_date = data.get("date")
        rows = data.get("rows", [])
        if not att_date:
            return jsonify({"success": False, "message": "Date is required."}), 400

        # Security check: If not owner, only allow saving attendance for supervisor's site
        is_owner = session.get("is_owner", False)
        user_site_id = session.get("site_id")
        if not is_owner and user_site_id:
            rows = [r for r in rows if int(r.get("site_id", 0)) == int(user_site_id)]

        database.save_daily_manpower(att_date, rows, updated_by=session.get("worker_name", "Web User"))
        return jsonify({"success": True, "message": f"{att_date} attendance saved successfully!"})
    except Exception as ex:
        return jsonify({"success": False, "message": str(ex)}), 500

@app.route("/api/attendance/auto-fetch", methods=["POST", "GET", "OPTIONS"])
def auto_fetch_attendance_from_gps():
    if request.method == "OPTIONS":
        return "", 200
    try:
        ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
        att_date = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
        res = database.auto_sync_gps_to_manpower(att_date)
        rows, totals = database.get_daily_manpower(att_date)
        is_owner = session.get("is_owner", False)
        user_site_id = session.get("site_id")
        if not is_owner and user_site_id:
            rows = [r for r in rows if r["site_id"] == int(user_site_id)]
        return jsonify({
            "success": True,
            "date": att_date,
            "updated_sites": res["updated_sites"],
            "total_workers": res["total_workers"],
            "site_counts": res["site_counts"],
            "rows": rows,
            "totals": totals,
            "message": f"✅ Auto-synced attendance for {res['total_workers']} worker(s) across 21 sites!"
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/export/manpower-excel")
def export_manpower_excel():
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    att_date = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    rows, totals = database.get_daily_manpower(att_date)
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")
    if not is_owner and user_site_id:
        rows = [r for r in rows if r["site_id"] == int(user_site_id)]

    excel_file = exporter.generate_manpower_excel(att_date, rows, totals)
    
    clean_date = att_date.replace("-", "_")
    filename = f"MANPOWER_ATTENDANCE_{clean_date}.xlsx"

    return send_file(
        excel_file,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

@app.route("/export/manpower-pdf")
def export_manpower_pdf():
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    att_date = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    rows, totals = database.get_daily_manpower(att_date)

    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")
    if not is_owner and user_site_id:
        user_site_id = int(user_site_id)
        rows = [r for r in rows if r["site_id"] == user_site_id]
        if rows:
            r0 = rows[0]
            totals = {
                "site_incharge": r0.get("site_incharge", 0),
                "supervisor": r0.get("supervisor", 0),
                "electrician": r0.get("electrician", 0),
                "gi_mistri": r0.get("gi_mistri", 0),
                "deo": r0.get("deo", 0),
                "plumber": r0.get("plumber", 0),
                "helper": r0.get("helper", 0),
                "other": r0.get("other", 0),
                "total": r0.get("total", 0)
            }

    pdf_file = exporter.generate_manpower_pdf(att_date, rows, totals)
    
    clean_date = att_date.replace("-", "_")
    filename = f"MANPOWER_ATTENDANCE_{clean_date}.pdf"

    return send_file(
        pdf_file,
        as_attachment=True,
        download_name=filename,
        mimetype="application/pdf"
    )


def _resolve_monthly_attendance_params():
    """Shared month + site resolution with strict supervisor site isolation."""
    is_owner = session.get("is_owner", False) or session.get("role") == "owner"
    user_site_id = session.get("site_id")
    is_supervisor_view = (not is_owner and bool(user_site_id))

    all_sites = database.get_all_sites()
    if is_supervisor_view:
        locked_sid = int(user_site_id)
        selected_site_id = locked_sid
        sites = [s for s in all_sites if s["id"] == locked_sid]
    else:
        raw_sid = (request.args.get("site_id") or "").strip()
        selected_site_id = int(raw_sid) if raw_sid.isdigit() else None
        if selected_site_id and not any(s["id"] == selected_site_id for s in all_sites):
            selected_site_id = None
        sites = all_sites

    selected_site = database.get_site_by_id(selected_site_id) if selected_site_id else None
    available_months = database.get_available_manpower_months(site_id=selected_site_id)

    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    current_month_str = ist_now.strftime("%Y-%m")

    raw_month = (request.args.get("month") or "").strip()
    if raw_month and re.match(r"^\d{4}-(0[1-9]|1[0-2])$", raw_month):
        selected_month = raw_month
    elif any(m["ym"] == current_month_str for m in available_months):
        selected_month = current_month_str
    elif available_months:
        selected_month = available_months[0]["ym"]
    else:
        selected_month = current_month_str

    y, m = int(selected_month[:4]), int(selected_month[5:7])
    prev_month = f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"
    next_month = f"{y + 1}-01" if m == 12 else f"{y}-{m + 1:02d}"

    return {
        "is_owner": is_owner,
        "is_supervisor_view": is_supervisor_view,
        "sites": sites,
        "selected_site_id": selected_site_id,
        "selected_site": selected_site,
        "available_months": available_months,
        "selected_month": selected_month,
        "current_month_str": current_month_str,
        "prev_month": prev_month,
        "next_month": next_month,
    }


@app.route("/attendance/monthly")
def monthly_attendance_view():
    params = _resolve_monthly_attendance_params()
    report = database.get_monthly_manpower_report(
        params["selected_month"],
        site_id=params["selected_site_id"]
    )
    return render_template(
        "monthly_attendance.html",
        report=report,
        sites=params["sites"],
        selected_site=params["selected_site"],
        selected_site_id=params["selected_site_id"],
        selected_month=params["selected_month"],
        current_month_str=params["current_month_str"],
        prev_month=params["prev_month"],
        next_month=params["next_month"],
        available_months=params["available_months"],
        is_supervisor_view=params["is_supervisor_view"],
        is_owner=params["is_owner"]
    )


@app.route("/export/manpower-monthly-excel")
def export_manpower_monthly_excel():
    params = _resolve_monthly_attendance_params()
    report = database.get_monthly_manpower_report(
        params["selected_month"],
        site_id=params["selected_site_id"]
    )
    excel_file = exporter.generate_monthly_manpower_excel(report, selected_site=params["selected_site"])
    clean_month = params["selected_month"].replace("-", "_")
    if params["selected_site"]:
        clean_site = re.sub(r"[^A-Za-z0-9]+", "_", params["selected_site"]["name"]).strip("_").upper()
        filename = f"MONTHLY_ATTENDANCE_{clean_site}_{clean_month}.xlsx"
    else:
        filename = f"MONTHLY_ATTENDANCE_ALL_SITES_{clean_month}.xlsx"

    return send_file(
        excel_file,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

# ==========================================
# 8.1 SITE WORK PHOTOS & A4 4-PHOTO ALBUM ROUTES
# ==========================================

@app.route("/site-photos")
def site_photos_view():
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")

    site_id_arg = request.args.get("site_id")
    selected_site_id = int(site_id_arg) if (site_id_arg and site_id_arg.isdigit()) else None

    # SECURITY LOCK: If supervisor / non-owner, strictly lock to assigned site
    if not is_owner and user_site_id:
        selected_site_id = int(user_site_id)

    selected_month = request.args.get("month", "").strip()
    selected_date = request.args.get("date", "").strip()
    selected_category = request.args.get("category", "").strip()

    sites = database.get_all_sites()
    if not is_owner and user_site_id:
        sites = [s for s in sites if s["id"] == int(user_site_id)]

    selected_site = database.get_site_by_id(selected_site_id) if selected_site_id else None
    available_months = database.get_available_photo_months(site_id=selected_site_id)

    # If no month chosen and we have available months, pick the latest month
    if not selected_month and not selected_date and available_months:
        selected_month = available_months[0]["ym"]
    elif not selected_month and not selected_date:
        ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
        selected_month = ist_now.strftime("%Y-%m")

    photos = database.get_site_work_photos(
        site_id=selected_site_id,
        month_str=selected_month if not selected_date else None,
        date_str=selected_date if selected_date else None,
        category=selected_category,
        limit=1000
    )

    total_photos = len(photos)
    total_pages = (total_photos + 3) // 4 if total_photos > 0 else 0
    categories = photo_service.PHOTO_CATEGORIES
    category_counts = database.get_photo_category_counts(site_id=selected_site_id, month_str=selected_month)

    return render_template(
        "site_photos.html",
        sites=sites,
        selected_site=selected_site,
        selected_site_id=selected_site_id,
        locked_site_id=int(user_site_id) if (not is_owner and user_site_id) else None,
        months=available_months,
        selected_month=selected_month,
        selected_date=selected_date,
        selected_category=selected_category,
        categories=categories,
        photos=photos,
        total_photos=total_photos,
        total_pages=total_pages,
        category_counts=category_counts
    )


@app.route("/site-photos/upload", methods=["GET", "POST"])
def site_photo_upload():
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")

    if request.method == "POST":
        try:
            site_id_raw = request.form.get("site_id")
            if not site_id_raw:
                return jsonify({"success": False, "message": "Please select a site"}), 400
            
            # SECURITY RESTRICTION: Non-owners can only upload photos for their own assigned site
            if not is_owner and user_site_id:
                if int(site_id_raw) != int(user_site_id):
                    return jsonify({"success": False, "message": "❌ Security Restriction: You can only upload photos for your authorized site."}), 403

            site = database.get_site_by_id(int(site_id_raw))
            if not site:
                return jsonify({"success": False, "message": "Invalid site"}), 400

            file = request.files.get("photo")
            if not file or file.filename == "":
                return jsonify({"success": False, "message": "Please capture/select work photo"}), 400

            category = request.form.get("category") or "General Work"
            description = request.form.get("description", "").strip()
            photo_date = request.form.get("photo_date")
            uploaded_by = request.form.get("uploaded_by") or session.get("worker_name") or session.get("supervisor_name") or "Staff"
            uploader_phone = session.get("worker_phone") or request.form.get("uploader_phone", "")

            lat = request.form.get("latitude")
            lng = request.form.get("longitude")
            accuracy = request.form.get("accuracy", 0)

            res = photo_service.process_and_save_photo(
                file_storage=file,
                site=site,
                category=category,
                description=description,
                lat=lat,
                lng=lng,
                accuracy=accuracy,
                photo_date=photo_date,
                uploaded_by=uploaded_by,
                uploader_phone=uploader_phone
            )

            return jsonify({
                "success": True,
                "message": f"✅ {site['name']} photo saved successfully!",
                "photo": res
            })
        except Exception as e:
            return jsonify({"success": False, "message": str(e)}), 500

    # GET: Render Mobile Upload Page
    sites = database.get_all_sites()
    site_id_arg = request.args.get("site_id")
    selected_site_id = int(site_id_arg) if (site_id_arg and site_id_arg.isdigit()) else None

    # SECURITY LOCK: If non-owner, lock strictly to assigned site
    if not is_owner and user_site_id:
        selected_site_id = int(user_site_id)
        sites = [s for s in sites if s["id"] == int(user_site_id)]

    uploader_name = session.get("worker_name") or session.get("supervisor_name") or ""
    categories = photo_service.PHOTO_CATEGORIES
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")

    return render_template(
        "photo_upload.html",
        sites=sites,
        selected_site_id=selected_site_id,
        locked_site_id=int(user_site_id) if (not is_owner and user_site_id) else None,
        uploader_name=uploader_name,
        categories=categories,
        today=today
    )


@app.route("/api/site-photos/delete/<int:photo_id>", methods=["POST", "DELETE"])
def delete_site_photo_api(photo_id):
    try:
        is_owner = session.get("is_owner", False)
        user_site_id = session.get("site_id")

        # Security check: If not owner, verify photo belongs to user's site
        if not is_owner and user_site_id:
            conn = database.get_db()
            cursor = conn.cursor()
            cursor.execute("SELECT site_id FROM site_work_photos WHERE id = ?", (photo_id,))
            row = cursor.fetchone()
            conn.close()
            if not row or row[0] != int(user_site_id):
                return jsonify({"success": False, "message": "❌ Security Restriction: You can only delete photos for your authorized site."}), 403

        url = database.delete_site_work_photo(photo_id)
        if url and url.startswith("/static/"):
            disk_path = url.lstrip("/")
            if os.path.exists(disk_path):
                try:
                    os.remove(disk_path)
                except Exception:
                    pass
        return jsonify({"success": True, "message": "Photo deleted successfully"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/export/site-photos-pdf")
def export_site_photos_pdf():
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")

    site_id_arg = request.args.get("site_id")
    selected_site_id = int(site_id_arg) if (site_id_arg and site_id_arg.isdigit()) else None

    # SECURITY LOCK: If non-owner, strictly lock to assigned site
    if not is_owner and user_site_id:
        selected_site_id = int(user_site_id)

    selected_month = request.args.get("month", "").strip()
    selected_date = request.args.get("date", "").strip()
    selected_category = request.args.get("category", "").strip()

    selected_site = database.get_site_by_id(selected_site_id) if selected_site_id else None

    if not selected_month and not selected_date:
        ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
        selected_month = ist_now.strftime("%Y-%m")

    photos = database.get_site_work_photos(
        site_id=selected_site_id,
        month_str=selected_month if not selected_date else None,
        date_str=selected_date if selected_date else None,
        category=selected_category,
        limit=2000
    )

    pdf_buffer = exporter.generate_photo_album_pdf(
        site=selected_site,
        month_str=selected_date if selected_date else selected_month,
        photos=photos
    )

    site_slug = selected_site["code"].replace(" ", "_") if selected_site else "ALL_SITES"
    period_slug = (selected_date or selected_month).replace("-", "_")
    filename = f"A4_PHOTO_ALBUM_{site_slug}_{period_slug}.pdf"

    return send_file(
        pdf_buffer,
        as_attachment=True,
        download_name=filename,
        mimetype="application/pdf"
    )


@app.route("/site-photos/print-album")
def site_photos_print_album():
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")

    site_id_arg = request.args.get("site_id")
    selected_site_id = int(site_id_arg) if (site_id_arg and site_id_arg.isdigit()) else None

    # SECURITY LOCK: If non-owner, strictly lock to assigned site
    if not is_owner and user_site_id:
        selected_site_id = int(user_site_id)

    selected_month = request.args.get("month", "").strip()
    selected_date = request.args.get("date", "").strip()
    selected_category = request.args.get("category", "").strip()

    selected_site = database.get_site_by_id(selected_site_id) if selected_site_id else None

    if not selected_month and not selected_date:
        ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
        selected_month = ist_now.strftime("%Y-%m")

    photos = database.get_site_work_photos(
        site_id=selected_site_id,
        month_str=selected_month if not selected_date else None,
        date_str=selected_date if selected_date else None,
        category=selected_category,
        limit=2000
    )

    # Chunk photos into pages of exactly 4 photos each
    pages = [photos[i:i+4] for i in range(0, len(photos), 4)] if photos else []

    return render_template(
        "site_photos_print.html",
        pages=pages,
        selected_site=selected_site,
        selected_site_id=selected_site_id,
        selected_month=selected_date if selected_date else selected_month
    )


# 9. Site Stock & Inventory Register
@app.route("/stock")
def site_stock():
    user_site_id = session.get("site_id")
    user_role = session.get("role")
    is_owner_admin = (session.get("is_owner", False) or user_role == "owner") and not user_site_id

    # STRICT SITE LOCK: Anyone bound to a site (supervisor) can ONLY see their assigned site!
    if user_site_id:
        selected_site_id = int(user_site_id)
        locked_site_id = int(user_site_id)
        selected_site = database.get_site_by_id(selected_site_id)
        sites = [selected_site] if selected_site else []
    elif is_owner_admin:
        site_id_arg = request.args.get("site_id")
        selected_site_id = int(site_id_arg) if (site_id_arg and site_id_arg.isdigit()) else None
        locked_site_id = None
        sites = database.get_all_sites()
        selected_site = database.get_site_by_id(selected_site_id) if selected_site_id else None
    else:
        return redirect(url_for("login_page"))

    materials = database.get_all_materials()
    if not is_owner_admin:
        sanitized_materials = []
        for m in materials:
            mc = dict(m)
            mc["rate"] = 0
            sanitized_materials.append(mc)
        materials = sanitized_materials

    stock_rows = database.get_site_stock_inventory(site_id=selected_site_id)
    all_overview = database.get_all_sites_stock_overview()
    if user_site_id:
        overview = [o for o in all_overview.get("site_cards", []) if o.get("id") == int(user_site_id)]
    else:
        overview = all_overview.get("site_cards", [])

    total_inward_sum = sum(r["total_inward"] for r in stock_rows)
    total_consumed_sum = sum(r["total_consumed"] for r in stock_rows)
    balance_sum = sum(r["balance_stock"] for r in stock_rows)
    low_stock_count = sum(1 for r in stock_rows if r["status"] in ["low_stock", "out_of_stock"])

    return render_template(
        "stock.html",
        sites=sites,
        materials=materials,
        stock_rows=stock_rows,
        overview=overview,
        selected_site=selected_site,
        selected_site_id=selected_site_id,
        locked_site_id=locked_site_id,
        total_inward_sum=total_inward_sum,
        total_consumed_sum=total_consumed_sum,
        balance_sum=balance_sum,
        low_stock_count=low_stock_count,
        is_master_owner=is_owner_admin,
        today=datetime.date.today().strftime("%Y-%m-%d")
    )

@app.route("/api/stock/inward", methods=["POST", "OPTIONS"])
def save_stock_inward():
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        # Require Owner PIN or logged-in Master Owner
        pin = request.args.get("pin") or data.get("pin") or request.headers.get("X-Admin-PIN")
        is_master_owner = (session.get("is_owner", False) or 
                           session.get("role") == "owner" or 
                           session.get("worker_phone") == "9835180075")

        # STRICT PIN ENFORCEMENT: If not master owner, strictly verify PIN is Sandip@@12
        if not is_master_owner:
            if not pin or str(pin).strip() != "Sandip@@12":
                return jsonify({
                    "success": False, 
                    "message": "❌ Incorrect Password! Only authorized owner with valid password can dispatch stock."
                }), 403

        site_id = data.get("site_id")
        # SECURITY RESTRICTION: Non-master supervisors can only add stock to their own assigned site
        user_site_id = session.get("site_id")
        if not is_master_owner and user_site_id:
            if int(site_id) != int(user_site_id):
                return jsonify({"success": False, "message": "❌ Security Restriction: You can only record materials for your authorized site."}), 403

        inward_date = data.get("inward_date") or datetime.date.today().strftime("%Y-%m-%d")
        challan_no = data.get("challan_no", "")
        supplier = data.get("supplier", "Owner / Head Office")
        remarks = data.get("remarks", "")
        items = data.get("items", [])

        if not site_id or not items:
            return jsonify({"success": False, "message": "Site and materials are required."}), 400

        added_count = 0
        for it in items:
            mat_id = int(it.get("material_id"))
            qty = float(it.get("quantity") or 0)
            if qty > 0:
                database.add_inward_entry(
                    site_id=int(site_id),
                    material_id=mat_id,
                    inward_date=inward_date,
                    quantity=qty,
                    challan_no=challan_no,
                    supplier=supplier,
                    remarks=remarks
                )
                added_count += 1

        return jsonify({
            "success": True,
            "message": f"Inward entry for {added_count} material(s) recorded successfully!",
            "count": added_count
        })
    except Exception as ex:
        return jsonify({"success": False, "message": f"Error: {str(ex)}"}), 500

@app.route("/api/stock/reset-zero", methods=["POST", "OPTIONS"])
def reset_stock_zero_api():
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = request.args.get("pin") or data.get("pin") or request.headers.get("X-Admin-PIN")
        is_owner_auth = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075" or (pin and str(pin).strip() in ["Sandip@@12"]))
        if not is_owner_auth:
            return jsonify({"success": False, "message": "❌ Incorrect Password! Only authorized owner can reset stock to 0."}), 403

        site_id = data.get("site_id")
        if site_id:
            site_id = int(site_id)

        database.backup_database()
        database.reset_stock_to_zero(site_id=site_id)

        msg = "All site stock balances have been reset to 0." if not site_id else "Site stock balance has been reset to 0."
        return jsonify({"success": True, "message": msg})
    except Exception as ex:
        return jsonify({"success": False, "message": str(ex)}), 500

@app.route("/api/stock/ledger/<int:site_id>/<int:material_id>")
def get_stock_ledger_api(site_id, material_id):
    try:
        ledger = database.get_material_stock_ledger(site_id, material_id)
        return jsonify({"success": True, "ledger": ledger})
    except Exception as ex:
        return jsonify({"success": False, "message": str(ex)}), 500

@app.route("/api/stock/inward/<int:entry_id>", methods=["DELETE", "OPTIONS"])
def delete_stock_inward_api(entry_id):
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = request.args.get("pin") or data.get("pin") or request.headers.get("X-Admin-PIN")
        is_owner_auth = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075" or (pin and str(pin).strip() in ["Sandip@@12"]))
        if not is_owner_auth:
            return jsonify({"success": False, "message": "❌ Incorrect Password! Only authorized owner can delete inward entries."}), 403

        database.delete_inward_entry(entry_id)
        return jsonify({"success": True, "message": "Inward entry deleted successfully."})
    except Exception as ex:
        return jsonify({"success": False, "message": str(ex)}), 500

@app.route("/export/stock-excel")
def export_stock_excel():
    site_id_arg = request.args.get("site_id")
    selected_site_id = int(site_id_arg) if (site_id_arg and site_id_arg.isdigit()) else None
    user_site_id = session.get("site_id")
    if not _is_master_owner() and user_site_id:
        selected_site_id = int(user_site_id)
    
    site_name = None
    if selected_site_id:
        s = database.get_site_by_id(selected_site_id)
        if s:
            site_name = s["name"]

    stock_rows = database.get_site_stock_inventory(site_id=selected_site_id)
    excel_file = exporter.generate_site_stock_excel(stock_rows, site_name=site_name)

    safe_name = (site_name or "ALL_SITES").replace(" ", "_")
    filename = f"SITE_STOCK_REGISTER_{safe_name}_{datetime.date.today().strftime('%Y%m%d')}.xlsx"

    return send_file(
        excel_file,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


# ==========================================
# GPS ATTENDANCE SYSTEM ROUTES
# ==========================================

@app.route("/geo-attendance")
def geo_attendance_admin():
    """Live GPS attendance dashboard."""
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    date_str = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    rows, date_used = database.get_geo_attendance_today(date_str)
    sites = database.get_all_sites()
    workers = database.get_all_workers()

    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")
    if not is_owner and user_site_id:
        user_site_id = int(user_site_id)
        rows = [r for r in rows if r["site_id"] == user_site_id]
        sites = [s for s in sites if s["id"] == user_site_id]
        workers = [w for w in workers if w["site_id"] == user_site_id]

    # Group rows by site for display - initialize all sites so any site can be selected and viewed
    by_site = {}
    for s in sites:
        by_site[s["id"]] = {"site_name": s["name"], "site_code": s["code"], "workers": []}
    for r in rows:
        sid = r["site_id"]
        if sid in by_site:
            by_site[sid]["workers"].append(r)
        else:
            by_site[sid] = {"site_name": r["site_name"], "site_code": r["site_code"], "workers": [r]}

    # Summary counts
    total_w = len(rows)
    present_w = sum(1 for r in rows if r.get("att_status") == "present")
    left_w = sum(1 for r in rows if r.get("att_status") == "left")
    absent_w = total_w - present_w - left_w

    points_counts = database.get_geo_points_counts_by_site()
    site_points_map = {s["id"]: database.get_site_geo_points(s["id"]) for s in sites}

    # Silent Supervisor Live Tracking (Only visible to Owner, never to supervisors)
    supervisors_tracking = []
    if is_owner or session.get("role") == "owner":
        supervisors_tracking = database.get_supervisors_live_tracking_today(date_str)

    return render_template(
        "geo_attendance.html",
        rows=rows,
        by_site=by_site,
        date_str=date_str,
        sites=sites,
        workers=workers,
        total_w=total_w,
        present_w=present_w,
        left_w=left_w,
        absent_w=absent_w,
        points_counts=points_counts,
        site_points_map=site_points_map,
        supervisors_tracking=supervisors_tracking
    )


@app.route("/api/geo-attendance/today")
def geo_attendance_today_api():
    """JSON API for live refresh of GPS attendance data."""
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    date_str = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    rows, _ = database.get_geo_attendance_today(date_str)
    is_owner = session.get("is_owner", False)
    user_site_id = session.get("site_id")
    if not is_owner and user_site_id:
        rows = [r for r in rows if r["site_id"] == int(user_site_id)]
    return jsonify({"success": True, "date": date_str, "workers": rows})


@app.route("/api/worker/ping", methods=["POST", "OPTIONS"])
def worker_location_ping():
    """Receives GPS coordinates from a worker's phone and updates attendance."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        token = data.get("token", "").strip()
        lat = _safe_float(data.get("lat"), 0.0)
        lng = _safe_float(data.get("lng"), 0.0)

        if not token or not lat or not lng:
            return jsonify({"success": False, "message": "Token aur location zaruri hai."}), 400

        worker = database.get_worker_by_token(token)
        if not worker:
            return jsonify({"success": False, "message": "Worker nahi mila ya inactive hai."}), 404

        site_lat = worker.get("site_lat")
        site_lng = worker.get("site_lng")
        radius = worker.get("site_radius") or 1000

        result = database.process_location_ping(
            worker_id=worker["id"],
            site_id=worker["site_id"],
            lat=lat,
            lng=lng,
            site_lat=site_lat,
            site_lng=site_lng,
            radius=radius
        )

        if result.get("distance_m") == 99999.0 and not result.get("is_on_site") and result.get("nearest_point_name") == "GPS Not Set":
            return jsonify({
                "success": True,
                "warning": "Site ka GPS set nahi hua. Admin se GPS set karwayein.",
                "is_on_site": False,
                "distance_m": None,
                "action": "no_gps"
            })

        return jsonify({
            "success": True,
            "worker_name": worker["name"],
            "site_name": worker["site_name"],
            "radius": radius,
            **result
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/geo-attendance/photo-checkin", methods=["POST", "OPTIONS"])
def geo_attendance_photo_checkin():
    """
    Supervisor / Worker photo attendance endpoint with GPS stamping.
    Accepts individual or group photo check-in.
    """
    if request.method == "OPTIONS":
        return "", 200
    try:
        is_json = request.is_json
        if is_json:
            data = request.get_json() or {}
            photo_data = data.get("photo") or data.get("photo_base64")
            worker_id_raw = data.get("worker_id")
            worker_ids = data.get("worker_ids")
            site_id = int(data.get("site_id", 0))
            lat = data.get("latitude")
            lng = data.get("longitude")
            accuracy = data.get("accuracy", 0)
            check_type = data.get("check_type", "check_in")
            att_date = data.get("date")
        else:
            photo_file = request.files.get("photo")
            photo_data = photo_file or request.form.get("photo_base64")
            worker_id_raw = request.form.get("worker_id")
            worker_ids_str = request.form.get("worker_ids")
            worker_ids = [int(x.strip()) for x in worker_ids_str.split(",") if x.strip().isdigit()] if worker_ids_str else None
            site_id = int(request.form.get("site_id", 0))
            lat = request.form.get("latitude")
            lng = request.form.get("longitude")
            accuracy = request.form.get("accuracy", 0)
            check_type = request.form.get("check_type", "check_in")
            att_date = request.form.get("date")

        if not photo_data:
            return jsonify({"success": False, "message": "Please capture attendance photo."}), 400

        target_wids = []
        if worker_ids and isinstance(worker_ids, list):
            target_wids = [int(w) for w in worker_ids if w]
        elif worker_id_raw:
            if str(worker_id_raw).isdigit():
                target_wids = [int(worker_id_raw)]
            elif "," in str(worker_id_raw):
                target_wids = [int(x.strip()) for x in str(worker_id_raw).split(",") if x.strip().isdigit()]

        if not target_wids:
            return jsonify({"success": False, "message": "Please select at least 1 worker."}), 400

        is_owner = session.get("is_owner", False) or session.get("role") == "owner"
        user_site_id = session.get("site_id")

        primary_worker = database.get_worker_by_id(target_wids[0]) if target_wids else None
        if not site_id and primary_worker:
            site_id = primary_worker["site_id"]

        if not is_owner and user_site_id and site_id and int(user_site_id) != site_id:
            return jsonify({"success": False, "message": "❌ Security Restriction: You can only record attendance for your own site."}), 403

        site = database.get_site_by_id(site_id) if site_id else None
        site_name = site["name"] if site else (primary_worker["site_name"] if primary_worker else "Site")
        site_code = site["code"] if site else (primary_worker["site_code"] if primary_worker else f"SITE-{site_id}")

        w_name = primary_worker["name"] if primary_worker else "Worker"
        w_role = primary_worker["role"] if primary_worker else "Staff"
        if len(target_wids) > 1:
            w_name = f"{w_name} + {len(target_wids)-1} other worker(s) (Group Photo)"
            w_role = "Team / Group"

        # Process photo with GPS watermark
        photo_url = photo_service.process_and_save_attendance_photo(
            file_storage=photo_data,
            worker_name=w_name,
            worker_role=w_role,
            site_name=site_name,
            site_code=site_code,
            lat=lat,
            lng=lng,
            accuracy=accuracy,
            att_date=att_date,
            check_type=check_type
        )

        results = []
        for wid in target_wids:
            res = database.save_worker_photo_attendance(
                worker_id=wid,
                site_id=site_id,
                lat=lat,
                lng=lng,
                photo_url=photo_url,
                att_date=att_date,
                check_type=check_type
            )
            results.append({"worker_id": wid, **res})

        # Silently record supervisor's live location ping during worker photo attendance
        if lat and lng:
            try:
                sup_name = session.get("worker_name") or (site.get("supervisor") if site else "Supervisor")
                sup_phone = session.get("worker_phone") or (site.get("contact") if site else "")
                database.log_supervisor_silent_ping(
                    site_id=site_id,
                    supervisor_name=sup_name,
                    phone=sup_phone,
                    lat=lat,
                    lng=lng,
                    accuracy=accuracy,
                    page_source=f"Photo Attendance ({check_type})"
                )
            except Exception:
                pass

        action_text = "Check-In" if check_type == 'check_in' else "Check-Out"
        msg = f"✅ Photo attendance ({action_text}) recorded with GPS for {len(target_wids)} worker(s)!"

        return jsonify({
            "success": True,
            "message": msg,
            "photo_url": photo_url,
            "updated_count": len(target_wids),
            "workers": results
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Error recording photo attendance: {str(e)}"}), 500


# ==========================================
# SILENT SUPERVISOR LOCATION TRACKING ROUTES
# ==========================================

@app.route("/api/supervisor/silent-ping", methods=["POST", "OPTIONS"])
def api_supervisor_silent_ping():
    """
    Silent background GPS tracking ping for site supervisors & incharges.
    Fires quietly in the background on any page visit without user interruption.
    """
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        if not data and request.form:
            data = request.form.to_dict()

        site_id = data.get("site_id") or session.get("site_id")
        if not site_id:
            return jsonify({"success": False, "message": "No site"}), 200

        site_id = int(site_id)
        sup_name = data.get("supervisor_name") or session.get("worker_name") or ""
        sup_phone = data.get("phone") or session.get("worker_phone") or ""

        # STRICT PRIVACY: NEVER track Sandip Kumar / Master Owner (9835180075)
        clean_sup_ph = "".join(filter(str.isdigit, str(sup_phone)))
        if "9835180075" in clean_sup_ph or "Sandip" in str(sup_name):
            return jsonify({"success": True, "message": "Master owner tracking disabled"}), 200

        lat = data.get("latitude")
        lng = data.get("longitude")
        acc = data.get("accuracy", 0)
        page = data.get("page", "background")

        if lat and lng:
            res = database.log_supervisor_silent_ping(
                site_id=site_id,
                supervisor_name=sup_name,
                phone=sup_phone,
                lat=lat,
                lng=lng,
                accuracy=acc,
                page_source=page
            )
            return jsonify({"success": True, "data": res})
        return jsonify({"success": False, "message": "No coordinates"}), 200
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 200


@app.route("/api/supervisor/live-tracking")
@app.route("/api/supervisors/live-tracking")
def api_supervisor_live_tracking():
    """Owner-only API for live supervisor GPS status across all sites."""
    is_owner = session.get("is_owner", False) or session.get("role") == "owner"
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized"}), 403
    
    date_str = request.args.get("date")
    data = database.get_supervisors_live_tracking_today(date_str)
    return jsonify({"success": True, "supervisors": data})


@app.route("/api/supervisor/route/<int:site_id>")
def api_supervisor_route(site_id):
    """Owner-only API for viewing today's movement trail for a supervisor."""
    is_owner = session.get("is_owner", False) or session.get("role") == "owner"
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized"}), 403
    
    date_str = request.args.get("date")
    data = database.get_supervisor_route_today(site_id, date_str)
    return jsonify({"success": True, "route": data})


@app.route("/api/workers/quick-add", methods=["POST", "OPTIONS"])
def api_worker_quick_add():
    """Quickly register a new worker by name, phone and role (Accessible to Supervisor & Owner)."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or request.form
        site_id = int(data.get("site_id", 0) or session.get("site_id", 0))
        name = str(data.get("name", "")).strip()
        phone = str(data.get("phone", "")).strip()
        role = str(data.get("role", "Helper")).strip()

        if not site_id:
            return jsonify({"success": False, "message": "Please select a site."}), 400
        if not name:
            return jsonify({"success": False, "message": "Worker name is required."}), 400

        is_owner = session.get("is_owner", False) or session.get("role") == "owner"
        user_site_id = session.get("site_id")
        if not is_owner and user_site_id and int(user_site_id) != site_id:
            return jsonify({"success": False, "message": "You can only add workers to your authorized site."}), 403

        worker_id, token = database.add_worker(site_id, name, role, phone)
        site = database.get_site_by_id(site_id)
        return jsonify({
            "success": True,
            "message": f"✅ Worker '{name}' ({role}) added successfully!",
            "worker": {
                "id": worker_id,
                "site_id": site_id,
                "site_name": site["name"] if site else "Site",
                "name": name,
                "phone": phone,
                "role": role,
                "token": token
            }
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Error adding worker: {str(e)}"}), 500


@app.route("/worker/<token>")
def worker_tracking_page(token):
    """Worker's personal GPS tracking page — opened on their phone."""
    worker = database.get_worker_by_token(token)
    if not worker:
        return "<h2 style='font-family:sans-serif;text-align:center;margin-top:40px;color:#c00'>❌ Link invalid hai ya worker inactive hai.<br>Admin se naya link maangein.</h2>", 404
    return render_template("worker_tracking.html", worker=worker)


@app.route("/api/workers", methods=["POST", "OPTIONS"])
def add_worker_api():
    """Add a new worker to a site (Owner or Supervisor of that site)."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = data.get("pin", "")
        is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075" or (str(pin).strip() in ["Sandip@@12"])) or session.get("role") == "owner"
        user_site_id = session.get("site_id")
        is_sup = session.get("role") in ["supervisor", "site_incharge"] or (user_site_id and not is_owner)

        if not is_owner and not is_sup:
            return jsonify({"success": False, "message": "❌ Only owner or supervisor can add workers."}), 403

        site_id = int(data.get("site_id", 0))
        if is_sup and not is_owner and user_site_id:
            site_id = int(user_site_id)

        name = data.get("name", "").strip()
        role = data.get("role", "Helper").strip()
        phone = data.get("phone", "").strip()

        if not site_id or not name:
            return jsonify({"success": False, "message": "Site aur naam zaruri hai."}), 400

        worker_id, token = database.add_worker(site_id, name, role, phone)
        base_url = request.host_url.rstrip("/")
        worker_link = f"{base_url}/worker/{token}"
        return jsonify({
            "success": True,
            "worker_id": worker_id,
            "token": token,
            "worker_link": worker_link,
            "message": f"✅ {name} ({role}) ko successfully add kar diya!"
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/workers/<int:worker_id>/delete", methods=["POST", "OPTIONS"])
def delete_worker_api(worker_id):
    """Admin: soft-delete a worker (is_active = 0)."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = data.get("pin", "")
        is_owner = session.get("is_owner", False) or (str(pin).strip() in ["Sandip@@12"])
        if not is_owner:
            return jsonify({"success": False, "message": "❌ Incorrect Password! Only owner can delete workers."}), 403
        database.delete_worker(worker_id)
        return jsonify({"success": True, "message": "Worker hataya gaya."})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/attendance/reset-today", methods=["POST", "OPTIONS"])
def reset_today_attendance_api():
    """Owner only: reset attendance records for today (or selected date) for a site or all sites."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = data.get("pin", "")
        is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075" or (str(pin).strip() in ["Sandip@@12"]))
        if not is_owner:
            return jsonify({"success": False, "message": "❌ Only authorized owner can reset attendance."}), 403

        ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
        date_str = data.get("date") or ist_now.strftime("%Y-%m-%d")
        site_id = data.get("site_id")
        site_id = int(site_id) if site_id else None

        database.reset_today_attendance(date_str, site_id)
        return jsonify({"success": True, "message": f"✅ Attendance for {date_str} reset successfully!"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/workers/reset-all", methods=["POST", "OPTIONS"])
def reset_all_workers_api():
    """Owner only: deactivates all workers for a specific site or all sites."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = data.get("pin", "")
        is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075" or (str(pin).strip() in ["Sandip@@12"]))
        if not is_owner:
            return jsonify({"success": False, "message": "❌ Only authorized owner can reset workers."}), 403

        site_id = data.get("site_id")
        site_id = int(site_id) if site_id else None

        database.reset_all_workers(site_id)
        return jsonify({"success": True, "message": "✅ Worker list reset successfully!"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/attendance/latest-data")
def api_attendance_latest_data():
    """Returns the most recent saved daily manpower attendance rows to pre-fill or restore."""
    date_req = request.args.get("date")
    conn = database.get_db()
    cur = conn.cursor()
    if date_req:
        latest_date = date_req
    else:
        # Prefer the most recent comprehensive register (with total > 5 or multiple sites)
        cur.execute("""
            SELECT att_date, count(*) as c_cnt, sum(total) as s_tot 
            FROM daily_manpower 
            GROUP BY att_date 
            HAVING s_tot > 5 
            ORDER BY att_date DESC LIMIT 1
        """)
        row = cur.fetchone()
        if not row:
            cur.execute("""
                SELECT att_date, count(*) as c_cnt, sum(total) as s_tot 
                FROM daily_manpower 
                GROUP BY att_date 
                HAVING s_tot > 0 
                ORDER BY att_date DESC LIMIT 1
            """)
            row = cur.fetchone()
        if not row:
            conn.close()
            return jsonify({"success": False, "message": "No previous records found"})
        latest_date = row["att_date"]

    rows, totals = database.get_daily_manpower(latest_date)
    conn.close()
    return jsonify({
        "success": True,
        "latest_date": latest_date,
        "rows": rows,
        "totals": totals
    })


@app.route("/api/attendance/auto-checkout", methods=["POST", "GET", "OPTIONS"])
def api_attendance_auto_checkout():
    """Triggers auto-checkout for workers who left work location after 5:00 PM (17:00 IST)."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        date_str = request.args.get("date") or (request.get_json(silent=True) or {}).get("date") or request.form.get("date")
        count = database.auto_checkout_workers_after_5pm(date_str)
        return jsonify({
            "success": True,
            "message": f"Auto-checked out {count} worker(s) outside site after 5:00 PM.",
            "checked_out_count": count
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/sites/<int:site_id>/gps", methods=["POST", "OPTIONS"])
def set_site_gps(site_id):
    """Admin / Supervisor: save GPS coordinates for a site."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = data.get("pin", "")
        is_owner = session.get("is_owner", False) or (str(pin).strip() in ["Sandip@@12"])
        is_supervisor_of_site = (session.get("role") == "supervisor" and int(session.get("site_id", 0)) == site_id)
        if not (is_owner or is_supervisor_of_site):
            return jsonify({"success": False, "message": "❌ Only authorized supervisor or owner can configure GPS."}), 403

        lat = _safe_float(data.get("latitude"), 0.0)
        lng = _safe_float(data.get("longitude"), 0.0)
        radius = _safe_int(data.get("radius"), 1000)

        if not lat or not lng:
            return jsonify({"success": False, "message": "Latitude aur longitude zaruri hai."}), 400

        database.update_site_gps(site_id, lat, lng, radius)
        return jsonify({"success": True, "message": f"✅ Site GPS set ho gaya! ({lat:.5f}, {lng:.5f}) — {radius}m radius."})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/sites/<int:site_id>/points", methods=["GET", "POST", "OPTIONS"])
def site_geo_points_api(site_id):
    """Admin / Supervisor: view and add multi-location GPS points for wide-radius sites."""
    if request.method == "OPTIONS":
        return "", 200
    if request.method == "GET":
        points = database.get_site_geo_points(site_id)
        return jsonify({"success": True, "site_id": site_id, "points": points})

    try:
        data = request.get_json(silent=True) or {}
        pin = data.get("pin", "")
        is_owner = session.get("is_owner", False) or (str(pin).strip() in ["Sandip@@12"])
        is_supervisor_of_site = (session.get("role") == "supervisor" and int(session.get("site_id", 0)) == site_id)
        if not (is_owner or is_supervisor_of_site):
            return jsonify({"success": False, "message": "❌ Only authorized supervisor or owner can add GPS work locations."}), 403

        point_name = data.get("point_name", "").strip()
        lat = _safe_float(data.get("latitude"), 0.0)
        lng = _safe_float(data.get("longitude"), 0.0)
        radius = _safe_int(data.get("radius"), 1000)

        if not point_name or not lat or not lng:
            return jsonify({"success": False, "message": "Point Name, Latitude, and Longitude are required."}), 400

        pid = database.add_site_geo_point(site_id, point_name, lat, lng, radius)
        return jsonify({
            "success": True,
            "point_id": pid,
            "message": f"✅ GPS point '{point_name}' ({lat:.4f}, {lng:.4f} — {radius}m) added successfully!"
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/sites/points/<int:point_id>/delete", methods=["POST", "OPTIONS"])
def delete_site_geo_point_api(point_id):
    """Admin / Supervisor: delete a multi-location GPS point."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        pin = data.get("pin", "")
        point = database.get_site_geo_point(point_id)
        if not point:
            return jsonify({"success": False, "message": "GPS point not found."}), 404

        is_owner = session.get("is_owner", False) or (str(pin).strip() in ["Sandip@@12"])
        is_supervisor_of_site = (session.get("role") == "supervisor" and int(session.get("site_id", 0)) == int(point["site_id"]))
        if not (is_owner or is_supervisor_of_site):
            return jsonify({"success": False, "message": "❌ Only authorized supervisor or owner can remove GPS work locations."}), 403

        database.delete_site_geo_point(point_id)
        return jsonify({"success": True, "message": "GPS point removed successfully."})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


# ==========================================
# 1. DAILY ACTIVE WARDS (SUPERVISOR SELECTION FOR GEOFENCING)
# ==========================================
@app.route("/api/sites/<int:site_id>/active-wards", methods=["GET", "POST", "OPTIONS"])
def site_active_wards_api(site_id):
    """Supervisor / Owner: get or set today's active work wards for a site (1 KM geofence)."""
    if request.method == "OPTIONS":
        return "", 200
    ist_now = datetime.datetime.utcnow() + datetime.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")

    if request.method == "GET":
        date_str = request.args.get("date") or today
        record = database.get_daily_active_wards(site_id, date_str)
        all_points = database.get_site_geo_points(site_id)
        return jsonify({
            "success": True,
            "site_id": site_id,
            "date": date_str,
            "active_wards": record,
            "all_points": all_points
        })

    try:
        data = request.get_json(silent=True) or {}
        work_date = data.get("date") or today
        active_point_ids = str(data.get("active_point_ids", "")).strip() or "all"
        active_ward_names = str(data.get("active_ward_names", "")).strip()

        is_owner = session.get("is_owner", False) or (str(data.get("pin", "")).strip() in ["Sandip@@12"])
        is_supervisor = (session.get("role") == "supervisor" and int(session.get("site_id", 0)) == site_id)
        if not (is_owner or is_supervisor):
            return jsonify({"success": False, "message": "❌ Only authorized supervisor or owner can set active ward."}), 403

        updater = session.get("worker_name") or session.get("supervisor_name") or ("Owner" if is_owner else "Supervisor")
        database.set_daily_active_wards(site_id, work_date, active_point_ids, active_ward_names, updater)

        return jsonify({
            "success": True,
            "message": f"✅ Active work location set to '{active_ward_names or 'All Wards'}' for {work_date}! Workers within 1 KM will be marked present.",
            "active_point_ids": active_point_ids,
            "active_ward_names": active_ward_names
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


# ==========================================
# 2. DPR (DAILY PROGRESS REPORT) ROUTES & APIS
# ==========================================
@app.route("/dpr")
def dpr_dashboard():
    """Jal Jeevan Mission DPR (Daily Progress Report) Dashboard with STRICT Site Isolation."""
    import collections
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    selected_date = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    selected_ward = request.args.get("ward", "").strip()
    search_query = request.args.get("search", "").strip()
    view_mode = request.args.get("view", "sitewise")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")

    # STRICT SUPERVISOR ISOLATION:
    # If logged in as supervisor (or locked to a site), force Supervisor Mode!
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if is_supervisor_mode:
        is_owner = False
        selected_site_id = int(user_site_id)
        site_obj = database.get_site_by_id(selected_site_id)
        sites = [site_obj] if site_obj else []
        all_sites = sites  # Pass ONLY their site to template - zero leaking of other sites!
        selected_site_obj = site_obj
    else:
        is_owner = (session.get("is_owner", False) or user_role == "owner") and not user_site_id
        all_sites = database.get_all_sites()
        raw_site_id = request.args.get("site_id")
        if raw_site_id and raw_site_id.isdigit():
            selected_site_id = int(raw_site_id)
            selected_site_obj = database.get_site_by_id(selected_site_id)
            sites = [selected_site_obj] if selected_site_obj else all_sites
        else:
            selected_site_id = None
            selected_site_obj = None
            sites = all_sites

    dpr_entries = database.get_dpr_entries(
        site_id=selected_site_id,
        report_date=selected_date,
        search=search_query if search_query else None
    )

    if selected_ward:
        dpr_entries = [e for e in dpr_entries if e.get("ward_no", "").strip().lower() == selected_ward.lower()]

    stats = database.get_dpr_stats(
        report_date=selected_date,
        site_id=selected_site_id
    )

    # Group entries by site and within site by ward
    site_entries_map = collections.defaultdict(list)
    for entry in dpr_entries:
        site_entries_map[entry["site_id"]].append(entry)

    target_sites = [selected_site_obj] if (selected_site_obj and not is_supervisor_mode) else sites

    site_wise_data = []
    for s in target_sites:
        s_id = s["id"]
        entries_for_site = site_entries_map.get(s_id, [])

        ward_groups = collections.defaultdict(list)
        for e in entries_for_site:
            ward_key = (e.get("ward_no") or "").strip() or "General"
            ward_groups[ward_key].append(e)

        workmen_set = set(e.get("workmen_name", "").strip() for e in entries_for_site if e.get("workmen_name"))

        site_wise_data.append({
            "site": s,
            "entries": entries_for_site,
            "ward_groups": dict(ward_groups),
            "entry_count": len(entries_for_site),
            "ward_count": len(ward_groups),
            "workmen_count": len(workmen_set),
            "has_reported": len(entries_for_site) > 0
        })

    import json
    daily_sheets_list = database.get_daily_dpr_sheets_for_date(selected_date)
    sheet_by_site = {s["site_id"]: s for s in daily_sheets_list}

    supervisor_sheet = None
    supervisor_sheet_rows = []
    if is_supervisor_mode and selected_site_id:
        supervisor_sheet = sheet_by_site.get(selected_site_id) or database.get_daily_dpr_sheet(selected_site_id, selected_date)
        if supervisor_sheet and supervisor_sheet.get("rows_json"):
            try:
                supervisor_sheet_rows = json.loads(supervisor_sheet["rows_json"])
            except Exception:
                supervisor_sheet_rows = []

    for item in site_wise_data:
        s_id = item["site"]["id"]
        sh = sheet_by_site.get(s_id)
        item["daily_sheet"] = sh
        item["sheet_submitted"] = bool(sh)
        if sh and sh.get("rows_json"):
            try:
                item["sheet_rows"] = json.loads(sh["rows_json"])
            except Exception:
                item["sheet_rows"] = []
        else:
            item["sheet_rows"] = []
        if sh:
            item["has_reported"] = True

    reported_sites_count = sum(1 for item in site_wise_data if item["has_reported"])
    pending_sites_count = len(site_wise_data) - reported_sites_count

    return render_template(
        "dpr.html",
        sites=sites,
        all_sites=all_sites,
        dpr_entries=dpr_entries,
        site_wise_data=site_wise_data,
        supervisor_sheet=supervisor_sheet,
        supervisor_sheet_rows=supervisor_sheet_rows,
        daily_sheets_list=daily_sheets_list,
        stats=stats,
        reported_sites_count=reported_sites_count,
        pending_sites_count=pending_sites_count,
        selected_date=selected_date,
        selected_site_id=selected_site_id,
        selected_site_obj=selected_site_obj,
        selected_ward=selected_ward,
        search_query=search_query,
        view_mode=view_mode,
        is_owner=is_owner,
        is_supervisor_mode=is_supervisor_mode,
        user_site_id=user_site_id
    )


@app.route("/api/dpr", methods=["GET", "POST", "OPTIONS"])
def dpr_api():
    """API for DPR (Daily Progress Report) - Read & Create with Strict Isolation."""
    if request.method == "OPTIONS":
        return "", 200
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if request.method == "GET":
        site_id = request.args.get("site_id")
        if is_supervisor_mode:
            site_id = str(user_site_id)

        date_str = request.args.get("date") or today
        search = request.args.get("search")
        entries = database.get_dpr_entries(
            site_id=int(site_id) if site_id else None,
            report_date=date_str,
            search=search
        )
        stats = database.get_dpr_stats(
            report_date=date_str,
            site_id=int(site_id) if site_id else None
        )
        return jsonify({"success": True, "entries": entries, "stats": stats})

    # POST: Add new DPR work entry
    try:
        data = request.get_json(silent=True) or request.form

        # STRICT ISOLATION: A supervisor is HARD-LOCKED to their assigned site
        if is_supervisor_mode:
            site_id = int(user_site_id)
        else:
            site_id = int(data.get("site_id", 0) or 0)

        report_date = data.get("report_date") or data.get("date") or today

        if not site_id:
            return jsonify({"success": False, "message": "Site selection is required."}), 400

        is_owner = (session.get("is_owner", False) or user_role == "owner") and not user_site_id
        is_supervisor = (user_role == "supervisor" and int(session.get("site_id", 0)) == site_id)

        if not (is_owner or is_supervisor or is_supervisor_mode):
            return jsonify({"success": False, "message": "❌ Only authorized supervisor or owner can submit DPR."}), 403

        supervisor_name = data.get("supervisor_name") or session.get("worker_name") or session.get("supervisor_name") or "Supervisor"
        supervisor_phone = data.get("supervisor_phone") or session.get("worker_phone") or ""

        ward_no = str(data.get("ward_no", "")).strip()
        work_details = str(data.get("work_details", "")).strip()
        work_location = str(data.get("work_location", "")).strip()
        workmen_name = str(data.get("workmen_name", "")).strip()
        mobile_no = str(data.get("mobile_no", "")).strip()
        work_area = str(data.get("work_area", "")).strip()
        sub_ward_no = str(data.get("sub_ward_no", "")).strip() or ward_no
        work_activity = str(data.get("work_activity", "")).strip()
        remark = str(data.get("remark", "")).strip()

        if not ward_no:
            return jsonify({"success": False, "message": "Ward No is required."}), 400
        if not work_details:
            return jsonify({"success": False, "message": "Work Details is required."}), 400

        res = database.add_dpr_entry(
            site_id=site_id,
            report_date=report_date,
            ward_no=ward_no,
            work_details=work_details,
            work_location=work_location,
            workmen_name=workmen_name,
            mobile_no=mobile_no,
            work_area=work_area,
            sub_ward_no=sub_ward_no,
            work_activity=work_activity,
            remark=remark,
            supervisor_name=supervisor_name,
            supervisor_phone=supervisor_phone
        )
        return jsonify({"success": True, "message": "✅ DPR work entry recorded successfully!", "entry": res})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/dpr/<int:entry_id>", methods=["GET", "POST", "PUT", "DELETE"])
def dpr_entry_detail_api(entry_id):
    """Manage specific DPR entry: Get, Update, or Delete with Strict Authorization."""
    entry = database.get_dpr_entry_by_id(entry_id)
    if not entry:
        return jsonify({"success": False, "message": "DPR entry not found"}), 404

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    # STRICT ISOLATION: If supervisor, verify they own this entry
    if is_supervisor_mode:
        if not user_site_id or int(entry["site_id"]) != int(user_site_id):
            return jsonify({"success": False, "message": "❌ Unauthorized: You cannot view or modify DPR of another site."}), 403

    if request.method == "GET":
        return jsonify({"success": True, "entry": entry})

    if request.method == "DELETE":
        ok = database.delete_dpr_entry(entry_id)
        return jsonify({"success": ok, "message": "DPR entry deleted successfully" if ok else "Entry not found"})

    # POST or PUT: Update
    try:
        data = request.get_json(silent=True) or request.form
        ward_no = str(data.get("ward_no", "")).strip()
        work_details = str(data.get("work_details", "")).strip()
        work_location = str(data.get("work_location", "")).strip()
        workmen_name = str(data.get("workmen_name", "")).strip()
        mobile_no = str(data.get("mobile_no", "")).strip()
        work_area = str(data.get("work_area", "")).strip()
        sub_ward_no = str(data.get("sub_ward_no", "")).strip() or ward_no
        work_activity = str(data.get("work_activity", "")).strip()
        remark = str(data.get("remark", "")).strip()

        res = database.update_dpr_entry(
            entry_id=entry_id,
            ward_no=ward_no,
            work_details=work_details,
            work_location=work_location,
            workmen_name=workmen_name,
            mobile_no=mobile_no,
            work_area=work_area,
            sub_ward_no=sub_ward_no,
            work_activity=work_activity,
            remark=remark
        )
        return jsonify({"success": True, "message": "✅ DPR work entry updated successfully!", "entry": res})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/export/dpr-excel")
def export_dpr_excel():
    """Export DPR work register in official bilingual format matching M/S Sandip Kumar's Excel."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    selected_date = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    selected_site = request.args.get("site_id")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if is_supervisor_mode:
        selected_site = str(user_site_id)

    site_name = "All Sites"
    if selected_site and selected_site.isdigit():
        s = database.get_site_by_id(int(selected_site))
        if s:
            site_name = f"{s['code']} - {s['name']}"

    entries = database.get_dpr_entries(
        site_id=int(selected_site) if (selected_site and selected_site.isdigit()) else None,
        report_date=selected_date
    )

    buf = exporter.generate_dpr_excel(site_name, selected_date, entries)
    clean_site = site_name.replace(" ", "_").replace("/", "_")
    filename = f"DPR_{clean_site}_{selected_date}.xlsx"
    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


@app.route("/export/dpr-pdf")
def export_dpr_pdf():
    """Export DPR work register as landscape A4 PDF document."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    selected_date = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    selected_site = request.args.get("site_id")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if is_supervisor_mode:
        selected_site = str(user_site_id)

    site_name = "All Sites"
    if selected_site and selected_site.isdigit():
        s = database.get_site_by_id(int(selected_site))
        if s:
            site_name = f"{s['code']} - {s['name']}"

    entries = database.get_dpr_entries(
        site_id=int(selected_site) if (selected_site and selected_site.isdigit()) else None,
        report_date=selected_date
    )

    buf = exporter.generate_dpr_pdf(site_name, selected_date, entries)
    clean_site = site_name.replace(" ", "_").replace("/", "_")
    filename = f"DPR_{clean_site}_{selected_date}.pdf"
    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype="application/pdf"
    )


@app.route("/dpr/print")
def dpr_print_view():
    """Dedicated print-ready view for DPR Daily Progress Report."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    selected_date = request.args.get("date") or ist_now.strftime("%Y-%m-%d")
    selected_site = request.args.get("site_id")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if is_supervisor_mode:
        selected_site = str(user_site_id)

    site_obj = None
    if selected_site and selected_site.isdigit():
        site_obj = database.get_site_by_id(int(selected_site))

    entries = database.get_dpr_entries(
        site_id=int(selected_site) if (selected_site and selected_site.isdigit()) else None,
        report_date=selected_date
    )

    return render_template(
        "dpr_print.html",
        entries=entries,
        selected_date=selected_date,
        selected_site=selected_site,
        site_obj=site_obj
    )



# =====================================================================
# DAILY DPR SHEET API & PRINT/PDF EXPORT ROUTES
# =====================================================================
@app.route("/api/dpr-sheet", methods=["GET", "POST", "OPTIONS"])
def api_dpr_sheet():
    """API for the single Daily DPR Sheet per site per day."""
    if request.method == "OPTIONS":
        return "", 200

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if request.method == "GET":
        site_id = request.args.get("site_id")
        if is_supervisor_mode:
            site_id = str(user_site_id)
        
        date_str = request.args.get("date") or today
        if not site_id:
            return jsonify({"success": False, "message": "site_id is required"}), 400

        sheet = database.get_daily_dpr_sheet(int(site_id), date_str)
        import json
        rows = []
        if sheet and sheet.get("rows_json"):
            try:
                rows = json.loads(sheet["rows_json"])
            except Exception:
                rows = []

        return jsonify({"success": True, "sheet": sheet, "rows": rows})

    # POST: Save / update daily DPR sheet
    try:
        import json
        data = request.get_json(silent=True) or request.form

        if is_supervisor_mode:
            site_id = int(user_site_id)
        else:
            site_id = int(data.get("site_id", 0) or user_site_id or 0)

        if not site_id:
            return jsonify({"success": False, "message": "Site ID is required"}), 400

        site = database.get_site_by_id(site_id)
        if not site:
            return jsonify({"success": False, "message": "Invalid site"}), 404

        report_date = str(data.get("report_date") or data.get("date") or today).strip()

        supervisor_name = str(data.get("supervisor_name") or site.get("supervisor") or session.get("worker_name") or "").strip()
        supervisor_phone = str(data.get("supervisor_phone") or site.get("contact") or session.get("worker_phone") or "").strip()
        sub_supervisor_name = str(data.get("sub_supervisor_name") or "").strip()
        sub_supervisor_phone = str(data.get("sub_supervisor_phone") or "").strip()

        rows = data.get("rows") or []
        if isinstance(rows, str):
            rows_json = rows
        else:
            rows_json = json.dumps(rows, ensure_ascii=False)

        new_connection = str(data.get("new_connection") or "").strip()
        connection_repairing = str(data.get("connection_repairing") or "").strip()
        motor_starter_repair = str(data.get("motor_starter_repair") or "").strip()
        main_pipe_repairing = str(data.get("main_pipe_repairing") or "").strip()
        new_motor_starter = str(data.get("new_motor_starter") or "").strip()
        other_work = str(data.get("other_work") or "").strip()

        sheet = database.save_daily_dpr_sheet(
            site_id=site_id,
            report_date=report_date,
            supervisor_name=supervisor_name,
            supervisor_phone=supervisor_phone,
            sub_supervisor_name=sub_supervisor_name,
            sub_supervisor_phone=sub_supervisor_phone,
            rows_json=rows_json,
            new_connection=new_connection,
            connection_repairing=connection_repairing,
            motor_starter_repair=motor_starter_repair,
            main_pipe_repairing=main_pipe_repairing,
            new_motor_starter=new_motor_starter,
            other_work=other_work,
            status="submitted"
        )

        return jsonify({"success": True, "message": "✅ Daily DPR Sheet saved successfully!", "sheet": sheet})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/dpr/print-sheet")
def dpr_sheet_print_view():
    """Printable view of the single Daily DPR Sheet matching the physical photo 100%."""
    import json
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")

    selected_date = request.args.get("date") or today
    raw_site_id = request.args.get("site_id")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if is_supervisor_mode:
        site_id = int(user_site_id)
    elif raw_site_id and raw_site_id.isdigit():
        site_id = int(raw_site_id)
    else:
        site_id = 15  # Default to Darbhanga / Singhia if none specified

    sheet = database.get_daily_dpr_sheet(site_id, selected_date)
    site = database.get_site_by_id(site_id)

    if not sheet:
        sheet = {
            "site_id": site_id,
            "site_name": site["name"] if site else "Water Supply Site",
            "site_code": site["code"] if site else "SITE",
            "site_location": site.get("location", "") if site else "",
            "report_date": selected_date,
            "supervisor_name": site.get("supervisor", "") if site else "",
            "supervisor_phone": site.get("contact", "") if site else "",
            "sub_supervisor_name": "",
            "sub_supervisor_phone": "",
            "new_connection": "",
            "connection_repairing": "",
            "motor_starter_repair": "",
            "main_pipe_repairing": "",
            "new_motor_starter": "",
            "other_work": ""
        }
        rows = []
    else:
        try:
            rows = json.loads(sheet.get("rows_json") or "[]")
        except Exception:
            rows = []

    return render_template(
        "dpr_sheet_print.html",
        sheet=sheet,
        rows=rows,
        selected_date=selected_date
    )


@app.route("/export/dpr-sheet-pdf")
def export_dpr_sheet_pdf():
    """Download single Daily DPR Sheet as A4 portrait PDF."""
    import json
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    ist_now = now_utc + datetime.timedelta(hours=5, minutes=30)
    today = ist_now.strftime("%Y-%m-%d")

    selected_date = request.args.get("date") or today
    raw_site_id = request.args.get("site_id")

    user_role = session.get("role")
    user_site_id = session.get("site_id") or session.get("locked_site_id")
    is_supervisor_mode = (user_role == "supervisor") or (bool(user_site_id) and user_role != "owner")

    if is_supervisor_mode:
        site_id = int(user_site_id)
    elif raw_site_id and raw_site_id.isdigit():
        site_id = int(raw_site_id)
    else:
        site_id = 15

    sheet = database.get_daily_dpr_sheet(site_id, selected_date)
    site = database.get_site_by_id(site_id)

    if not sheet:
        sheet = {
            "site_id": site_id,
            "site_name": site["name"] if site else "Water Supply Site",
            "site_code": site["code"] if site else "SITE",
            "site_location": site.get("location", "") if site else "",
            "report_date": selected_date,
            "supervisor_name": site.get("supervisor", "") if site else "",
            "supervisor_phone": site.get("contact", "") if site else "",
            "sub_supervisor_name": "",
            "sub_supervisor_phone": "",
            "new_connection": "",
            "connection_repairing": "",
            "motor_starter_repair": "",
            "main_pipe_repairing": "",
            "new_motor_starter": "",
            "other_work": ""
        }
        rows = []
    else:
        try:
            rows = json.loads(sheet.get("rows_json") or "[]")
        except Exception:
            rows = []

    buf = exporter.generate_dpr_sheet_pdf(sheet, rows)
    site_code = sheet.get("site_code") or f"SITE_{site_id}"
    filename = f"DPR_Sheet_{site_code}_{selected_date}.pdf"

    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype="application/pdf"
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)



# ==========================================
# 10. SITE COMPLAINTS & ISSUE REPORTING
# ==========================================
@app.route("/complaints")
def complaints_view():
    user_site_id = session.get("site_id")
    user_role = session.get("role")
    is_owner_admin = (session.get("is_owner", False) or user_role == "owner") and not user_site_id

    # STRICT SITE LOCK: Anyone on a specific site (supervisors) can ONLY see their assigned site!
    if user_site_id:
        selected_site_id = int(user_site_id)
        locked_site_id = int(user_site_id)
        selected_site = database.get_site_by_id(selected_site_id)
        sites = [selected_site] if selected_site else []
    elif is_owner_admin:
        site_id_arg = request.args.get("site_id")
        selected_site_id = int(site_id_arg) if (site_id_arg and site_id_arg.isdigit()) else None
        locked_site_id = None
        sites = database.get_all_sites()
        selected_site = database.get_site_by_id(selected_site_id) if selected_site_id else None
    else:
        return redirect(url_for("login_page"))

    selected_status = request.args.get("status", "all").strip().lower()
    complaints = database.get_site_complaints(site_id=selected_site_id, status=selected_status)

    # Summary metrics (strictly for this site if supervisor)
    total_count = len(complaints)
    open_count = sum(1 for c in complaints if c.get("status") == "open")
    urgent_count = sum(1 for c in complaints if c.get("priority") == "urgent" and c.get("status") == "open")
    resolved_count = sum(1 for c in complaints if c.get("status") == "resolved")

    return render_template(
        "complaints.html",
        complaints=complaints,
        sites=sites,
        selected_site=selected_site,
        selected_site_id=selected_site_id,
        selected_status=selected_status,
        locked_site_id=locked_site_id,
        is_master_owner=is_owner_admin,
        total_count=total_count,
        open_count=open_count,
        urgent_count=urgent_count,
        resolved_count=resolved_count
    )

@app.route("/api/complaints", methods=["POST", "OPTIONS"])
def api_create_complaint():
    """Submit a new site complaint with optional photo upload."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        is_master = (session.get("is_owner", False) or 
                     session.get("role") == "owner" or 
                     session.get("worker_phone") == "9835180075")
        user_site_id = session.get("site_id")

        if request.is_json:
            data = request.get_json(silent=True) or {}
            site_id = int(data.get("site_id", 0) or user_site_id or 0)
            category = data.get("category", "General Issue")
            subject = data.get("subject", "")
            description = data.get("description", "").strip()
            priority = data.get("priority", "normal")
            supervisor_name = data.get("supervisor_name") or session.get("worker_name", "")
            supervisor_phone = data.get("supervisor_phone") or session.get("worker_phone", "")
            photo_url = data.get("photo_url", "")
        else:
            site_id = int(request.form.get("site_id", 0) or user_site_id or 0)
            category = request.form.get("category", "General Issue")
            subject = request.form.get("subject", "")
            description = request.form.get("description", "").strip()
            priority = request.form.get("priority", "normal")
            supervisor_name = request.form.get("supervisor_name") or session.get("worker_name", "")
            supervisor_phone = request.form.get("supervisor_phone") or session.get("worker_phone", "")
            photo_url = ""

            photo_file = request.files.get("photo")
            if photo_file and photo_file.filename:
                import os, uuid
                complaints_dir = os.path.join(UPLOAD_FOLDER, "complaints")
                os.makedirs(complaints_dir, exist_ok=True)
                ext = os.path.splitext(photo_file.filename)[1].lower() or ".jpg"
                filename = f"issue_{site_id}_{uuid.uuid4().hex[:8]}{ext}"
                filepath = os.path.join(complaints_dir, filename)
                photo_file.save(filepath)
                photo_url = f"/uploads/complaints/{filename}"

        # STRICT ENFORCEMENT: If session is bound to a site, force that site_id!
        if user_site_id:
            site_id = int(user_site_id)

        if not site_id:
            return jsonify({"success": False, "message": "Site चुनना अनिवार्य है।"}), 400
        if not description:
            return jsonify({"success": False, "message": "समस्या का विवरण (क्या दिक्कत है) लिखना अनिवार्य है।"}), 400

        site = database.get_site_by_id(site_id)
        site_name = site["name"] if site else f"Site-{site_id}"
        site_code = site.get("code", "") if site else ""
        if not supervisor_name:
            supervisor_name = site.get("supervisor", "") if site else "Supervisor"
        if not supervisor_phone:
            supervisor_phone = site.get("contact", "") if site else ""

        cid = database.add_site_complaint(
            site_id=site_id,
            site_name=site_name,
            supervisor_name=supervisor_name,
            supervisor_phone=supervisor_phone,
            category=category,
            description=description,
            subject=subject,
            photo_url=photo_url,
            priority=priority
        )

        return jsonify({
            "success": True,
            "message": "✅ शिकायत सफलता-पूर्वक दर्ज हो गई! ऑफिस द्वारा जल्द ही संज्ञान लिया जाएगा।",
            "complaint_id": cid
        })
    except Exception as ex:
        return jsonify({"success": False, "message": f"Error: {str(ex)}"}), 500

@app.route("/api/complaints/<int:complaint_id>/resolve", methods=["POST", "OPTIONS"])
def api_resolve_complaint(complaint_id):
    """Mark complaint as resolved with optional resolution remarks."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        data = request.get_json(silent=True) or {}
        notes = data.get("notes", "Resolved by Office / Supervisor")
        success = database.update_complaint_status(complaint_id, "resolved", resolution_notes=notes)
        if success:
            return jsonify({"success": True, "message": "✅ समस्या का समाधान (Resolved) दर्ज हो गया!"})
        return jsonify({"success": False, "message": "Complaint not found."}), 404
    except Exception as ex:
        return jsonify({"success": False, "message": str(ex)}), 500

@app.route("/api/complaints/<int:complaint_id>", methods=["DELETE", "OPTIONS"])
def api_delete_complaint(complaint_id):
    """Delete complaint entry (Owner only)."""
    if request.method == "OPTIONS":
        return "", 200
    try:
        is_master = (session.get("is_owner", False) or 
                     session.get("role") == "owner" or 
                     session.get("worker_phone") == "9835180075")
        if not is_master:
            return jsonify({"success": False, "message": "❌ Only owner can delete complaints."}), 403

        success = database.delete_complaint(complaint_id)
        if success:
            return jsonify({"success": True, "message": "Complaint removed successfully."})
        return jsonify({"success": False, "message": "Complaint not found."}), 404
    except Exception as ex:
        return jsonify({"success": False, "message": str(ex)}), 500


# ==============================================================================
# PROGRESS SUB-SECTION: BILL STATUS & CLEARANCE WORKFLOW (OWNER ONLY)
# ==============================================================================
def supervisor_bill_prep_view():
    """Renders the 3-Step Field Preparation view for site supervisor."""
    import datetime
    now = datetime.datetime.now()
    session_site_id = session.get("site_id") or session.get("worker_site_id")
    if not _is_master_owner() and session_site_id:
        user_site_id = _safe_int(session_site_id, 1)
    else:
        user_site_id = _safe_int(request.args.get("site_id") or session_site_id, 1)
    selected_month = request.args.get("month") or now.strftime("%Y-%m")
    
    site = database.get_site_by_id(user_site_id)
    if not site:
        all_sites = database.get_all_sites()
        site = all_sites[0] if all_sites else {"id": 1, "name": "Mairwa", "code": "SITE-01"}
        
    prep = database.get_site_bill_prep(site["id"], selected_month)
    
    months_list = []
    for i in range(-2, 14):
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
        months_list.append({
            "key": k,
            "label": dt.strftime("%B %Y"),
            "is_current": (k == now.strftime("%Y-%m"))
        })
        
    return render_template(
        "supervisor_bill_prep.html",
        site=site,
        selected_month=selected_month,
        months_list=months_list,
        prep=prep,
        is_owner=False,
        is_supervisor=True
    )

@app.route("/bills/prep")
def supervisor_bill_prep_route():
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    is_supervisor = (session.get("role") == "supervisor" or session.get("worker_role") == "supervisor")
    if not is_owner and not is_supervisor:
        flash("Unauthorized! Access restricted.", "error")
        return redirect(url_for("dashboard"))
    return supervisor_bill_prep_view()

@app.route("/bills")
@app.route("/progress/bills")
def bill_status_dashboard():
    """
    JJM Bill Status & Clearance Workflow Tracker.
    Accessible by Owner (full control) and Supervisor (Pre-Bill 3-step field input).
    """
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    is_supervisor = (session.get("role") == "supervisor" or session.get("worker_role") == "supervisor")
    
    if not is_owner and not is_supervisor:
        flash("Unauthorized! Access restricted to Owner and registered Supervisors.", "error")
        return redirect(url_for("dashboard"))
        
    if is_supervisor and not is_owner:
        return supervisor_bill_prep_view()
        
    step_filter = request.args.get("step")
    site_filter = request.args.get("site_id")
    sort_by = request.args.get("sort", "step_desc")
    search_q = request.args.get("q", "").strip()
    active_view = request.args.get("view", "checklist") # "checklist", "month", "fy_cleared", or "bills"
    month_filter = request.args.get("month")
    fy_filter = request.args.get("fy")
    
    sites = database.get_all_sites()
    summary = database.get_bill_clearance_summary()
    checklist = database.get_all_sites_bill_checklist(step_filter=step_filter, sort_by=sort_by, search=search_q)
    all_bills = database.get_all_site_bills(
        site_id=int(site_filter) if site_filter else None,
        step=int(step_filter) if step_filter else None,
        sort_by=sort_by,
        search=search_q
    )
    monthly_data = database.get_monthly_bills_data(selected_month=month_filter)
    fy_data = database.get_fy_cleared_bills_data(selected_fy=fy_filter)
    
    return render_template(
        "bills.html",
        sites=sites,
        summary=summary,
        checklist=checklist,
        all_bills=all_bills,
        steps=database.BILL_CLEARANCE_STEPS,
        selected_step=int(step_filter) if step_filter else None,
        selected_site_id=int(site_filter) if site_filter else None,
        selected_sort=sort_by,
        search_query=search_q,
        active_view=active_view,
        selected_month=month_filter,
        monthly_data=monthly_data,
        selected_fy=fy_filter,
        fy_data=fy_data,
        pending_amendments=database.get_pending_amendment_requests(),
        is_owner=True
    )

@app.route("/api/sites/<int:site_id>/initial-month", methods=["POST"])
def api_update_site_initial_month(site_id):
    """Update a site's Acquired / Initial Month (Owner Only)."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    initial_month = str(data.get("initial_month", "")).strip()
    if not initial_month:
        return jsonify({"success": False, "message": "initial_month is required (YYYY-MM format)"}), 400
    database.update_site_initial_month(site_id, initial_month)
    return jsonify({"success": True, "site_id": site_id, "initial_month": initial_month, "message": "Site acquired / initial month updated!"})

@app.route("/api/sites/batch-initial-month", methods=["POST"])
def api_batch_update_site_initial_month():
    """Bulk update Acquired / Initial Month for multiple sites (Owner Only)."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    all_sites_month = data.get("all_sites_month")
    if all_sites_month:
        m = str(all_sites_month).strip()
        all_sites = database.get_all_sites()
        for s in all_sites:
            database.update_site_initial_month(s["id"], m)
        database._notify_cloud_backup()
        return jsonify({"success": True, "message": f"All {len(all_sites)} sites set to {m}!"})

    updates = data.get("updates", [])
    for item in updates:
        sid = item.get("site_id")
        im = str(item.get("initial_month", "")).strip()
        if sid and im:
            database.update_site_initial_month(int(sid), im)
    return jsonify({"success": True, "message": f"Updated {len(updates)} sites successfully!"})

@app.route("/api/bills", methods=["GET", "POST"])
def api_bills_list_create():
    """API for bills: List all or Create new bill (Owner Only)."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403
        
    if request.method == "POST":
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        site_id = data.get("site_id")
        bill_no = data.get("bill_no")
        bill_type = data.get("bill_type", "RA Bill")
        bill_amount = float(data.get("bill_amount", 0.0) or 0.0)
        passed_amount = float(data.get("passed_amount", 0.0) or 0.0)
        period_from = data.get("period_from")
        period_to = data.get("period_to")
        current_step = int(data.get("current_step", 1) or 1)
        step_date = data.get("step_date")
        ref_val = data.get("ref_val")
        officer_val = data.get("officer_val")
        token_val = data.get("token_val")
        voucher_val = data.get("voucher_val")
        utr_val = data.get("utr_val")
        remarks = data.get("remarks")
        
        if not site_id or not bill_no:
            return jsonify({"success": False, "message": "Site aur Bill Number zaruri hain."}), 400
            
        new_id = database.create_site_bill(
            site_id=site_id,
            bill_no=bill_no,
            bill_type=bill_type,
            period_from=period_from,
            period_to=period_to,
            bill_amount=bill_amount,
            passed_amount=passed_amount,
            current_step=current_step,
            remarks=remarks,
            step_date=step_date,
            ref_val=ref_val,
            officer_val=officer_val,
            token_val=token_val,
            voucher_val=voucher_val,
            utr_val=utr_val
        )
        return jsonify({"success": True, "message": f"Bill {bill_no} successfully create ho gaya hai!", "bill_id": new_id})
        
    # GET
    bills = database.get_all_site_bills()
    return jsonify({"success": True, "bills": bills})

@app.route("/api/bills/<int:bill_id>", methods=["GET", "POST", "DELETE"])
def api_bill_detail_manage(bill_id):
    """API to get, update, or delete a specific bill (Owner Only)."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403
        
    if request.method == "DELETE":
        database.delete_site_bill(bill_id)
        return jsonify({"success": True, "message": "Bill successfully remove/archive kar diya gaya."})
        
    if request.method == "POST":
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        database.update_site_bill(bill_id, **data)
        return jsonify({"success": True, "message": "Bill details successfully update ho gayi hain."})
        
    # GET
    bill = database.get_site_bill_by_id(bill_id)
    if not bill:
        return jsonify({"success": False, "message": "Bill nahi mila."}), 404
    return jsonify({"success": True, "bill": bill})

@app.route("/api/bills/<int:bill_id>/advance-step", methods=["POST"])
def api_bill_advance_step(bill_id):
    """API to advance or set the step of a bill (Owner Only)."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403
        
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    next_step = _safe_int(data.get("next_step"), 1)
    step_date = data.get("step_date")
    ref_val = data.get("ref_val")
    officer_val = data.get("officer_val")
    token_val = data.get("token_val")
    voucher_val = data.get("voucher_val")
    utr_val = data.get("utr_val")
    passed_amount = data.get("passed_amount")
    remarks = data.get("remarks")
    
    success = database.advance_site_bill_step(
        bill_id=bill_id,
        next_step=next_step,
        step_date=step_date,
        ref_val=ref_val,
        officer_val=officer_val,
        token_val=token_val,
        voucher_val=voucher_val,
        utr_val=utr_val,
        passed_amount=passed_amount,
        remarks=remarks
    )
    if success:
        step_name = database.BILL_CLEARANCE_STEPS.get(next_step, {}).get("name", f"Step {next_step}")
        return jsonify({"success": True, "message": f"Bill status successfully '{step_name}' par update ho gaya hai!"})
    return jsonify({"success": False, "message": "Bill update karne me samasya aayi."}), 400


@app.route("/api/bills/prep/submit", methods=["POST"])
def api_submit_bill_prep():
    """Submit supervisor 3-step field preparation with one-time lock."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    is_supervisor = (session.get("role") == "supervisor" or session.get("worker_role") == "supervisor")
    if not is_owner and not is_supervisor:
        return jsonify({"success": False, "message": "Unauthorized"}), 403
        
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    site_id = int(data.get("site_id") or session.get("site_id") or session.get("worker_site_id") or 1)
    month_key = str(data.get("month_key") or "").strip()
    if not month_key:
        return jsonify({"success": False, "message": "Month is required"}), 400
        
    user_name = session.get("worker_name") or session.get("user_name") or "Supervisor"
    user_phone = session.get("worker_phone") or session.get("phone") or ""
    
    res = database.save_site_bill_prep(
        site_id=site_id,
        month_key=month_key,
        data=data,
        is_supervisor=(not is_owner),
        user_name=user_name,
        user_phone=user_phone
    )
    return jsonify(res)


@app.route("/api/bills/prep/<int:prep_id>/amendment/request", methods=["POST"])
def api_request_prep_amendment(prep_id):
    """Supervisor requests amendment with reason."""
    is_supervisor = (session.get("role") == "supervisor" or session.get("worker_role") == "supervisor" or session.get("is_owner"))
    if not is_supervisor:
        return jsonify({"success": False, "message": "Unauthorized"}), 403
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    reason = str(data.get("reason", "")).strip()
    if not reason:
        return jsonify({"success": False, "message": "Reason is required"}), 400
    res = database.request_bill_prep_amendment(prep_id, reason)
    return jsonify(res)


@app.route("/api/bills/prep/<int:prep_id>/amendment/approve", methods=["POST"])
def api_approve_prep_amendment(prep_id):
    """Owner approves amendment, unlocking the record for supervisor."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403
    approver = session.get("worker_name") or "Sandip Kumar"
    res = database.approve_bill_prep_amendment(prep_id, approved_by=approver)
    return jsonify(res)


@app.route("/api/bills/prep/<int:prep_id>/amendment/reject", methods=["POST"])
def api_reject_prep_amendment(prep_id):
    """Owner rejects amendment request."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    if not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Owner access required."}), 403
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    notes = str(data.get("notes", "")).strip()
    rejector = session.get("worker_name") or "Sandip Kumar"
    res = database.reject_bill_prep_amendment(prep_id, notes=notes, rejected_by=rejector)
    return jsonify(res)


@app.route("/api/bills/prep/<int:site_id>/<month_key>", methods=["GET"])
def api_get_bill_prep_data(site_id, month_key):
    """Get preparation details for site and month."""
    is_owner = (session.get("is_owner", False) or session.get("role") == "owner" or session.get("worker_phone") == "9835180075")
    is_supervisor = (session.get("role") == "supervisor" or session.get("worker_role") == "supervisor")
    if not is_owner and not is_supervisor:
        return jsonify({"success": False, "message": "Unauthorized"}), 403
    prep = database.get_site_bill_prep(site_id, month_key)
    return jsonify({"success": True, "prep": prep})


# ========================================================
# DATA SHARING / DOCUMENTS EXCHANGE ROUTES
# ========================================================

SHARED_DOCS_DIR = os.path.join(os.path.dirname(__file__), "uploads", "shared_docs")
os.makedirs(SHARED_DOCS_DIR, exist_ok=True)

ALLOWED_DOC_EXTENSIONS = {
    # PDF
    "pdf",
    # Images
    "png", "jpg", "jpeg", "webp", "gif", "heic",
    # Excel / CSV
    "xls", "xlsx", "csv",
    # Word
    "doc", "docx",
    # Documents / Presentations / Archives
    "txt", "rtf", "ppt", "pptx", "zip"
}

def _get_file_type_category(ext):
    ext = ext.lower().lstrip(".")
    if ext == "pdf":
        return "pdf"
    elif ext in ["xls", "xlsx", "csv"]:
        return "excel"
    elif ext in ["doc", "docx"]:
        return "word"
    elif ext in ["png", "jpg", "jpeg", "webp", "gif", "heic"]:
        return "image"
    else:
        return "document"

def _format_file_size(size_bytes):
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{round(size_bytes / 1024, 1)} KB"
    else:
        return f"{round(size_bytes / (1024 * 1024), 2)} MB"

@app.route("/data-sharing")
@app.route("/shared-docs")
def data_sharing_dashboard():
    """Data Sharing & Document Exchange Hub for Supervisors, Staff & Owner."""
    role = session.get("role")
    is_owner = (session.get("is_owner", False) or role == "owner" or session.get("worker_phone") == "9835180075")
    
    # Require login
    if not role and not is_owner:
        flash("Please log in to access the Data Sharing portal.", "error")
        return redirect(url_for("login_page"))
        
    site_filter = request.args.get("site_id")
    type_filter = request.args.get("type", "all")
    cat_filter = request.args.get("cat", "all")
    scope_filter = request.args.get("scope", "all")
    search_q = request.args.get("q", "").strip()
    
    user_site_id = session.get("site_id")
    
    documents = database.get_shared_documents(
        site_id=site_filter,
        file_type=type_filter,
        category=cat_filter,
        search=search_q,
        share_scope=scope_filter,
        is_owner=is_owner,
        user_site_id=user_site_id
    )
    
    stats = database.get_shared_docs_stats(is_owner=is_owner, user_site_id=user_site_id)
    sites = database.get_all_sites()
    
    categories = [
        "Estimate / BOQ",
        "Measurement Sheet (MB)",
        "Challan / Bill Copy",
        "Site Photo / GPS Proof",
        "Official Order / Letter",
        "Drawing / Layout",
        "General Document"
    ]
    
    current_user_name = session.get("worker_name") or ("Sandip Kumar (Owner)" if is_owner else "Staff Member")
    current_user_role = session.get("worker_role") or ("Owner" if is_owner else "Supervisor")
    
    return render_template(
        "data_sharing.html",
        documents=documents,
        stats=stats,
        sites=sites,
        categories=categories,
        selected_site_id=int(site_filter) if site_filter and str(site_filter).isdigit() else None,
        selected_type=type_filter,
        selected_cat=cat_filter,
        selected_scope=scope_filter,
        search_q=search_q,
        is_owner=is_owner,
        current_user_name=current_user_name,
        current_user_role=current_user_role,
        user_site_id=user_site_id
    )

@app.route("/api/shared-docs/upload", methods=["POST"])
def api_upload_shared_doc():
    """Uploads a new document with share scope (office, all_sites, site)."""
    role = session.get("role")
    is_owner = (session.get("is_owner", False) or role == "owner" or session.get("worker_phone") == "9835180075")
    if not role and not is_owner:
        return jsonify({"success": False, "message": "Unauthorized! Please log in."}), 403
        
    if "file" not in request.files:
        return jsonify({"success": False, "message": "No file was selected for upload."}), 400
        
    file = request.files["file"]
    if not file or not file.filename:
        return jsonify({"success": False, "message": "Selected file is empty."}), 400
        
    orig_filename = file.filename
    ext = os.path.splitext(orig_filename)[1].lower().lstrip(".")
    if ext not in ALLOWED_DOC_EXTENSIONS:
        return jsonify({
            "success": False,
            "message": f"File type .{ext} is not supported. Please upload PDF, Excel, Word, Images, or Documents."
        }), 400
        
    # Generate unique secure filename
    import uuid, datetime
    now_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    clean_name = re.sub(r'[^a-zA-Z0-9_.-]', '_', orig_filename)
    unique_filename = f"{now_str}_{uuid.uuid4().hex[:8]}_{clean_name}"
    save_path = os.path.join(SHARED_DOCS_DIR, unique_filename)
    
    file.save(save_path)
    file_size_bytes = os.path.getsize(save_path)
    file_size_formatted = _format_file_size(file_size_bytes)
    file_type = _get_file_type_category(ext)
    
    # Metadata
    title = request.form.get("title", "").strip()
    if not title:
        title = os.path.splitext(orig_filename)[0].replace("_", " ").title()
        
    category = request.form.get("category", "General Document").strip()
    site_id = request.form.get("site_id")
    notes = request.form.get("notes", "").strip()
    
    # Share Scope: office (Default), all_sites, site
    share_scope = request.form.get("share_scope", "office").strip().lower()
    if share_scope not in ["office", "all_sites", "site"]:
        share_scope = "office"
    
    # Uploader Identity
    uploader_name = request.form.get("uploader_name", "").strip()
    if not uploader_name:
        uploader_name = session.get("worker_name") or ("Sandip Kumar" if is_owner else "Supervisor")
        
    uploader_role = session.get("worker_role") or ("Owner" if is_owner else "Supervisor")
    uploader_phone = session.get("worker_phone")
    uploader_id = session.get("worker_id")
    
    doc_id = database.add_shared_document(
        title=title,
        category=category,
        site_id=int(site_id) if site_id and str(site_id).isdigit() and share_scope == "site" else (int(site_id) if site_id and str(site_id).isdigit() else None),
        filename=unique_filename,
        original_filename=orig_filename,
        file_type=file_type,
        file_extension=f".{ext}",
        file_size_bytes=file_size_bytes,
        file_size_formatted=file_size_formatted,
        uploader_name=uploader_name,
        uploader_role=uploader_role,
        uploader_phone=uploader_phone,
        uploader_id=uploader_id,
        notes=notes,
        share_scope=share_scope
    )
    
    scope_labels = {
        "office": "Office Only (सिर्फ ऑफिस)",
        "all_sites": "All Sites (सभी साइट्स)",
        "site": "Specific Site (चयनित साइट)"
    }
    return jsonify({
        "success": True,
        "message": f"Document '{title}' successfully saved [{scope_labels.get(share_scope, 'Office')}] by {uploader_name}!",
        "doc_id": doc_id
    })

@app.route("/shared-docs/download/<int:doc_id>")
def download_shared_doc(doc_id):
    """Downloads a shared document with permission enforcement."""
    role = session.get("role")
    is_owner = (session.get("is_owner", False) or role == "owner" or session.get("worker_phone") == "9835180075")
    user_site_id = session.get("site_id")
    user_phone = session.get("worker_phone")
    user_name = session.get("worker_name")

    doc = database.get_shared_document_by_id(doc_id)
    if not doc:
        flash("Document not found.", "error")
        return redirect(url_for("data_sharing_dashboard"))

    # Permission verification
    share_scope = doc.get("share_scope", "office")
    is_uploader = (user_name and doc.get("uploader_name") and user_name.lower() == doc["uploader_name"].lower()) or                   (user_phone and doc.get("uploader_phone") and user_phone == doc["uploader_phone"])

    if not is_owner and not is_uploader:
        if share_scope == "office":
            flash("❌ Access Denied: This document is marked 'Office Only' and cannot be accessed by supervisors.", "error")
            return redirect(url_for("data_sharing_dashboard"))
        elif share_scope == "site":
            if not user_site_id or int(user_site_id) != doc.get("site_id"):
                flash("❌ Access Denied: This document is restricted to its specific site.", "error")
                return redirect(url_for("data_sharing_dashboard"))
          
    file_path = os.path.join(SHARED_DOCS_DIR, doc["filename"])
    if not os.path.exists(file_path):
        flash("File not found on storage disk.", "error")
        return redirect(url_for("data_sharing_dashboard"))
        
    database.increment_doc_download_count(doc_id)
    return send_file(
        file_path,
        as_attachment=True,
        download_name=doc["original_filename"]
    )

@app.route("/shared-docs/view/<int:doc_id>")
def view_shared_doc(doc_id):
    """View PDF or Image directly in browser with permission enforcement."""
    role = session.get("role")
    is_owner = (session.get("is_owner", False) or role == "owner" or session.get("worker_phone") == "9835180075")
    user_site_id = session.get("site_id")
    user_phone = session.get("worker_phone")
    user_name = session.get("worker_name")

    doc = database.get_shared_document_by_id(doc_id)
    if not doc:
        flash("Document not found.", "error")
        return redirect(url_for("data_sharing_dashboard"))

    # Permission verification
    share_scope = doc.get("share_scope", "office")
    is_uploader = (user_name and doc.get("uploader_name") and user_name.lower() == doc["uploader_name"].lower()) or                   (user_phone and doc.get("uploader_phone") and user_phone == doc["uploader_phone"])

    if not is_owner and not is_uploader:
        if share_scope == "office":
            flash("❌ Access Denied: This document is marked 'Office Only' and cannot be viewed by supervisors.", "error")
            return redirect(url_for("data_sharing_dashboard"))
        elif share_scope == "site":
            if not user_site_id or int(user_site_id) != doc.get("site_id"):
                flash("❌ Access Denied: This document is restricted to its specific site.", "error")
                return redirect(url_for("data_sharing_dashboard"))
          
    file_path = os.path.join(SHARED_DOCS_DIR, doc["filename"])
    if not os.path.exists(file_path):
        flash("File not found on storage disk.", "error")
        return redirect(url_for("data_sharing_dashboard"))
        
    database.increment_doc_download_count(doc_id)
    return send_file(file_path, as_attachment=False)

@app.route("/api/shared-docs/delete/<int:doc_id>", methods=["POST"])
def api_delete_shared_doc(doc_id):
    """Delete a shared document (Uploader or Owner only)."""
    role = session.get("role")
    is_owner = (session.get("is_owner", False) or role == "owner" or session.get("worker_phone") == "9835180075")
    
    doc = database.get_shared_document_by_id(doc_id)
    if not doc:
        return jsonify({"success": False, "message": "Document not found."}), 404
        
    user_name = session.get("worker_name", "")
    user_phone = session.get("worker_phone", "")
    can_delete = (is_owner or 
                  (user_name and user_name.lower() == doc["uploader_name"].lower()) or
                  (user_phone and doc.get("uploader_phone") and user_phone == doc["uploader_phone"]))
                  
    if not can_delete:
        return jsonify({"success": False, "message": "Permission denied! Only the uploader or Owner can delete this document."}), 403
        
    file_path = os.path.join(SHARED_DOCS_DIR, doc["filename"])
    if os.path.exists(file_path):
        try:
            os.remove(file_path)
        except Exception:
            pass
            
    database.delete_shared_document(doc_id)
    return jsonify({"success": True, "message": "Document deleted successfully."})

def handle_500_error(e):
    import traceback
    err_trace = traceback.format_exc()
    print("="*60, file=sys.stderr)
    print(f"CRITICAL 500 SERVER ERROR on {request.path}:", file=sys.stderr)
    print(err_trace, file=sys.stderr)
    print("="*60, file=sys.stderr)
    return render_template("500.html", error=str(e)), 500

@app.errorhandler(404)
def handle_404_error(e):
    if request.path.startswith("/api/") or request.path.startswith("/static/") or request.path.startswith("/uploads/"):
        return jsonify({"error": "Resource not found", "path": request.path}), 404
    return redirect(url_for("home_index"))

