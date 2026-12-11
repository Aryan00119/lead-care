import os
import io
import re
import json
import csv
import sqlite3
import shutil
import requests
from datetime import datetime
from flask import Flask, request, jsonify, send_file, send_from_directory, g
from flask_cors import CORS
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

import sys
import threading
import time
from functools import wraps
import secrets
import hmac
import hashlib
import base64

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(BASE_DIR, 'backend')
STATIC_DIR = os.path.join(BASE_DIR, 'static')

if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from database import (
    get_db, init_db, sync_from_supabase, sync_from_google_sheet, clear_all_leads_data, normalize_stage, is_call_done,
    hash_password, verify_password, save_credentials_to_gsheet, save_credentials_to_supabase, delete_user_from_supabase,
    clean_phone_number, get_supabase_conn,
    save_lead_to_supabase, save_batch_leads_to_supabase, save_edit_to_supabase, save_batch_edits_to_supabase,
    save_notification_to_supabase, save_sales_person_to_supabase, save_import_history_to_supabase, undo_import,
    normalize_date_str, IST, get_ist_now, get_ist_iso, is_valid_sales_person_name,
    DB_PATH, DEFAULT_GSHEET_URL, DEFAULT_WEBHOOK_URL, CSV_PATH, IS_SERVERLESS
)

norm_date = normalize_date_str


app = Flask(__name__, static_folder=STATIC_DIR, static_url_path='')
CORS(app)

@app.after_request
def add_security_headers(resp):
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    resp.headers.setdefault('Permissions-Policy', 'geolocation=(), microphone=(), camera=()')
    return resp

# Ensure DB is ready
try:
    init_db()
except Exception as e:
    print("Database init warning:", e)

@app.route('/')
def index():
    resp = send_from_directory(app.static_folder, 'index.html')
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp

@app.route('/grid-import')
def grid_import_page():
    resp = send_from_directory(app.static_folder, 'grid_import.html')
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp

@app.route('/analysis')
@app.route('/analytics')
def analysis_page():
    resp = send_from_directory(app.static_folder, 'analysis.html')
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp

last_auto_sync_ts = 0

def trigger_background_sync_if_needed():
    return  # Standalone mode: External background sync disabled
def _disabled_trigger_background_sync():
    global last_auto_sync_ts
    if os.environ.get('VERCEL') or os.environ.get('AWS_LAMBDA_FUNCTION_NAME'):
        return
    now = time.time()
    # Auto-sync every 300 seconds (5 mins) in background from Cloud Database
    if now - last_auto_sync_ts > 300:
        last_auto_sync_ts = now
        t = threading.Thread(target=sync_from_supabase, daemon=True)
        t.start()

@app.before_request
def auto_sync_on_request():
    trigger_background_sync_if_needed()

# -----------------------------------------------------------------------------
# Security & Authentication Helpers
# -----------------------------------------------------------------------------
class CurrentUser(dict):
    @property
    def email(self):
        return self.get('email', '')
    @property
    def role(self):
        return self.get('role', 'Sales Person')
    @property
    def sales_person_name(self):
        return self.get('sales_person_name') or self.get('name') or ''
    @property
    def name(self):
        return self.get('name') or self.get('sales_person_name') or (self.email.split('@')[0] if self.email else '')
    @property
    def is_super_admin(self):
        return (self.role or '').strip().lower() in ('super admin', 'supar admin', 'super_admin')
    @property
    def is_admin(self):
        return (self.role or '').strip().lower() in ('admin', 'super admin', 'supar admin', 'super_admin')
    def __str__(self):
        return self.email

_session_cache = {}
_session_cache_lock = threading.Lock()
_SESSION_CACHE_MAX = 2000

AUTH_SECRET = os.environ.get('TIDA_AUTH_SECRET', 'tida-lead-manager-secure-crm-secret-2026')

def create_signed_token(email: str, expires_in_days: int = 30) -> str:
    now_ts = int(time.time())
    exp_ts = now_ts + (expires_in_days * 86400)
    payload_str = f"{email.strip().lower()}|{now_ts}|{exp_ts}|{secrets.token_hex(8)}"
    payload_b64 = base64.urlsafe_b64encode(payload_str.encode('utf-8')).decode('utf-8')
    sig = hmac.new(AUTH_SECRET.encode('utf-8'), payload_b64.encode('utf-8'), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"

def verify_signed_token(token: str):
    if not token or '.' not in token:
        return None
    try:
        payload_b64, sig = token.split('.', 1)
        expected_sig = hmac.new(AUTH_SECRET.encode('utf-8'), payload_b64.encode('utf-8'), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        payload_str = base64.urlsafe_b64decode(payload_b64.encode('utf-8')).decode('utf-8')
        parts = payload_str.split('|')
        if len(parts) < 3:
            return None
        email, created_ts, exp_ts = parts[0], int(parts[1]), int(parts[2])
        if time.time() > exp_ts:
            return None
        return email
    except Exception:
        return None

def get_session_user(token):
    if not token:
        return None
    now_ts = time.time()
    with _session_cache_lock:
        cached = _session_cache.get(token)
        if cached and (now_ts - cached['ts'] < 60):
            return cached['user']

    # 1. Stateless HMAC Signed Token Check (Resilient to restarts, worker recycles & multithreading)
    signed_email = verify_signed_token(token)
    if signed_email:
        conn = None
        try:
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id, email, role, name, sales_person_name, is_active, organisation
                FROM users
                WHERE LOWER(email) = ?
            ''', (signed_email.lower(),))
            row = cursor.fetchone()
            if row:
                if row['is_active'] == 0:
                    with _session_cache_lock:
                        _session_cache.pop(token, None)
                    return None
                user = CurrentUser(dict(row))
                with _session_cache_lock:
                    if len(_session_cache) >= _SESSION_CACHE_MAX:
                        expired_keys = [k for k, v in _session_cache.items() if now_ts - v['ts'] >= 60]
                        for k in expired_keys:
                            _session_cache.pop(k, None)
                        if len(_session_cache) >= _SESSION_CACHE_MAX:
                            _session_cache.clear()
                    _session_cache[token] = {'user': user, 'ts': now_ts}
                return user
        except Exception as e:
            print("Signed token lookup error:", e)
        finally:
            if conn:
                conn.close()

    # 2. Database Sessions Table Fallback (for older session tokens)
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT u.id, u.email, u.role, u.name, u.sales_person_name, u.is_active, s.expires_at
            FROM sessions s
            JOIN users u ON LOWER(u.email) = LOWER(s.user_email)
            WHERE s.token = ?
        ''', (token,))
        row = cursor.fetchone()
        if not row:
            with _session_cache_lock:
                _session_cache.pop(token, None)
            return None
        try:
            exp = datetime.fromisoformat(row['expires_at'])
            if datetime.now() > exp:
                with _session_cache_lock:
                    _session_cache.pop(token, None)
                return None
        except Exception:
            pass
        if row['is_active'] == 0:
            with _session_cache_lock:
                _session_cache.pop(token, None)
            return None
        user = CurrentUser(dict(row))
        with _session_cache_lock:
            _session_cache[token] = {'user': user, 'ts': now_ts}
        return user
    except Exception:
        return None
    finally:
        if conn:
            conn.close()

def require_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get('Authorization', '')
        token = ''
        if auth_header.startswith('Bearer '):
            token = auth_header[7:].strip()
        if not token:
            token = request.cookies.get('tida_auth_token', '').strip()
        if not token:
            token = request.args.get('auth_token', '').strip()

        user = get_session_user(token)
        if not user:
            return jsonify({"error": "Unauthorized. Please log in.", "authenticated": False}), 401
        request.current_user = user
        return f(*args, **kwargs)
    return decorated

def require_admin(f):
    @wraps(f)
    @require_auth
    def decorated(*args, **kwargs):
        user = getattr(request, 'current_user', None)
        if not user or not user.is_admin:
            return jsonify({"error": "Admin access required", "forbidden": True}), 403
        return f(*args, **kwargs)
    return decorated

@app.route('/api/auth/login', methods=['POST'])
def api_login():
    data = request.json or {}
    email = data.get('email', '').strip().lower()
    password = data.get('password', '').strip()

    if not email or not password:
        return jsonify({"success": False, "error": "Email and password are required"}), 400

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT id, email, password_hash, role, name, sales_person_name, is_active, organisation FROM users WHERE LOWER(email) = ?', (email,))
    user_row = cursor.fetchone()

    is_valid = False
    role = 'Sales Person'
    user_dict = None

    if user_row:
        if user_row['is_active'] == 0:
            conn.close()
            return jsonify({"success": False, "error": "This account has been blocked or deactivated. Please contact Super Admin."}), 403
        if verify_password(password, user_row['password_hash']):
            is_valid = True
            role = user_row['role'] or 'Sales Person'
            user_dict = dict(user_row)
    elif email == 'info@gmail.com' and password == 'Krishan@108':
        pwd_hash = hash_password(password)
        cursor.execute('''
            INSERT OR REPLACE INTO users (id, email, password_hash, role, name, sales_person_name, is_active, plain_password, created_by, organisation, created_at)
            VALUES ((SELECT id FROM users WHERE LOWER(email) = ?), ?, ?, 'Admin', 'Administrator', 'All', 1, ?, 'system', 'Lead Care', ?)
        ''', (email, email, pwd_hash, password, datetime.now().isoformat()))
        conn.commit()
        cursor.execute('SELECT id, email, password_hash, role, name, sales_person_name, is_active, organisation FROM users WHERE LOWER(email) = ?', (email,))
        user_row = cursor.fetchone()
        user_dict = dict(user_row)
        is_valid = True
        role = 'Admin'
    elif email == 'aryan@gmail.com' and password == '12345':
        pwd_hash = hash_password(password)
        cursor.execute('''
            INSERT OR REPLACE INTO users (id, email, password_hash, role, name, sales_person_name, is_active, plain_password, created_by, created_at)
            VALUES ((SELECT id FROM users WHERE LOWER(email) = ?), ?, ?, 'Super Admin', 'Aryan (Super Admin)', 'All', 1, ?, 'system', ?)
        ''', (email, email, pwd_hash, password, datetime.now().isoformat()))
        conn.commit()
        cursor.execute('SELECT id, email, password_hash, role, name, sales_person_name, is_active, organisation FROM users WHERE LOWER(email) = ?', (email,))
        user_row = cursor.fetchone()
        user_dict = dict(user_row)
        is_valid = True
        role = 'Super Admin'

    if not is_valid:
        conn.close()
        return jsonify({"success": False, "error": "Invalid email or password"}), 401

    from datetime import timedelta
    token = create_signed_token(email, expires_in_days=30)
    now_dt = datetime.now()
    exp_dt = now_dt + timedelta(days=30)

    try:
        cursor.execute('INSERT INTO sessions (token, user_email, created_at, expires_at) VALUES (?, ?, ?, ?)',
                       (token, email, now_dt.isoformat(), exp_dt.isoformat()))
        conn.commit()
    except Exception:
        pass
    conn.close()

    # Sync to Google Sheet / Supabase credentials in background
    threading.Thread(
        target=save_credentials_to_supabase,
        args=(email, password, role, user_dict.get('name', ''), user_dict.get('sales_person_name', ''), 1),
        daemon=True
    ).start()

    is_sa = (role or '').strip().lower() in ('super admin', 'supar admin', 'super_admin')
    resp = jsonify({
        "success": True,
        "token": token,
        "user": {
            "id": user_dict.get('id'),
            "email": email,
            "role": role,
            "is_super_admin": is_sa,
            "organisation": user_dict.get('organisation') or 'Lead Care',
            "name": user_dict.get('name') or user_dict.get('sales_person_name') or email.split('@')[0],
            "sales_person_name": user_dict.get('sales_person_name') or user_dict.get('name') or ''
        }
    })
    resp.set_cookie('tida_auth_token', token, max_age=86400 * 30, httponly=True, samesite='Lax')
    return resp

@app.route('/api/auth/me', methods=['GET'])
@require_auth
def api_me():
    user = request.current_user
    return jsonify({
        "authenticated": True,
        "user": {
            "id": user.get('id'),
            "email": user.email,
            "role": user.role,
            "is_super_admin": user.is_super_admin,
            "organisation": user.get('organisation') or 'Lead Care',
            "name": user.name,
            "sales_person_name": user.sales_person_name
        }
    })

@app.route('/api/auth/logout', methods=['POST'])
def api_logout():
    auth_header = request.headers.get('Authorization', '')
    token = ''
    if auth_header.startswith('Bearer '):
        token = auth_header[7:].strip()
    if not token:
        token = request.cookies.get('tida_auth_token', '').strip()

    if token:
        _session_cache.pop(token, None)
        try:
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute('DELETE FROM sessions WHERE token = ?', (token,))
            conn.commit()
            conn.close()
        except Exception:
            pass

    resp = jsonify({"success": True, "message": "Logged out successfully"})
    resp.delete_cookie('tida_auth_token')
    return resp

# -----------------------------------------------------------------------------
# User Management & Role-Based Access Control (Admin Only)
# -----------------------------------------------------------------------------
def _evict_user_sessions(target_email: str):
    target_email = (target_email or '').strip().lower()
    if not target_email:
        return
    with _session_cache_lock:
        to_remove = [k for k, v in _session_cache.items() if (v.get('user') and v['user'].email.lower() == target_email)]
        for k in to_remove:
            _session_cache.pop(k, None)

@app.route('/api/organisations', methods=['GET'])
@require_auth
def list_organisations():
    actor = request.current_user
    if not actor.is_super_admin:
        org = (actor.get('organisation') or 'Lead Care').strip()
        return jsonify([org] if org else [])
    conn = get_db()
    try:
        cursor = conn.cursor()
        orgs = set()
        for row in cursor.execute("SELECT DISTINCT TRIM(organisation) as org FROM users WHERE organisation IS NOT NULL AND TRIM(organisation) != ''"):
            orgs.add(row['org'])
        for row in cursor.execute("SELECT DISTINCT TRIM(organisation) as org FROM leads WHERE organisation IS NOT NULL AND TRIM(organisation) != ''"):
            orgs.add(row['org'])
        return jsonify(sorted(orgs, key=lambda s: s.lower()))
    finally:
        conn.close()

@app.route('/api/users', methods=['GET'])
@require_admin
def list_users():
    actor = request.current_user
    conn = get_db()
    cursor = conn.cursor()
    if actor.is_super_admin:
        cursor.execute('''
            SELECT id, email, role, name, sales_person_name, is_active, plain_password, created_by, organisation, created_at 
            FROM users 
            ORDER BY CASE 
                WHEN LOWER(role) IN ('super admin', 'supar admin', 'super_admin') THEN 0
                WHEN LOWER(role) = 'admin' THEN 1 
                ELSE 2 END, id ASC
        ''')
    else:
        actor_org = (actor.get('organisation') or 'Lead Care').strip().lower()
        cursor.execute('''
            SELECT id, email, role, name, sales_person_name, is_active, created_by, organisation, created_at 
            FROM users 
            WHERE LOWER(role) NOT IN ('super admin', 'supar admin', 'super_admin')
              AND LOWER(COALESCE(NULLIF(TRIM(organisation), ''), 'Lead Care')) = ?
            ORDER BY CASE WHEN LOWER(role) = 'admin' THEN 0 ELSE 1 END, id ASC
        ''', (actor_org,))
    users = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return jsonify(users)

@app.route('/api/users', methods=['POST'])
@require_admin
def create_user():
    actor = request.current_user
    data = request.json or {}
    email = data.get('email', '').strip().lower()
    password = data.get('password', '').strip()
    name = data.get('name', '').strip()
    sales_person_name = data.get('sales_person_name', '').strip()
    organisation = data.get('organisation', '').strip()
    if not actor.is_super_admin:
        organisation = (actor.get('organisation') or 'Lead Care').strip()
    elif not organisation:
        organisation = 'Lead Care'
    raw_role = data.get('role', 'Sales Person').strip()

    if raw_role.lower() in ('super admin', 'supar admin', 'super_admin'):
        return jsonify({"error": "Cannot create another Super Admin account"}), 403

    if raw_role.lower() == 'team':
        role = 'Sales Person'
    elif raw_role in ['Admin', 'Sales Person']:
        role = raw_role
    else:
        role = 'Sales Person'

    if role == 'Admin' and not actor.is_super_admin:
        return jsonify({"error": "Only Super Admin can create Admin accounts. Admins can only create Team accounts."}), 403

    if not email:
        return jsonify({"error": "Email is required"}), 400
    if not password or len(password) < 4:
        return jsonify({"error": "Password is required and must be at least 4 characters"}), 400
    if role == 'Sales Person' and not sales_person_name:
        sales_person_name = name or email.split('@')[0]
    if role == 'Admin' and not sales_person_name:
        sales_person_name = 'All'

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT id FROM users WHERE LOWER(email) = ?', (email,))
    if cursor.fetchone():
        conn.close()
        return jsonify({"error": f"A user with email '{email}' already exists"}), 409

    # If new sales person name is provided, auto-register in sales_persons table!
    if sales_person_name and sales_person_name.lower() != 'all':
        now_iso = datetime.now().isoformat()
        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sales_person_name, now_iso))
        try:
            save_sales_person_to_supabase(sales_person_name)
        except Exception:
            pass

    pwd_hash = hash_password(password)
    now_iso = datetime.now().isoformat()
    created_by = actor.email
    cursor.execute('''
        INSERT INTO users (email, password_hash, role, name, sales_person_name, is_active, plain_password, created_by, organisation, created_at)
        VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
    ''', (email, pwd_hash, role, name or sales_person_name, sales_person_name, password, created_by, organisation, now_iso))
    user_id = cursor.lastrowid
    conn.commit()
    conn.close()

    # Sync to Cloud Database (Supabase) in background
    threading.Thread(
        target=save_credentials_to_supabase,
        args=(email, password, role, name or sales_person_name, sales_person_name, 1),
        daemon=True
    ).start()

    user_payload = {
        "id": user_id,
        "email": email,
        "role": role,
        "name": name or sales_person_name,
        "sales_person_name": sales_person_name,
        "organisation": organisation,
        "is_active": 1,
        "created_by": created_by,
        "created_at": now_iso
    }
    if actor.is_super_admin:
        user_payload["plain_password"] = password

    return jsonify({
        "success": True,
        "message": f"User account created for {email} ({role})",
        "user": user_payload
    }), 201

@app.route('/api/users/<int:user_id>', methods=['PUT'])
@require_admin
def update_user(user_id):
    actor = request.current_user
    data = request.json or {}
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM users WHERE id = ?', (user_id,))
    target_user = cursor.fetchone()
    if not target_user:
        conn.close()
        return jsonify({"error": "User not found"}), 404

    target_email = target_user['email'].lower()
    target_role = (target_user['role'] or 'Sales Person').strip()
    is_target_super_admin = target_role.lower() in ('super admin', 'supar admin', 'super_admin') or target_email == 'aryan@gmail.com'
    is_main_admin = (target_email == 'info@gmail.com')

    if is_target_super_admin and not actor.is_super_admin:
        conn.close()
        return jsonify({"error": "Cannot modify Super Admin account"}), 403

    if target_role.lower() == 'admin' and not actor.is_super_admin:
        conn.close()
        return jsonify({"error": "Only Super Admin can modify or block Admin accounts"}), 403

    name = data.get('name', target_user['name'] or '').strip()
    sales_person_name = data.get('sales_person_name', target_user['sales_person_name'] or '').strip()
    role = data.get('role', target_role).strip()
    if role.lower() == 'team':
        role = 'Sales Person'

    if is_target_super_admin:
        role = 'Super Admin'
        is_active = 1  # Super Admin cannot be blocked/deactivated
    elif is_main_admin and not actor.is_super_admin:
        role = 'Admin'
        is_active = 1
    else:
        if role.lower() in ('super admin', 'supar admin', 'super_admin'):
            conn.close()
            return jsonify({"error": "Cannot promote user to Super Admin"}), 403
        if role == 'Admin' and not actor.is_super_admin:
            conn.close()
            return jsonify({"error": "Only Super Admin can assign Admin role"}), 403
        is_active = int(data.get('is_active', target_user['is_active']))

    password = data.get('password', '').strip()
    if password:
        if len(password) < 4:
            conn.close()
            return jsonify({"error": "Password must be at least 4 characters"}), 400
        pwd_hash = hash_password(password)
        cursor.execute('''
            UPDATE users 
            SET name = ?, sales_person_name = ?, role = ?, is_active = ?, password_hash = ?, plain_password = ?
            WHERE id = ?
        ''', (name, sales_person_name, role, is_active, pwd_hash, password, user_id))
    else:
        cursor.execute('''
            UPDATE users 
            SET name = ?, sales_person_name = ?, role = ?, is_active = ?
            WHERE id = ?
        ''', (name, sales_person_name, role, is_active, user_id))

    if is_active == 0:
        cursor.execute('DELETE FROM sessions WHERE LOWER(user_email) = ?', (target_email,))

    # Also register sales person name if new
    if sales_person_name and sales_person_name.lower() != 'all':
        now_iso = datetime.now().isoformat()
        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sales_person_name, now_iso))
        try:
            save_sales_person_to_supabase(sales_person_name)
        except Exception:
            pass

    conn.commit()
    conn.close()

    if is_active == 0:
        _evict_user_sessions(target_email)

    # Sync update to Supabase
    if password:
        threading.Thread(
            target=save_credentials_to_supabase,
            args=(target_email, password, role, name, sales_person_name, is_active),
            daemon=True
        ).start()

    return jsonify({"success": True, "message": "User updated successfully"})

@app.route('/api/users/<int:user_id>', methods=['DELETE'])
@require_admin
def delete_user(user_id):
    actor = request.current_user
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM users WHERE id = ?', (user_id,))
    target_user = cursor.fetchone()
    if not target_user:
        conn.close()
        return jsonify({"error": "User not found"}), 404

    target_email = target_user['email'].lower()
    target_role = (target_user['role'] or 'Sales Person').strip()
    if target_email == 'aryan@gmail.com' or target_role.lower() in ('super admin', 'supar admin', 'super_admin'):
        conn.close()
        return jsonify({"error": "Cannot delete Super Admin account"}), 403

    if target_role.lower() == 'admin' and not actor.is_super_admin:
        conn.close()
        return jsonify({"error": "Only Super Admin can delete Admin accounts"}), 403

    if target_email == 'info@gmail.com' and not actor.is_super_admin:
        conn.close()
        return jsonify({"error": "Cannot delete main Administrator account (info@gmail.com)"}), 400

    if actor.email.lower() == target_email:
        conn.close()
        return jsonify({"error": "Cannot delete your own currently logged in account"}), 400

    cursor.execute('DELETE FROM users WHERE id = ?', (user_id,))
    cursor.execute('DELETE FROM sessions WHERE LOWER(user_email) = ?', (target_email,))
    conn.commit()
    conn.close()
    _evict_user_sessions(target_email)

    threading.Thread(target=delete_user_from_supabase, args=(target_email,), daemon=True).start()

    return jsonify({"success": True, "message": f"User {target_email} deleted successfully"})

# -----------------------------------------------------------------------------
# Sales Person Performance & Activity Reporting API
# -----------------------------------------------------------------------------
@app.route('/api/reports/sales-person', methods=['GET'])
@require_auth
def get_sales_person_report():
    user = request.current_user
    requested_sp = request.args.get('sales_person', '').strip()

    # If user is not admin, they can ONLY view their own report!
    if not user.is_admin:
        assigned_sp = user.sales_person_name
        if not assigned_sp:
            return jsonify({"error": "No sales person linked to your account"}), 400
        requested_sp = assigned_sp

    date_preset = request.args.get('date_preset', 'all').strip().lower()
    start_date = request.args.get('start_date', '').strip()
    end_date = request.args.get('end_date', '').strip()

    # Calculate date range
    today_dt = datetime.now()
    if date_preset == 'today':
        start_date = today_dt.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset == 'yesterday':
        from datetime import timedelta
        y_dt = today_dt - timedelta(days=1)
        start_date = y_dt.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset in ['this_week', 'week']:
        from datetime import timedelta
        start_dt = today_dt - timedelta(days=today_dt.weekday())
        start_date = start_dt.strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset in ['this_month', 'month']:
        start_date = today_dt.strftime('%Y-%m-01')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'last_month':
        from datetime import timedelta
        first_this = today_dt.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        start_date = last_prev.strftime('%Y-%m-01')
        end_date = last_prev.strftime('%Y-%m-%d')

    conn = get_db()
    cursor = conn.cursor()

    org_where_sql = ""
    org_params = []
    if user.is_super_admin:
        org_filter = request.args.get('organisation', '').strip()
        if org_filter and org_filter.lower() != 'all':
            org_where_sql = "WHERE LOWER(COALESCE(NULLIF(TRIM(organisation), ''), 'Lead Care')) = ?"
            org_params = [org_filter.lower()]
    else:
        user_org = (user.get('organisation') or 'Lead Care').strip()
        org_where_sql = "WHERE LOWER(COALESCE(NULLIF(TRIM(organisation), ''), 'Lead Care')) = ?"
        org_params = [user_org.lower()]

    base_cte = f'''
    WITH partitioned_leads AS (
        SELECT 
            leads.*,
            ROW_NUMBER() OVER (
                PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END
                ORDER BY 
                    CASE WHEN COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END DESC,
                    COALESCE(amount_paid, 0) DESC,
                    CASE WHEN sales_person IS NOT NULL AND TRIM(sales_person) != '' AND LOWER(TRIM(sales_person)) != 'unassigned' THEN 1 ELSE 0 END DESC,
                    CASE WHEN call_done = 1 THEN 1 ELSE 0 END DESC,
                    CASE WHEN lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '' THEN 1 ELSE 0 END DESC,
                    COALESCE(row_index, 0) DESC, 
                    id DESC
            ) as rn
        FROM leads
        {org_where_sql}
    )
    '''

    date_where = ""
    date_params = []
    if start_date and end_date:
        date_where = " AND (SUBSTR(COALESCE(status_date, payment_date, last_updated_at, created_time), 1, 10) BETWEEN ? AND ?)"
        date_params = [start_date, end_date]
    elif start_date:
        date_where = " AND (SUBSTR(COALESCE(status_date, payment_date, last_updated_at, created_time), 1, 10) >= ?)"
        date_params = [start_date]

    # Fetch Team Leaderboard / Summary across all active sales persons
    cursor.execute('''
        SELECT DISTINCT name FROM sales_persons 
        WHERE name IS NOT NULL AND TRIM(name) != '' AND LOWER(TRIM(name)) != 'unassigned'
        ORDER BY name ASC
    ''')
    sp_rows = cursor.fetchall()
    all_sp_names = [r['name'] for r in sp_rows if is_valid_sales_person_name(r['name'])]

    team_summary = []
    for sp in all_sp_names:
        sp_query = f'''
        {base_cte}
        SELECT 
            COUNT(*) as total_assigned,
            SUM(CASE WHEN call_done = 1 OR (lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '') THEN 1 ELSE 0 END) as calls_done,
            SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled,
            SUM(CASE WHEN lead_stage = 'Follow Up' THEN 1 ELSE 0 END) as follow_up,
            SUM(CASE WHEN lead_stage = 'DNP' THEN 1 ELSE 0 END) as dnp,
            SUM(CASE WHEN lead_stage = 'Callback required' THEN 1 ELSE 0 END) as callback_required,
            SUM(CASE WHEN lead_stage = 'Visit Schedule' THEN 1 ELSE 0 END) as demo_booked,
            SUM(CASE WHEN lead_stage = 'Visit Done' THEN 1 ELSE 0 END) as visit_done,
            SUM(CASE WHEN lead_stage = 'Interested' THEN 1 ELSE 0 END) as interested,
            SUM(COALESCE(amount_paid, 0)) as revenue
        FROM partitioned_leads
        WHERE rn = 1 
          AND (lead_stage IS NULL OR lead_stage != 'Already Enrolled')
          AND LOWER(TRIM(sales_person)) = LOWER(TRIM(?))
          {date_where}
        '''
        cursor.execute(sp_query, org_params + [sp] + date_params)
        row = dict(cursor.fetchone() or {})
        tot = row.get('total_assigned') or 0
        calls = row.get('calls_done') or 0
        enr = row.get('enrolled') or 0
        rev = row.get('revenue') or 0
        call_pct = round((calls / tot * 100), 1) if tot > 0 else 0
        conv_pct = round((enr / tot * 100), 1) if tot > 0 else 0
        team_summary.append({
            "sales_person": sp,
            "total_assigned": tot,
            "calls_done": calls,
            "call_pct": call_pct,
            "enrolled": enr,
            "conv_pct": conv_pct,
            "follow_up": row.get('follow_up') or 0,
            "dnp": row.get('dnp') or 0,
            "callback_required": row.get('callback_required') or 0,
            "demo_booked": row.get('demo_booked') or 0,
            "visit_done": row.get('visit_done') or 0,
            "interested": row.get('interested') or 0,
            "revenue": rev
        })

    team_summary.sort(key=lambda x: (x['enrolled'], x['revenue'], x['calls_done']), reverse=True)

    is_all = (not requested_sp or requested_sp.lower() == 'all')
    sp_clause = ""
    sp_params = []
    if not is_all:
        sp_clause = " AND LOWER(TRIM(sales_person)) = LOWER(TRIM(?))"
        sp_params.append(requested_sp)

    main_stats_query = f'''
    {base_cte}
    SELECT 
        COUNT(*) as total_assigned,
        SUM(CASE WHEN call_done = 1 OR (lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '') THEN 1 ELSE 0 END) as calls_done,
        SUM(CASE WHEN call_done = 0 AND (lead_stage IS NULL OR lead_stage = 'New Lead' OR lead_stage = '') THEN 1 ELSE 0 END) as pending_calls,
        SUM(COALESCE(amount_paid, 0)) as total_revenue,
        SUM(COALESCE(pending_amount, 0)) as pending_revenue,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as stage_enrolled,
        SUM(CASE WHEN lead_stage = 'Follow Up' THEN 1 ELSE 0 END) as stage_follow_up,
        SUM(CASE WHEN lead_stage = 'DNP' THEN 1 ELSE 0 END) as stage_dnp,
        SUM(CASE WHEN lead_stage = 'Callback required' THEN 1 ELSE 0 END) as stage_callback_required,
        SUM(CASE WHEN lead_stage = 'Visit Schedule' THEN 1 ELSE 0 END) as stage_demo_booked,
        SUM(CASE WHEN lead_stage = 'Interested' THEN 1 ELSE 0 END) as stage_interested,
        SUM(CASE WHEN lead_stage = 'Visit Done' THEN 1 ELSE 0 END) as stage_visit_done,
        SUM(CASE WHEN lead_stage = 'Area Issue' THEN 1 ELSE 0 END) as stage_area_issue,
        SUM(CASE WHEN lead_stage = 'Not Interested' THEN 1 ELSE 0 END) as stage_not_interested,
        SUM(CASE WHEN lead_stage = 'Wrong Number' THEN 1 ELSE 0 END) as stage_wrong_number,
        SUM(CASE WHEN lead_stage = 'Out of Service' THEN 1 ELSE 0 END) as stage_out_of_service,
        SUM(CASE WHEN lead_stage = 'Switch Off' THEN 1 ELSE 0 END) as stage_switch_off,
        SUM(CASE WHEN lead_stage IS NULL OR lead_stage = 'New Lead' OR lead_stage = '' THEN 1 ELSE 0 END) as stage_new_lead
    FROM partitioned_leads
    WHERE rn = 1 
      AND (lead_stage IS NULL OR lead_stage != 'Already Enrolled')
      {sp_clause}
      {date_where}
    '''
    cursor.execute(main_stats_query, org_params + sp_params + date_params)
    m = dict(cursor.fetchone() or {})
    total_assigned = m.get('total_assigned') or 0
    calls_done = m.get('calls_done') or 0
    enrolled = m.get('stage_enrolled') or 0

    stages_breakdown = [
        {"stage": "Enrolled", "count": enrolled, "color": "#10b981"},
        {"stage": "Follow Up", "count": m.get('stage_follow_up') or 0, "color": "#f59e0b"},
        {"stage": "Callback required", "count": m.get('stage_callback_required') or 0, "color": "#0284c7"},
        {"stage": "DNP (Did Not Pick)", "count": m.get('stage_dnp') or 0, "color": "#ef4444"},
        {"stage": "Visit Schedule", "count": m.get('stage_demo_booked') or 0, "color": "#8b5cf6"},
        {"stage": "Interested", "count": m.get('stage_interested') or 0, "color": "#06b6d4"},
        {"stage": "Visit Done", "count": m.get('stage_visit_done') or 0, "color": "#3b82f6"},
        {"stage": "New Lead", "count": m.get('stage_new_lead') or 0, "color": "#64748b"},
        {"stage": "Area Issue", "count": m.get('stage_area_issue') or 0, "color": "#dc2626"},
        {"stage": "Not Interested", "count": m.get('stage_not_interested') or 0, "color": "#94a3b8"},
        {"stage": "Wrong Number", "count": m.get('stage_wrong_number') or 0, "color": "#a855f7"},
        {"stage": "Out of Service", "count": m.get('stage_out_of_service') or 0, "color": "#d97706"},
        {"stage": "Switch Off", "count": m.get('stage_switch_off') or 0, "color": "#b45309"}
    ]

    for st in stages_breakdown:
        st['pct'] = round((st['count'] / total_assigned * 100), 1) if total_assigned > 0 else 0

    # Recent activity logs from main_edits
    edits_where = ""
    edits_params = []
    if not is_all:
        edits_where = " WHERE (LOWER(TRIM(sales_person)) = LOWER(TRIM(?)) OR LOWER(TRIM(edited_by)) = LOWER(TRIM(?)))"
        edits_params = [requested_sp, requested_sp]
    
    if start_date and end_date:
        edits_where += (" AND " if edits_where else " WHERE ") + " SUBSTR(edited_at, 1, 10) BETWEEN ? AND ?"
        edits_params.extend([start_date, end_date])

    cursor.execute(f'''
        SELECT edit_id, lead_id, lead_name, phone_number, city, previous_stage, new_stage,
               amount_paid, notes, edited_by, edited_at, sales_person, package
        FROM main_edits
        {edits_where}
        ORDER BY edited_at DESC, edit_id DESC
        LIMIT 25
    ''', edits_params)
    recent_activity = [dict(r) for r in cursor.fetchall()]

    conn.close()

    return jsonify({
        "sales_person": requested_sp if not is_all else "All Sales Persons",
        "is_all": is_all,
        "date_preset": date_preset,
        "start_date": start_date,
        "end_date": end_date,
        "summary": {
            "total_assigned": total_assigned,
            "calls_done": calls_done,
            "pending_calls": m.get('pending_calls') or 0,
            "call_pct": round((calls_done / total_assigned * 100), 1) if total_assigned > 0 else 0,
            "enrolled": enrolled,
            "conversion_pct": round((enrolled / total_assigned * 100), 1) if total_assigned > 0 else 0,
            "total_revenue": m.get('total_revenue') or 0,
            "pending_revenue": m.get('pending_revenue') or 0
        },
        "stages": stages_breakdown,
        "recent_activity": recent_activity,
        "team_summary": team_summary,
        "sales_persons_list": all_sp_names
    })

@app.route('/api/sales-persons', methods=['GET', 'POST'])
@require_auth
def manage_sales_persons():
    conn = get_db()
    cursor = conn.cursor()
    if request.method == 'POST':
        data = request.json or {}
        name = data.get('name', '').strip()
        if not name or not is_valid_sales_person_name(name):
            conn.close()
            return jsonify({"error": "Invalid sales person name. Name must be 2-35 letters and cannot contain numbers or sentences."}), 400
        now_iso = datetime.now().isoformat()
        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (name, now_iso))
        conn.commit()
        conn.close()
        try:
            save_sales_person_to_supabase(name)
        except Exception as e:
            print("Supabase sales person push warning:", e)
        return jsonify({"success": True, "name": name})
    else:
        cursor.execute('SELECT name, added_at FROM sales_persons ORDER BY name ASC')
        persons = [dict(r) for r in cursor.fetchall() if is_valid_sales_person_name(r['name'])]
        conn.close()
        return jsonify(persons)

@app.route('/api/centers', methods=['GET'])
@require_auth
def get_centers():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT DISTINCT center FROM leads 
        WHERE center IS NOT NULL AND TRIM(center) != ''
          AND (lead_source IN ('Pending Payment', 'Academy Leads (Meta Ad)', 'Center Traffic')
               OR center LIKE '%TIDA%' OR center LIKE '%Academy%' OR center LIKE '%School%' OR center LIKE '%Arena%' OR center LIKE '%Turf%')
        ORDER BY center ASC
    ''')
    centers = [r['center'].strip() for r in cursor.fetchall() if r['center'].strip()]
    conn.close()
    return jsonify(centers)

@app.route('/api/schools', methods=['GET'])
@require_auth
def get_schools():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT DISTINCT TRIM(school_name) AS s FROM leads 
        WHERE school_name IS NOT NULL AND TRIM(school_name) != ''
        UNION
        SELECT DISTINCT TRIM(center) AS s FROM leads
        WHERE (lead_source LIKE '%Fitness%' OR lead_source = 'Fitness Tests Done')
          AND center IS NOT NULL AND TRIM(center) != ''
        ORDER BY s ASC
    ''')
    schools = [r['s'] for r in cursor.fetchall() if r['s']]
    conn.close()
    return jsonify(schools)

@app.route('/api/cities', methods=['GET'])
@require_auth
def get_cities():
    standard_cities = [
        "Chandigarh", "Sector 35", "Mohali", "Panchkula", "Kharar", "Zirakpur",
        "Patiala", "Ludhiana", "Jalandhar", "Amritsar", "Delhi", "Noida"
    ]
    return jsonify(standard_cities)

@app.route('/api/sports', methods=['GET'])
@require_auth
def get_sports():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT DISTINCT TRIM(sport) as s FROM leads WHERE sport IS NOT NULL AND TRIM(sport) != ''
    """)
    db_sports = [r['s'] for r in cursor.fetchall() if r['s']]
    conn.close()

    master_sports = [
        "Badminton", "Basketball", "Cricket", "Football", "Gymnastics",
        "Lawn Tennis", "Skating", "Swimming", "Taekwondo", "Table Tennis",
        "Squash", "Yoga", "Martial Arts", "Personal Fitness"
    ]
    seen = set(k.lower() for k in master_sports)
    result = list(master_sports)
    
    for s in db_sports:
        s_clean = s.strip()
        low = s_clean.lower()
        if low == 'gymnastic':
            low = 'gymnastics'
        if low not in seen and low not in ['test', 'others', 'other', 'general', 'none'] and len(s_clean) > 1:
            seen.add(low)
            result.append(s_clean.title())
            
    return jsonify(sorted(result))

SPORT_SYNONYMS = {
    'martial arts': ['martial art', 'taekwondo', 'karate', 'judo', 'mma', 'kickboxing'],
    'martial art': ['martial art', 'taekwondo', 'karate', 'judo', 'mma', 'kickboxing'],
    'lawn tennis': ['lawn tennis', 'tennis'],
    'tennis': ['lawn tennis', 'tennis'],
    'table tennis': ['table tennis', 'tt'],
    'gymnastic': ['gymnastic', 'gymnastics'],
    'gymnastics': ['gymnastic', 'gymnastics'],
    'football': ['football', 'soccer'],
}

def build_lead_filter_sql(args):
    where_clauses = []
    params = []

    search = args.get('search', '').strip().lower()
    if search:
        search_terms = SPORT_SYNONYMS.get(search, [search])
        sub_clauses = []
        for term in search_terms:
            sub_clauses.append(''' (
                LOWER(full_name) LIKE ? OR
                LOWER(phone_number) LIKE ? OR
                LOWER(city) LIKE ? OR
                LOWER(training_program) LIKE ? OR
                LOWER(sales_person) LIKE ? OR
                LOWER(COALESCE(center, '')) LIKE ? OR
                LOWER(COALESCE(sport, '')) LIKE ? OR
                LOWER(COALESCE(package, '')) LIKE ? OR
                LOWER(COALESCE(lead_source, '')) LIKE ?
            )''')
            like_str = f'%{term}%'
            params.extend([like_str] * 9)
        where_clauses.append(f" ({' OR '.join(sub_clauses)})")

    source = args.get('source', 'all').strip()
    payment_status = args.get('payment_status', '').strip().lower()
    has_paid = args.get('has_paid', '').strip()

    if source and source.lower() != 'all':
        if source.lower() == 'pending payment':
            where_clauses.append(" ((LOWER(COALESCE(lead_source, '')) = 'pending payment' OR COALESCE(pending_amount, 0) > 0) AND (COALESCE(amount_paid, 0) = 0 AND (lead_stage IS NULL OR lead_stage != 'Enrolled')))")
        elif source.lower() == 'complete payment':
            where_clauses.append(" (COALESCE(amount_paid, 0) > 0 OR lead_stage = 'Enrolled')")
        elif source.lower() == 'all_pending_category':
            where_clauses.append(" LOWER(COALESCE(lead_source, '')) = 'pending payment'")
        elif source.lower() in ['website leads', 'website lead', 'website']:
            where_clauses.append(" (LOWER(COALESCE(lead_source, '')) IN ('website leads', 'website lead', 'website') OR LOWER(COALESCE(lead_source, '')) LIKE '%website%')")
        elif source.lower() in ['fitness tests done', 'fitness test done', 'fitness tests', 'fitness']:
            where_clauses.append(" (LOWER(COALESCE(lead_source, '')) IN ('fitness tests done', 'fitness test done', 'fitness tests', 'fitness') OR LOWER(COALESCE(lead_source, '')) LIKE '%fitness%')")
        elif source.lower() in ['academy leads (meta ad)', 'academy leads', 'academy lead', 'academy']:
            where_clauses.append(" (LOWER(COALESCE(lead_source, '')) IN ('academy leads (meta ad)', 'academy leads', 'academy lead', 'academy') OR LOWER(COALESCE(lead_source, '')) LIKE '%academy%')")
        elif source.lower() in ['manual entry', 'manual']:
            where_clauses.append(" (LOWER(COALESCE(lead_source, '')) IN ('manual entry', 'manual', 'academy leads (meta ad)') OR id LIKE 'manual_%')")
        elif source.lower() in ['home training', 'home']:
            where_clauses.append(" (LOWER(COALESCE(lead_source, '')) IN ('home training', 'home') OR (lead_source IS NULL AND (platform IS NULL OR platform != 'Manual')))")
        else:
            where_clauses.append(' LOWER(COALESCE(lead_source, "Home Training")) = ?')
            params.append(source.lower())

    if payment_status == 'pending' and source.lower() != 'pending payment':
        where_clauses.append(" ((LOWER(COALESCE(lead_source, '')) = 'pending payment' OR COALESCE(pending_amount, 0) > 0) AND (COALESCE(amount_paid, 0) = 0 AND (lead_stage IS NULL OR lead_stage != 'Enrolled')))")
    elif (payment_status == 'complete' or has_paid == '1') and source.lower() != 'complete payment':
        where_clauses.append(" (COALESCE(amount_paid, 0) > 0 OR lead_stage = 'Enrolled')")

    user = getattr(request, 'current_user', None)
    is_admin = getattr(user, 'is_admin', True) if user else True

    if not is_admin:
        # Enforce role-based access: Sales Person can ONLY see leads assigned to them!
        assigned_sp = getattr(user, 'sales_person_name', '') or getattr(user, 'name', '') or ''
        if assigned_sp:
            where_clauses.append(' LOWER(TRIM(sales_person)) = LOWER(TRIM(?))')
            params.append(assigned_sp)
        else:
            where_clauses.append(' 1 = 0')
    else:
        sales_person = args.get('sales_person', '').strip()
        if sales_person and sales_person.lower() != 'all':
            if sales_person.lower() == 'unassigned':
                where_clauses.append(" (sales_person IS NULL OR TRIM(sales_person) = '' OR LOWER(TRIM(sales_person)) = 'unassigned')")
            else:
                where_clauses.append(' LOWER(TRIM(sales_person)) = LOWER(TRIM(?))')
                params.append(sales_person)

    city = args.get('city', '').strip()
    if city and city.lower() != 'all':
        c_low = city.lower()
        CITY_PATTERNS = {
            'sector 35': [
                '%sector 35%', '%sec 35%', '%sec-35%', '%sector-35%'
            ],
            'chandigarh': [
                '%chandigarh%', '%chd%', '%chadigarh%', '%ashiana%', 
                '%dav model%', '%dav school%', '%bhavan vidyalaya%'
            ],
            'mohali': [
                '%mohali%', '%sas nagar%', '%s a s nagar%', '%sahibzada ajit singh%', 
                '%gillco%', '%turfsquad%', '%sovo%', '%anee%', '%lawrance%', '%narayana%'
            ],
            'panchkula': [
                '%panchkula%', '%gurukul%', '%dass & brown%'
            ],
            'kharar': [
                '%kharar%', '%khara%', '%gillco%', '%montessori school, kharar%'
            ],
            'zirakpur': [
                '%zirakpur%', '%ziarkpur%', '%baltana%', '%dhakoli%'
            ],
            'patiala': [
                '%patiala%', '%milestone%'
            ],
            'ludhiana': [
                '%ludhiana%'
            ],
            'jalandhar': [
                '%jalandhar%', '%apeejay%'
            ],
            'amritsar': [
                '%amritsar%', '%asr%'
            ],
            'noida': [
                '%noida%'
            ],
            'delhi': [
                '%delhi%'
            ],
        }
        matched_patterns = None
        for k, pats in CITY_PATTERNS.items():
            if k == c_low or k in c_low or c_low in k:
                matched_patterns = pats
                break
        
        if matched_patterns:
            sub_clauses = []
            for p in matched_patterns:
                sub_clauses.append('(LOWER(COALESCE(city, "")) LIKE ? OR LOWER(COALESCE(center, "")) LIKE ?)')
                params.extend([p, p])
            where_clauses.append(f' ({" OR ".join(sub_clauses)})')
        else:
            like_pat = f'%{c_low}%'
            where_clauses.append(' (LOWER(COALESCE(city, "")) LIKE ? OR LOWER(COALESCE(center, "")) LIKE ?)')
            params.extend([like_pat, like_pat])

    center = args.get('center', '').strip()
    if center:
        where_clauses.append(''' (
            LOWER(COALESCE(center, '')) LIKE ? OR 
            LOWER(COALESCE(city, '')) LIKE ? OR 
            LOWER(COALESCE(detailed_remarks, '')) LIKE ?
        )''')
        c_param = f'%{center.lower()}%'
        params.extend([c_param, c_param, c_param])

    school = args.get('school', '').strip()
    if school and school.lower() != 'all':
        where_clauses.append(''' (
            LOWER(COALESCE(school_name, '')) = LOWER(?) OR 
            (LOWER(COALESCE(lead_source, '')) LIKE '%fitness%' AND LOWER(COALESCE(center, '')) = LOWER(?))
        )''')
        params.extend([school, school])

    sport = (args.get('sport') or args.get('program') or '').strip()
    if sport and sport.lower() != 'all':
        synonyms = SPORT_SYNONYMS.get(sport.lower(), [sport.lower()])
        sub_clauses = []
        for term in synonyms:
            sub_clauses.append('(LOWER(COALESCE(sport, "")) LIKE ? OR LOWER(COALESCE(training_program, "")) LIKE ?)')
            like_term = f'%{term}%'
            params.extend([like_term, like_term])
        where_clauses.append(f' ({" OR ".join(sub_clauses)})')

    date_preset = args.get('date_preset', 'all').strip().lower()
    start_date = args.get('start_date', '').strip()
    end_date = args.get('end_date', '').strip()

    today_dt = datetime.now()
    if date_preset == 'today':
        start_date = today_dt.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset == 'yesterday':
        from datetime import timedelta
        yest = today_dt - timedelta(days=1)
        start_date = yest.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset == 'last_7_days':
        from datetime import timedelta
        start_date = (today_dt - timedelta(days=6)).strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'last_30_days':
        from datetime import timedelta
        start_date = (today_dt - timedelta(days=29)).strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'this_month':
        start_date = today_dt.strftime('%Y-%m-01')
        end_date = today_dt.strftime('%Y-%m-%d')

    if start_date and end_date:
        where_clauses.append(''' (
            (norm_date(created_time) >= ? AND norm_date(created_time) <= ?) OR
            (COALESCE(amount_paid, 0) > 0 AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) >= ? AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) <= ?)
        )''')
        params.extend([start_date, end_date, start_date, end_date])
    elif start_date:
        where_clauses.append(''' (
            norm_date(created_time) >= ? OR
            (COALESCE(amount_paid, 0) > 0 AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) >= ?)
        )''')
        params.extend([start_date, start_date])
    elif end_date:
        where_clauses.append(''' (
            norm_date(created_time) <= ? OR
            (COALESCE(amount_paid, 0) > 0 AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) <= ?)
        )''')
        params.extend([end_date, end_date])

    # Multi-tenant Organisation Isolation
    user_obj = getattr(request, 'current_user', None)
    if user_obj:
        if user_obj.is_super_admin:
            org_filter = args.get('organisation', '').strip()
            if org_filter and org_filter.lower() != 'all':
                where_clauses.append(" LOWER(COALESCE(NULLIF(TRIM(organisation), ''), 'Lead Care')) = ?")
                params.append(org_filter.lower())
        else:
            user_org = (user_obj.get('organisation') or 'Lead Care').strip()
            where_clauses.append(" LOWER(COALESCE(NULLIF(TRIM(organisation), ''), 'Lead Care')) = ?")
            params.append(user_org.lower())

    where_sql = ' AND '.join(where_clauses) if where_clauses else ''
    return where_sql, params

@app.route('/api/leads', methods=['POST'])
@require_auth
def add_lead_manually():
    data = request.json or {}

    full_name = (data.get('name') or data.get('full_name') or '').strip()
    phone_number = (data.get('number') or data.get('phone_number') or data.get('phone') or '').strip()

    if not full_name:
        return jsonify({"success": False, "error": "Name is mandatory."}), 400
    if not phone_number:
        return jsonify({"success": False, "error": "Contact Number is mandatory."}), 400

    clean_p = clean_phone_number(phone_number)
    if len(clean_p) < 7:
        return jsonify({"success": False, "error": "Please enter a valid Contact Number."}), 400

    city = (data.get('city') or data.get('City') or '').strip()
    email = (data.get('email') or data.get('Email') or '').strip()
    training_program = (data.get('program') or data.get('training_program') or data.get('Program') or '').strip()
    package = (data.get('package') or data.get('Package') or '').strip()
    sales_person = (data.get('assigned_to') or data.get('sales_person') or data.get('Assigned to') or 'Unassigned').strip()
    if not sales_person:
        sales_person = 'Unassigned'
    center = (data.get('center') or data.get('Center') or '').strip()
    remarks = (data.get('remarks') or data.get('Remarks') or data.get('detailed_remarks') or '').strip()
    lead_stage = (data.get('lead_stage') or data.get('stage') or data.get('Lead Stage') or 'New Lead').strip()
    scheduled_time = (data.get('scheduled_time') or '').strip()
    category = (data.get('category') or data.get('lead_source') or data.get('Category') or 'Academy Leads (Meta Ad)').strip()
    if not category or category.lower() in ['manual', 'manual entry', '']:
        category = 'Academy Leads (Meta Ad)'

    try:
        raw_amt = data.get('amount') or data.get('amount_paid') or data.get('Amount') or 0.0
        amount_paid = float(raw_amt) if raw_amt else 0.0
    except (ValueError, TypeError):
        amount_paid = 0.0

    now = datetime.now()
    now_iso = now.isoformat()
    payment_date = (data.get('payment_date') or '').strip()
    if amount_paid > 0 and not payment_date:
        payment_date = now_iso[:10]

    norm_stage = normalize_stage(lead_stage) if lead_stage else 'New Lead'

    if amount_paid > 0 or norm_stage in ['DNP', 'Follow Up', 'Visit Schedule', 'Callback required', 'Enrolled', 'Not Interested', 'Area Issue', 'Interested', 'Visit Done', 'Already Enrolled', 'Wrong Number', 'Out of Service', 'Switch Off']:
        call_done = 1
    else:
        call_done = 0

    lead_id = f"manual_{int(time.time())}_{secrets.token_hex(3)}"

    if remarks:
        timestamp_str = now.strftime("%d-%b %I:%M %p")
        amt_suffix = f" [Paid: ₹{amount_paid:,.0f}]" if amount_paid > 0 else ""
        detailed_remarks = f"[{timestamp_str} - {norm_stage}{amt_suffix}]: {remarks}"
    elif amount_paid > 0:
        timestamp_str = now.strftime("%d-%b %I:%M %p")
        detailed_remarks = f"[{timestamp_str} - {norm_stage}]: Payment received ₹{amount_paid:,.0f}"
    else:
        detailed_remarks = ''

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute('SELECT MAX(row_index) as max_idx FROM leads')
    max_row = cursor.fetchone()
    next_idx = ((max_row['max_idx'] if max_row else 0) or 0) + 1

    if sales_person and is_valid_sales_person_name(sales_person):
        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sales_person, now_iso))
    elif sales_person and not is_valid_sales_person_name(sales_person) and sales_person.lower() != 'unassigned':
        remarks = f"Note: {sales_person}\n{remarks}".strip()
        sales_person = 'Unassigned'

    user_obj = getattr(request, 'current_user', None)
    lead_org = ((data.get('organisation') or '').strip() if (user_obj and user_obj.is_super_admin) else '') or ((user_obj.get('organisation') if user_obj else None) or 'Lead Care')
    cursor.execute('''
        INSERT INTO leads (
            id, row_index, created_time, ad_id, ad_name, adset_id, adset_name,
            campaign_id, campaign_name, form_id, form_name, is_organic, platform,
            training_program, time_slot, full_name, phone_number, city, email,
            lead_stage, detailed_remarks, extra_remarks, updated_status,
            amount_paid, sales_person, call_done, last_updated_at,
            center, sport, package, lead_source, pending_amount, payment_date, status_date, organisation
        ) VALUES (
            ?, ?, ?, '', 'Manual Entry', '', '',
            '', 'Manual Entry', '', 'Manual Lead Form', '1', 'Manual',
            ?, '', ?, ?, ?, ?,
            ?, ?, '', '',
            ?, ?, ?, ?,
            ?, '', ?, ?, 0.0, ?, ?, ?
        )
    ''', (
        lead_id, next_idx, now_iso,
        training_program, full_name, phone_number, city, email,
        norm_stage, detailed_remarks,
        amount_paid, sales_person, call_done, now_iso,
        center, package, category, payment_date, now_iso[:10], lead_org
    ))

    # Log to main_edits for audit trail
    user_obj = getattr(request, 'current_user', None)
    if user_obj and hasattr(user_obj, 'email') and user_obj.email:
        current_user_email = user_obj.email
    elif isinstance(user_obj, dict) and user_obj.get('email'):
        current_user_email = user_obj.get('email')
    elif user_obj and hasattr(user_obj, 'name') and user_obj.name:
        current_user_email = user_obj.name
    else:
        current_user_email = 'Sales Agent'

    cursor.execute('''
        INSERT INTO main_edits (
            lead_id, lead_name, phone_number, city, previous_stage, new_stage,
            scheduled_time, amount_paid, notes, edited_by, sales_person, package, edited_at
        ) VALUES (?, ?, ?, ?, 'New Lead', ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        lead_id, full_name, phone_number, city, norm_stage,
        scheduled_time or '', amount_paid, remarks or (f"Payment received ₹{amount_paid:,.0f}" if amount_paid > 0 else 'Lead added manually'), current_user_email, sales_person, package, now_iso
    ))

    # Create notification if reminder time provided
    if scheduled_time and norm_stage in ['DNP', 'Follow Up', 'Visit Schedule', 'Callback required', 'Interested', 'Visit Done', 'Area Issue']:
        clean_display_phone = clean_phone_number(phone_number) or phone_number
        notif_msg = f"{norm_stage} scheduled with {full_name} ({clean_display_phone}) for {scheduled_time}"
        cursor.execute('''
            INSERT INTO notifications (
                lead_id, lead_name, phone_number, reminder_type, scheduled_time,
                message, is_completed, is_dismissed, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?)
        ''', (lead_id, full_name, phone_number, norm_stage, scheduled_time, notif_msg, now_iso))

    conn.commit()
    conn.close()

    def async_push_manual_lead_to_db():
        try:
            save_lead_to_supabase({
                "id": lead_id,
                "row_index": next_idx,
                "created_time": now_iso,
                "full_name": full_name,
                "phone_number": phone_number,
                "city": city or center,
                "email": email,
                "training_program": training_program,
                "package": package,
                "sales_person": sales_person,
                "center": center,
                "detailed_remarks": detailed_remarks,
                "lead_stage": norm_stage,
                "call_done": call_done,
                "amount_paid": amount_paid,
                "pending_amount": 0.0,
                "payment_date": payment_date,
                "lead_source": category,
                "status_date": now_iso[:10],
                "last_updated_at": now_iso
            })
            save_edit_to_supabase({
                "lead_id": lead_id,
                "lead_name": full_name,
                "phone_number": phone_number,
                "city": city,
                "previous_stage": "New Lead",
                "new_stage": norm_stage,
                "scheduled_time": scheduled_time or '',
                "amount_paid": amount_paid,
                "notes": remarks or (f"Payment received ₹{amount_paid:,.0f}" if amount_paid > 0 else 'Lead added manually'),
                "edited_by": current_user_email,
                "sales_person": sales_person,
                "package": package,
                "edited_at": now_iso
            })
            if scheduled_time and norm_stage in ['DNP', 'Follow Up', 'Visit Schedule', 'Callback required', 'Interested', 'Visit Done', 'Area Issue']:
                save_notification_to_supabase({
                    "lead_id": lead_id,
                    "lead_name": full_name,
                    "phone_number": phone_number,
                    "reminder_type": norm_stage,
                    "scheduled_time": scheduled_time,
                    "message": notif_msg,
                    "created_at": now_iso
                })
        except Exception as e:
            print("Supabase manual lead push warning:", e)

    threading.Thread(target=async_push_manual_lead_to_db, daemon=True).start()

    return jsonify({
        "success": True,
        "lead_id": lead_id,
        "message": f"Lead for '{full_name}' added successfully!",
        "lead": {
            "id": lead_id,
            "full_name": full_name,
            "phone_number": phone_number,
            "city": city,
            "email": email,
            "training_program": training_program,
            "package": package,
            "sales_person": sales_person,
            "center": center,
            "detailed_remarks": detailed_remarks,
            "lead_stage": norm_stage,
            "lead_source": category,
            "call_done": call_done,
            "amount_paid": amount_paid,
            "payment_date": payment_date
        }
    }), 201

def build_leads_query(args):
    stage = args.get('stage', 'all').strip()
    call_filter = args.get('call_status', 'all').strip().lower() # 'all', 'new', 'completed'
    sort_order = args.get('sort', 'desc').strip().lower() # 'desc' or 'asc'

    query = '''
    WITH partitioned_leads AS (
        SELECT 
            leads.*,
            COUNT(*) OVER (PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END) as dup_count,
            MAX(CASE WHEN call_done = 1 OR (lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '') THEN 1 ELSE 0 END) 
                OVER (PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END) as any_call_done,
            ROW_NUMBER() OVER (
                PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END
                ORDER BY 
                    CASE WHEN COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END DESC,
                    COALESCE(amount_paid, 0) DESC,
                    CASE WHEN sales_person IS NOT NULL AND TRIM(sales_person) != '' AND LOWER(TRIM(sales_person)) != 'unassigned' THEN 1 ELSE 0 END DESC,
                    CASE WHEN call_done = 1 THEN 1 ELSE 0 END DESC,
                    CASE WHEN lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '' THEN 1 ELSE 0 END DESC,
                    COALESCE(row_index, 0) DESC, 
                    id DESC
            ) as rn
        FROM leads
    )
    SELECT * FROM partitioned_leads WHERE rn = 1 AND (lead_stage IS NULL OR lead_stage != 'Already Enrolled')
    '''
    
    where_sql, params = build_lead_filter_sql(args)
    if where_sql:
        query += ' AND ' + where_sql

    # Filter by new (uncalled) vs completed (called)
    if call_filter in ['new', 'pending', 'uncalled']:
        query += ' AND any_call_done = 0'
    elif call_filter in ['completed', 'done', 'called']:
        query += ' AND any_call_done = 1'

    if stage and stage != 'all':
        query += ' AND lead_stage = ?'
        params.append(stage)

    # Order by row_index: default desc for new leads so newly added sheet rows show first!
    if call_filter in ['new', 'pending', 'uncalled']:
        query += ' ORDER BY COALESCE(row_index, 0) DESC, id DESC'
    elif sort_order == 'asc':
        query += ' ORDER BY COALESCE(row_index, 0) ASC, id ASC'
    else:
        query += ' ORDER BY COALESCE(row_index, 0) DESC, id DESC'

    return query, params

@app.route('/api/leads', methods=['GET', 'POST'])
@require_auth
def get_leads():
    if request.method == 'POST':
        data = request.json or {}
        name = (data.get('name') or data.get('full_name') or '').strip()
        raw_phone = (data.get('number') or data.get('phone') or data.get('phone_number') or '').strip()

        if not name:
            return jsonify({"success": False, "error": "Name is mandatory"}), 400

        clean_p = clean_phone_number(raw_phone)
        if not clean_p or len(clean_p) < 7:
            return jsonify({"success": False, "error": "Valid contact number is mandatory"}), 400

        phone_number = f"+91{clean_p}" if len(clean_p) == 10 and not raw_phone.startswith('+') else raw_phone

        city = (data.get('City') or data.get('city') or '').strip()
        email = (data.get('email') or '').strip()
        prog = (data.get('program') or data.get('training_program') or data.get('sport') or '').strip()
        package = (data.get('Package') or data.get('package') or '').strip()
        sales_person = (data.get('assigned_to') or data.get('sales_person') or 'Unassigned').strip()
        center = (data.get('Center') or data.get('center') or '').strip()
        raw_stage = (data.get('lead_stage') or data.get('stage') or 'New Lead').strip()
        scheduled_time = (data.get('scheduled_time') or '').strip()
        remarks = (data.get('Remarks') or data.get('remarks') or data.get('notes') or '').strip()

        norm_stage = normalize_stage(raw_stage) if raw_stage else 'New Lead'
        call_done = 1 if norm_stage not in ['New Lead', ''] else 0

        now_iso = get_ist_iso()
        status_date = now_iso[:10]
        lead_id = f"manual_{int(time.time())}_{secrets.token_hex(3)}"

        formatted_remarks = ''
        if remarks:
            timestamp_str = get_ist_now().strftime("%d-%b %I:%M %p")
            tag_str = f" - {sales_person}" if sales_person and sales_person.lower() != 'unassigned' else ""
            formatted_remarks = f"[{timestamp_str} - {norm_stage}{tag_str}]: {remarks}"

        conn = get_db()
        cursor = conn.cursor()

        # Dynamic insertion of sales person if new and valid
        if sales_person and is_valid_sales_person_name(sales_person):
            cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sales_person, now_iso))

        # Get current max row_index
        cursor.execute('SELECT MAX(COALESCE(row_index, 0)) as max_idx FROM leads')
        max_idx_row = cursor.fetchone()
        next_row_idx = (max_idx_row['max_idx'] or 0) + 1 if max_idx_row else 1

        cursor.execute('''
        INSERT INTO leads (
            id, row_index, created_time, ad_id, ad_name, adset_id, adset_name,
            campaign_id, campaign_name, form_id, form_name, is_organic, platform,
            training_program, time_slot, full_name, phone_number, city, email,
            lead_stage, detailed_remarks, extra_remarks, updated_status,
            amount_paid, sales_person, call_done, last_updated_at,
            center, sport, package, lead_source, pending_amount, status_date
        ) VALUES (?, ?, ?, '', 'Manual Entry', '', '', '', 'Manual Entry', '', '', '0', 'Manual Entry',
                  ?, '', ?, ?, ?, ?,
                  ?, ?, '', '',
                  0, ?, ?, ?,
                  ?, ?, ?, 'Manual Entry', 0, ?)
        ''', (
            lead_id, next_row_idx, now_iso,
            prog or 'Personal Fitness', name, phone_number, city, email,
            norm_stage, formatted_remarks,
            sales_person, call_done, now_iso,
            center, prog or 'Fitness', package, status_date
        ))

        # Create scheduled reminder notification if scheduled_time is provided
        notif_msg = ''
        if scheduled_time and norm_stage in ['DNP', 'Follow Up', 'Visit Schedule', 'Callback required', 'Interested', 'Visit Done', 'Area Issue']:
            clean_display_phone = phone_number.replace('p:', '').strip()
            if norm_stage == 'Visit Schedule':
                notif_msg = f"Demo Session booked for {name} ({clean_display_phone}) at {scheduled_time}"
            elif norm_stage == 'DNP':
                notif_msg = f"Please call {clean_display_phone} ({name}) - DNP Callback set for {scheduled_time}"
            elif norm_stage == 'Callback required':
                notif_msg = f"Please call {clean_display_phone} ({name}) - Callback required set for {scheduled_time}"
            elif norm_stage == 'Follow Up':
                notif_msg = f"Follow-up call with {name} ({clean_display_phone}) scheduled for {scheduled_time}"
            else:
                notif_msg = f"{norm_stage} follow-up with {name} ({clean_display_phone}) scheduled for {scheduled_time}"

            cursor.execute('''
            INSERT INTO notifications (lead_id, lead_name, phone_number, reminder_type, scheduled_time, message, is_completed, is_dismissed, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?)
            ''', (lead_id, name, phone_number, norm_stage, scheduled_time, notif_msg, now_iso))

        # Save to main_edits table for audit trail
        current_user = getattr(request, 'current_user', None)
        editor_name = (current_user.name if current_user else None) or sales_person or 'Sales Agent'
        cursor.execute('''
        INSERT INTO main_edits (
            lead_id, lead_name, phone_number, city, previous_stage, new_stage,
            scheduled_time, amount_paid, notes, edited_by, sales_person, package, edited_at
        ) VALUES (?, ?, ?, ?, 'New Lead', ?, ?, 0, ?, ?, ?, ?, ?)
        ''', (
            lead_id, name, phone_number, city, norm_stage,
            scheduled_time, remarks, editor_name, sales_person, package, now_iso
        ))
        conn.commit()
        conn.close()

        # Background sync to Supabase Cloud Database
        def async_push_new_lead():
            try:
                save_lead_to_supabase({
                    "id": lead_id,
                    "row_index": next_row_idx,
                    "created_time": now_iso,
                    "training_program": prog or 'Personal Fitness',
                    "time_slot": '',
                    "full_name": name,
                    "phone_number": phone_number,
                    "city": city,
                    "email": email,
                    "lead_stage": norm_stage,
                    "detailed_remarks": formatted_remarks,
                    "sales_person": sales_person,
                    "call_done": call_done,
                    "last_updated_at": now_iso,
                    "center": center,
                    "sport": prog or 'Fitness',
                    "package": package,
                    "lead_source": 'Manual Entry',
                    "pending_amount": 0,
                    "amount_paid": 0,
                    "status_date": status_date
                })
                save_edit_to_supabase({
                    "lead_id": lead_id,
                    "lead_name": name,
                    "phone_number": phone_number,
                    "city": city,
                    "previous_stage": 'New Lead',
                    "new_stage": norm_stage,
                    "scheduled_time": scheduled_time,
                    "amount_paid": 0,
                    "notes": remarks,
                    "edited_by": editor_name,
                    "sales_person": sales_person,
                    "package": package,
                    "edited_at": now_iso
                })
                if scheduled_time and notif_msg:
                    save_notification_to_supabase({
                        "lead_id": lead_id,
                        "lead_name": name,
                        "phone_number": phone_number,
                        "reminder_type": norm_stage,
                        "scheduled_time": scheduled_time,
                        "message": notif_msg,
                        "is_completed": 0,
                        "is_dismissed": 0,
                        "created_at": now_iso
                    })
            except Exception as e:
                print("Async push new lead warning:", e)

        threading.Thread(target=async_push_new_lead, daemon=True).start()

        return jsonify({
            "success": True,
            "lead_id": lead_id,
            "message": f"Lead for \"{name}\" added successfully!"
        }), 201

    trigger_background_sync_if_needed()

    page = int(request.args.get('page', 1))
    limit = int(request.args.get('limit', 25))

    conn = get_db()
    cursor = conn.cursor()

    query, params = build_leads_query(request.args)

    # Count total
    count_query = query.replace('SELECT * FROM partitioned_leads', 'SELECT COUNT(*) as total FROM partitioned_leads', 1)
    cursor.execute(count_query, params)
    total_leads = cursor.fetchone()['total']

    if limit > 0:
        offset = (page - 1) * limit
        query += ' LIMIT ? OFFSET ?'
        params.extend([limit, offset])

    cursor.execute(query, params)
    leads = [dict(row) for row in cursor.fetchall()]
    conn.close()

    return jsonify({
        "total": total_leads,
        "page": page,
        "limit": limit,
        "total_pages": (total_leads + limit - 1) // limit if limit > 0 else 1,
        "leads": leads
    })

@app.route('/api/leads/<lead_id>', methods=['GET'])
@require_auth
def get_lead_detail(lead_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM leads WHERE id = ?', (lead_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "Lead not found"}), 404
    
    lead = dict(row)
    
    # Get edits history for this specific lead
    cursor.execute('SELECT * FROM main_edits WHERE lead_id = ? ORDER BY edited_at DESC', (lead_id,))
    lead['edits_history'] = [dict(r) for r in cursor.fetchall()]

    # Get all form submissions / duplicate inquiries for this phone number
    clean_p = clean_phone_number(lead.get('phone_number'))
    duplicate_entries = []
    if clean_p and len(clean_p) >= 8:
        cursor.execute('''
            SELECT id, full_name, phone_number, city, created_time, training_program,
                   sport, package, time_slot, lead_source, lead_stage, detailed_remarks,
                   sales_person, center, pending_amount, call_done, form_name, campaign_name
            FROM leads 
            WHERE phone_number LIKE ? 
            ORDER BY row_index DESC, id DESC
        ''', (f'%{clean_p}%',))
        for r in cursor.fetchall():
            d = dict(r)
            if clean_phone_number(d.get('phone_number')) == clean_p:
                duplicate_entries.append(d)

    lead['duplicate_entries'] = duplicate_entries
    lead['duplicate_count'] = len(duplicate_entries)

    conn.close()
    return jsonify(lead)

@app.route('/api/leads/<lead_id>', methods=['POST'])
@require_auth
def update_lead(lead_id):
    data = request.json or {}
    
    new_stage = (data.get('lead_stage') or data.get('stage') or '').strip()
    notes = data.get('notes', '').strip()
    scheduled_time = data.get('scheduled_time', '').strip()
    amount_paid = float(data.get('amount_paid', 0) or 0)
    sales_person = (data.get('sales_person') or '').strip()
    agent_name = (sales_person if sales_person and sales_person.lower() != 'unassigned' else data.get('agent_name', 'Sales Agent')).strip()

    if not new_stage:
        return jsonify({"error": "Lead stage is mandatory"}), 400

    if not sales_person or sales_person.lower() == 'unassigned':
        return jsonify({"error": "Lead assignment is mandatory. Please select a sales person."}), 400

    if not notes:
        return jsonify({"error": "Lead feedback/remarks are mandatory. Please enter remarks for this lead."}), 400

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute('SELECT * FROM leads WHERE id = ?', (lead_id,))
    curr_lead = cursor.fetchone()
    if not curr_lead:
        conn.close()
        return jsonify({"error": "Lead not found"}), 404

    previous_stage = curr_lead['lead_stage'] or 'New Lead'
    curr_remarks = curr_lead['detailed_remarks'] or ''
    full_name = curr_lead['full_name']
    phone = curr_lead['phone_number']
    city = curr_lead['city']
    
    # Format updated remarks (Chandigarh IST)
    timestamp_str = get_ist_now().strftime("%d-%b %I:%M %p")
    tag_str = f" - {sales_person}" if sales_person and sales_person.lower() != 'unassigned' else ""
    new_remark_entry = f"[{timestamp_str} - {new_stage}{tag_str}]: {notes}"
    updated_remarks = f"{new_remark_entry}\n{curr_remarks}".strip() if curr_remarks else new_remark_entry

    # Prepare reminder info
    reminder_type = ''
    notif_msg = ''
    if new_stage == 'DNP':
        reminder_type = 'DNP'
        clean_phone = phone.replace('p:', '').strip()
        time_display = scheduled_time if scheduled_time else 'as soon as possible'
        notif_msg = f"Please call {clean_phone} ({full_name}) - DNP Callback set for {time_display}"
    elif new_stage == 'Follow Up':
        reminder_type = 'Follow Up'
        clean_phone = phone.replace('p:', '').strip()
        time_display = scheduled_time if scheduled_time else 'today'
        notif_msg = f"Follow-up call with {full_name} ({clean_phone}) scheduled for {time_display}"
    elif new_stage == 'Callback required':
        reminder_type = 'Callback required'
        clean_phone = phone.replace('p:', '').strip()
        time_display = scheduled_time if scheduled_time else 'as soon as possible'
        notif_msg = f"Please call {clean_phone} ({full_name}) - Callback required set for {time_display}"
    elif new_stage == 'Visit Schedule':
        reminder_type = 'Visit Schedule'
        clean_phone = phone.replace('p:', '').strip()
        time_display = scheduled_time if scheduled_time else 'scheduled date'
        notif_msg = f"Demo Session booked for {full_name} ({clean_phone}) at {time_display}"
    elif new_stage in ['Interested', 'Visit Done', 'Area Issue'] and scheduled_time:
        reminder_type = new_stage
        clean_phone = phone.replace('p:', '').strip()
        notif_msg = f"{new_stage} follow-up with {full_name} ({clean_phone}) scheduled for {scheduled_time}"

    now_iso = get_ist_iso()
    today_status_date = (data.get('status_date') or now_iso[:10]).strip()
    sales_person = data.get('sales_person', '').strip()

    # Dynamic insertion of new sales person if not present
    if sales_person and is_valid_sales_person_name(sales_person):
        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sales_person, now_iso))
    elif sales_person and not is_valid_sales_person_name(sales_person) and sales_person.lower() != 'unassigned':
        remarks = f"Note: {sales_person}\n{remarks}".strip()
        sales_person = 'Unassigned'

    package_name = data.get('package', '').strip()
    clean_p = clean_phone_number(phone)

    if new_stage == 'Already Enrolled':
        # Remove customer from leads table in SQLite
        cursor.execute('DELETE FROM leads WHERE id = ?', (lead_id,))
        if clean_p and len(clean_p) >= 8:
            cursor.execute('DELETE FROM leads WHERE clean_phone(phone_number) = ?', (clean_p,))
        # Delete notifications for this lead
        cursor.execute('DELETE FROM notifications WHERE lead_id = ?', (lead_id,))

        # Save edit to main_edits for audit trail
        cursor.execute('''
        INSERT INTO main_edits (
            lead_id, lead_name, phone_number, city, previous_stage, new_stage,
            scheduled_time, amount_paid, notes, edited_by, sales_person, package, edited_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            lead_id, full_name, phone, city, previous_stage, new_stage,
            scheduled_time, amount_paid, notes, agent_name, sales_person or 'Unassigned', package_name, now_iso
        ))
        conn.commit()
        conn.close()

        def async_push_already_enrolled():
            try:
                pg_conn = get_supabase_conn()
                if pg_conn:
                    pg_cur = pg_conn.cursor()
                    pg_cur.execute("DELETE FROM leads WHERE id = %s", (lead_id,))
                    if clean_p and len(clean_p) >= 8:
                        pg_cur.execute("DELETE FROM leads WHERE phone_number LIKE %s", (f'%{clean_p}%',))
                    pg_cur.execute("DELETE FROM notifications WHERE lead_id = %s", (lead_id,))
                    pg_conn.commit()
                    pg_cur.close()
                    pg_conn.close()

                save_edit_to_supabase({
                    "lead_id": lead_id,
                    "lead_name": full_name,
                    "phone_number": phone,
                    "city": city,
                    "previous_stage": previous_stage,
                    "new_stage": new_stage,
                    "scheduled_time": scheduled_time,
                    "amount_paid": amount_paid,
                    "notes": notes,
                    "edited_by": agent_name,
                    "sales_person": sales_person or 'Unassigned',
                    "package": package_name,
                    "edited_at": now_iso
                })
            except Exception as e:
                print("Supabase already enrolled remove warning:", e)

        threading.Thread(target=async_push_already_enrolled, daemon=True).start()

        return jsonify({
            "success": True,
            "removed": True,
            "message": f"Customer {full_name} marked as 'Already Enrolled' and removed from Lead Manager."
        })

    elif new_stage == 'Enrolled':
        cursor.execute('''
        UPDATE leads SET
            lead_stage = ?,
            detailed_remarks = ?,
            sales_person = CASE WHEN ? != '' THEN ? ELSE sales_person END,
            amount_paid = ?,
            package = CASE WHEN ? != '' THEN ? ELSE package END,
            pending_amount = 0.0,
            reminder_time = ?,
            reminder_type = ?,
            call_done = 1,
            payment_date = ?,
            status_date = ?,
            last_updated_at = ?
        WHERE id = ?
        ''', (new_stage, updated_remarks, sales_person, sales_person, amount_paid, package_name, package_name, scheduled_time, reminder_type, today_status_date, today_status_date, now_iso, lead_id))
    elif amount_paid > 0:
        cursor.execute('''
        UPDATE leads SET
            lead_stage = ?,
            detailed_remarks = ?,
            sales_person = CASE WHEN ? != '' THEN ? ELSE sales_person END,
            amount_paid = ?,
            package = CASE WHEN ? != '' THEN ? ELSE package END,
            reminder_time = ?,
            reminder_type = ?,
            call_done = 1,
            payment_date = ?,
            status_date = ?,
            last_updated_at = ?
        WHERE id = ?
        ''', (new_stage, updated_remarks, sales_person, sales_person, amount_paid, package_name, package_name, scheduled_time, reminder_type, today_status_date, today_status_date, now_iso, lead_id))
    else:
        cursor.execute('''
        UPDATE leads SET
            lead_stage = ?,
            detailed_remarks = ?,
            sales_person = CASE WHEN ? != '' THEN ? ELSE sales_person END,
            package = CASE WHEN ? != '' THEN ? ELSE package END,
            reminder_time = ?,
            reminder_type = ?,
            call_done = 1,
            status_date = ?,
            last_updated_at = ?
        WHERE id = ?
        ''', (new_stage, updated_remarks, sales_person, sales_person, package_name, package_name, scheduled_time, reminder_type, today_status_date, now_iso, lead_id))

    # Synchronize call_done, sales_person, status_date and enrollment across other duplicate rows with same phone number
    clean_p = clean_phone_number(phone)
    if clean_p and len(clean_p) >= 8:
        if new_stage == 'Enrolled':
            cursor.execute('''
                UPDATE leads SET
                    call_done = 1,
                    lead_stage = 'Enrolled',
                    amount_paid = ?,
                    pending_amount = 0.0,
                    payment_date = ?,
                    status_date = ?,
                    sales_person = CASE WHEN ? != '' AND ? != 'Unassigned' THEN ? ELSE sales_person END,
                    last_updated_at = ?
                WHERE phone_number LIKE ? AND id != ?
            ''', (amount_paid, today_status_date, today_status_date, sales_person, sales_person, sales_person, now_iso, f'%{clean_p}%', lead_id))
        else:
            cursor.execute('''
                UPDATE leads SET
                    call_done = 1,
                    sales_person = CASE WHEN ? != '' AND ? != 'Unassigned' THEN ? ELSE sales_person END,
                    status_date = ?,
                    last_updated_at = ?
                WHERE phone_number LIKE ? AND id != ?
            ''', (sales_person, sales_person, sales_person, today_status_date, now_iso, f'%{clean_p}%', lead_id))

    # Insert into main_edits table (Dedicated sheet representation for all edits)
    cursor.execute('''
    INSERT INTO main_edits (
        lead_id, lead_name, phone_number, city, previous_stage, new_stage,
        scheduled_time, amount_paid, notes, edited_by, sales_person, package, edited_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        lead_id, full_name, phone, city, previous_stage, new_stage,
        scheduled_time, amount_paid, notes, agent_name, sales_person or 'Unassigned', package_name, now_iso
    ))

    # Create notification if reminder is scheduled
    if reminder_type and scheduled_time:
        cursor.execute('''
        INSERT INTO notifications (
            lead_id, lead_name, phone_number, reminder_type, scheduled_time,
            message, is_completed, is_dismissed, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?)
        ''', (lead_id, full_name, phone, reminder_type, scheduled_time, notif_msg, now_iso))

    conn.commit()
    conn.close()

    def async_push_to_db():
        try:
            save_lead_to_supabase({
                "id": lead_id,
                "full_name": full_name,
                "phone_number": phone,
                "city": city,
                "lead_stage": new_stage,
                "detailed_remarks": updated_remarks,
                "amount_paid": amount_paid,
                "pending_amount": 0.0 if new_stage == 'Enrolled' else (curr_lead['pending_amount'] if curr_lead else 0.0),
                "sales_person": sales_person or (curr_lead['sales_person'] if curr_lead else 'Unassigned'),
                "package": package_name,
                "reminder_time": scheduled_time,
                "reminder_type": reminder_type,
                "call_done": 1,
                "payment_date": today_status_date if (new_stage == 'Enrolled' or amount_paid > 0) else (curr_lead['payment_date'] if curr_lead else ''),
                "status_date": today_status_date,
                "last_updated_at": now_iso
            })
            save_edit_to_supabase({
                "lead_id": lead_id,
                "lead_name": full_name,
                "phone_number": phone,
                "city": city,
                "previous_stage": previous_stage,
                "new_stage": new_stage,
                "scheduled_time": scheduled_time,
                "amount_paid": amount_paid,
                "notes": notes,
                "edited_by": agent_name,
                "sales_person": sales_person or 'Unassigned',
                "package": package_name,
                "edited_at": now_iso
            })
            if sales_person and sales_person.lower() != 'unassigned':
                save_sales_person_to_supabase(sales_person)
            if reminder_type and scheduled_time:
                save_notification_to_supabase({
                    "lead_id": lead_id,
                    "lead_name": full_name,
                    "phone_number": phone,
                    "reminder_type": reminder_type,
                    "scheduled_time": scheduled_time,
                    "message": notif_msg,
                    "created_at": now_iso
                })
        except Exception as e:
            print("Supabase lead update push warning:", e)

    threading.Thread(target=async_push_to_db, daemon=True).start()

    return jsonify({
        "success": True,
        "message": f"Lead {full_name} updated to '{new_stage}'",
        "notification_scheduled": bool(notif_msg),
        "status_date": today_status_date,
        "last_updated_at": now_iso
    })

@app.route('/api/leads/bulk-assign', methods=['POST'])
@require_auth
def bulk_assign_leads():
    data = request.json or {}
    lead_ids = data.get('lead_ids', [])
    sales_person = data.get('sales_person', '').strip()

    if not lead_ids or not isinstance(lead_ids, list):
        return jsonify({"error": "No leads selected"}), 400
    if not sales_person:
        return jsonify({"error": "No team member selected"}), 400

    conn = get_db()
    cursor = conn.cursor()
    now_iso = get_ist_iso()

    # Register member in sales_persons if new and valid
    if sales_person.lower() != 'unassigned' and is_valid_sales_person_name(sales_person):
        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sales_person, now_iso))

    placeholders = ','.join(['?'] * len(lead_ids))
    cursor.execute(f"SELECT id, full_name, phone_number, city, lead_stage, sales_person FROM leads WHERE id IN ({placeholders})", lead_ids)
    leads_to_update = [dict(r) for r in cursor.fetchall()]

    if not leads_to_update:
        conn.close()
        return jsonify({"error": "Selected leads not found"}), 404

    cursor.execute(f'''
        UPDATE leads 
        SET sales_person = ?, last_updated_at = ?
        WHERE id IN ({placeholders})
    ''', [sales_person, now_iso] + lead_ids)

    # Also synchronize all duplicate entries sharing the same phone numbers
    for l in leads_to_update:
        raw_p = l.get('phone_number', '')
        cp = clean_phone_number(raw_p)
        if cp and len(cp) >= 8:
            cursor.execute('''
                UPDATE leads 
                SET sales_person = ?, last_updated_at = ?
                WHERE phone_number LIKE ?
            ''', (sales_person, now_iso, f'%{cp}%'))

    agent_name = g.user.get('email', 'Admin') if hasattr(g, 'user') and g.user else 'Admin'
    for l in leads_to_update:
        cursor.execute('''
            INSERT INTO main_edits (
                lead_id, lead_name, phone_number, city, previous_stage, new_stage,
                scheduled_time, amount_paid, notes, edited_by, sales_person, package, edited_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            l['id'], l['full_name'], l['phone_number'], l['city'],
            l['lead_stage'] or 'New Lead', l['lead_stage'] or 'New Lead',
            '', 0.0, f"Assigned to {sales_person} (Bulk Assignment)",
            agent_name, sales_person, '', now_iso
        ))

    conn.commit()
    conn.close()

    def async_push_bulk_to_db():
        try:
            if sales_person and sales_person.lower() != 'unassigned':
                save_sales_person_to_supabase(sales_person)

            supabase_leads = []
            supabase_edits = []
            for l in leads_to_update:
                supabase_leads.append({
                    "id": l['id'],
                    "full_name": l['full_name'],
                    "phone_number": l['phone_number'],
                    "city": l['city'],
                    "sales_person": sales_person,
                    "last_updated_at": now_iso
                })
                supabase_edits.append({
                    "lead_id": l['id'],
                    "lead_name": l['full_name'],
                    "phone_number": l['phone_number'],
                    "city": l['city'],
                    "previous_stage": l['lead_stage'] or 'New Lead',
                    "new_stage": l['lead_stage'] or 'New Lead',
                    "scheduled_time": '',
                    "amount_paid": 0.0,
                    "notes": f"Bulk assigned to {sales_person}",
                    "edited_by": agent_name,
                    "sales_person": sales_person,
                    "package": '',
                    "edited_at": now_iso
                })
            save_batch_leads_to_supabase(supabase_leads)
            save_batch_edits_to_supabase(supabase_edits)
        except Exception as e:
            print("Supabase bulk assignment push notice:", e)

    threading.Thread(target=async_push_bulk_to_db, daemon=True).start()

    return jsonify({
        "success": True,
        "count": len(leads_to_update),
        "sales_person": sales_person,
        "message": f"Successfully assigned {len(leads_to_update)} leads to {sales_person}"
    })

@app.route('/api/stats', methods=['GET'])
@require_auth
def get_stats():
    conn = get_db()
    cursor = conn.cursor()

    base_cte = '''
    WITH partitioned_leads AS (
        SELECT 
            leads.*,
            MAX(CASE WHEN call_done = 1 OR (lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '') THEN 1 ELSE 0 END) 
                OVER (PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END) as any_call_done,
            ROW_NUMBER() OVER (
                PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END
                ORDER BY 
                    CASE WHEN COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END DESC,
                    COALESCE(amount_paid, 0) DESC,
                    CASE WHEN sales_person IS NOT NULL AND TRIM(sales_person) != '' AND LOWER(TRIM(sales_person)) != 'unassigned' THEN 1 ELSE 0 END DESC,
                    CASE WHEN call_done = 1 THEN 1 ELSE 0 END DESC,
                    CASE WHEN lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '' THEN 1 ELSE 0 END DESC,
                    row_index DESC, 
                    id DESC
            ) as rn
        FROM leads
    )
    '''

    where_sql, params = build_lead_filter_sql(request.args)
    base_where = "WHERE rn = 1 AND (lead_stage IS NULL OR lead_stage != 'Already Enrolled')"
    if where_sql:
        base_where += ' AND ' + where_sql

    date_preset = request.args.get('date_preset', 'all').strip().lower()
    start_date = request.args.get('start_date', '').strip()
    end_date = request.args.get('end_date', '').strip()
    today_dt = datetime.now()
    if date_preset == 'today':
        start_date = today_dt.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset == 'yesterday':
        from datetime import timedelta
        yest = today_dt - timedelta(days=1)
        start_date = yest.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset == 'last_7_days':
        from datetime import timedelta
        start_date = (today_dt - timedelta(days=6)).strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'last_30_days':
        from datetime import timedelta
        start_date = (today_dt - timedelta(days=29)).strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'this_month':
        start_date = today_dt.strftime('%Y-%m-01')
        end_date = today_dt.strftime('%Y-%m-%d')

    rev_params = []
    if start_date and end_date:
        rev_expr = '''SUM(CASE 
            WHEN (COALESCE(amount_paid, 0) > 0 OR lead_stage = 'Enrolled') 
                 AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) >= ?
                 AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) <= ?
            THEN COALESCE(amount_paid, 0) ELSE 0 END) as total_revenue'''
        rev_params = [start_date, end_date]
    elif start_date:
        rev_expr = '''SUM(CASE 
            WHEN (COALESCE(amount_paid, 0) > 0 OR lead_stage = 'Enrolled') 
                 AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) >= ?
            THEN COALESCE(amount_paid, 0) ELSE 0 END) as total_revenue'''
        rev_params = [start_date]
    elif end_date:
        rev_expr = '''SUM(CASE 
            WHEN (COALESCE(amount_paid, 0) > 0 OR lead_stage = 'Enrolled') 
                 AND norm_date(COALESCE(NULLIF(payment_date, ''), created_time)) <= ?
            THEN COALESCE(amount_paid, 0) ELSE 0 END) as total_revenue'''
        rev_params = [end_date]
    else:
        rev_expr = '''SUM(CASE 
            WHEN (lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0)
            THEN COALESCE(amount_paid, 0) ELSE 0 END) as total_revenue'''

    query = f'''
    {base_cte}
    SELECT 
        COUNT(*) as total,
        SUM(CASE WHEN any_call_done = 1 THEN 1 ELSE 0 END) as calls_done,
        SUM(CASE WHEN any_call_done = 0 THEN 1 ELSE 0 END) as uncontacted,
        SUM(CASE WHEN lead_stage = 'Follow Up' THEN 1 ELSE 0 END) as follow_up_count,
        SUM(CASE WHEN lead_stage = 'DNP' THEN 1 ELSE 0 END) as dnp_count,
        SUM(CASE WHEN lead_stage = 'Callback required' THEN 1 ELSE 0 END) as callback_required_count,
        SUM(CASE WHEN lead_stage = 'Visit Schedule' THEN 1 ELSE 0 END) as demo_booked_count,
        SUM(CASE WHEN lead_stage = 'Enrolled' THEN 1 ELSE 0 END) as enrolled_count,
        SUM(CASE WHEN lead_stage = 'Not Interested' THEN 1 ELSE 0 END) as not_interested_count,
        SUM(CASE WHEN lead_stage = 'Area Issue' THEN 1 ELSE 0 END) as area_issue_count,
        SUM(CASE WHEN lead_stage = 'Interested' THEN 1 ELSE 0 END) as interested_count,
        SUM(CASE WHEN lead_stage = 'Visit Done' THEN 1 ELSE 0 END) as visit_done_count,
        SUM(CASE WHEN lead_stage = 'Already Enrolled' THEN 1 ELSE 0 END) as already_enrolled_count,
        SUM(CASE WHEN lead_stage = 'Wrong Number' THEN 1 ELSE 0 END) as wrong_number_count,
        SUM(CASE WHEN lead_stage = 'Out of Service' THEN 1 ELSE 0 END) as out_of_service_count,
        SUM(CASE WHEN lead_stage = 'Switch Off' THEN 1 ELSE 0 END) as switch_off_count,
        {rev_expr},
        SUM(COALESCE(pending_amount, 0)) as total_pending
    FROM partitioned_leads
    {base_where}
    '''
    cursor.execute(query, rev_params + params)
    stat_row = cursor.fetchone()

    total = (stat_row['total'] or 0) if stat_row else 0
    calls_done = (stat_row['calls_done'] or 0) if stat_row else 0
    uncontacted = (stat_row['uncontacted'] or 0) if stat_row else 0
    total_revenue = (stat_row['total_revenue'] or 0.0) if stat_row else 0.0
    total_pending = (stat_row['total_pending'] or 0.0) if stat_row else 0.0

    today_ist = get_ist_now().strftime('%Y-%m-%d')
    cursor.execute('''
        SELECT COUNT(DISTINCT phone_number) as active_notifs 
        FROM notifications 
        WHERE is_completed = 0 AND is_dismissed = 0 AND (scheduled_time LIKE ? OR substr(scheduled_time, 1, 10) = ?)
    ''', (f"{today_ist}%", today_ist))
    active_notifs = cursor.fetchone()['active_notifs']

    cursor.execute('SELECT COUNT(*) as total_edits FROM main_edits')
    total_edits = cursor.fetchone()['total_edits']

    src_query = f'''
    {base_cte}
    SELECT COALESCE(lead_source, "Home Training") as src, COUNT(*) as cnt 
    FROM partitioned_leads
    {base_where}
    GROUP BY src
    '''
    cursor.execute(src_query, params)
    source_counts = {row['src']: row['cnt'] for row in cursor.fetchall()}

    conn.close()

    return jsonify({
        "total_leads": total,
        "calls_done": calls_done,
        "uncontacted": uncontacted,
        "dnp_count": (stat_row['dnp_count'] or 0) if stat_row else 0,
        "follow_up_count": (stat_row['follow_up_count'] or 0) if stat_row else 0,
        "callback_required_count": (stat_row['callback_required_count'] or 0) if stat_row else 0,
        "demo_booked_count": (stat_row['demo_booked_count'] or 0) if stat_row else 0,
        "enrolled_count": (stat_row['enrolled_count'] or 0) if stat_row else 0,
        "not_interested_count": (stat_row['not_interested_count'] or 0) if stat_row else 0,
        "area_issue_count": (stat_row['area_issue_count'] or 0) if stat_row else 0,
        "interested_count": (stat_row['interested_count'] or 0) if stat_row else 0,
        "visit_done_count": (stat_row['visit_done_count'] or 0) if stat_row else 0,
        "already_enrolled_count": (stat_row['already_enrolled_count'] or 0) if stat_row else 0,
        "wrong_number_count": (stat_row['wrong_number_count'] or 0) if stat_row else 0,
        "out_of_service_count": (stat_row['out_of_service_count'] or 0) if stat_row else 0,
        "switch_off_count": (stat_row['switch_off_count'] or 0) if stat_row else 0,
        "total_revenue": total_revenue,
        "total_pending": total_pending,
        "active_notifications": active_notifs,
        "total_edits": total_edits,
        "source_counts": source_counts
    })

@app.route('/api/visits', methods=['GET'])
@require_auth
def get_visits():
    user_obj = request.current_user
    conn = get_db()
    try:
        cursor = conn.cursor()
        where_clauses = ["(l.lead_stage IN ('Visit Schedule', 'Visit Done') OR l.reminder_type IN ('Visit Schedule', 'Visit Done'))"]
        params = []

        if user_obj.is_super_admin:
            org_filter = request.args.get('organisation', '').strip()
            if org_filter and org_filter.lower() != 'all':
                where_clauses.append("LOWER(COALESCE(NULLIF(TRIM(l.organisation), ''), 'Lead Care')) = ?")
                params.append(org_filter.lower())
        else:
            user_org = (user_obj.get('organisation') or 'Lead Care').strip()
            where_clauses.append("LOWER(COALESCE(NULLIF(TRIM(l.organisation), ''), 'Lead Care')) = ?")
            params.append(user_org.lower())

        if not user_obj.is_admin and user_obj.sales_person_name:
            where_clauses.append("LOWER(TRIM(COALESCE(l.sales_person, ''))) = ?")
            params.append(user_obj.sales_person_name.strip().lower())

        sp_filter = request.args.get('sales_person', '').strip()
        if sp_filter and sp_filter.lower() != 'all':
            where_clauses.append("LOWER(TRIM(COALESCE(l.sales_person, ''))) = ?")
            params.append(sp_filter.lower())

        where_sql = ' AND '.join(where_clauses)
        cursor.execute(f'''
            SELECT l.*,
                   (SELECT n.scheduled_time FROM notifications n
                    WHERE n.lead_id = l.id AND n.reminder_type IN ('Visit Schedule', 'Visit Done')
                    ORDER BY n.id DESC LIMIT 1) as notif_scheduled_time
            FROM leads l
            WHERE {where_sql}
            ORDER BY COALESCE(NULLIF(l.reminder_time, ''), NULLIF(l.status_date, ''), l.created_time) ASC, l.id DESC
        ''', params)
        rows = [dict(r) for r in cursor.fetchall()]

        visits = []
        for r in rows:
            raw_sched = (r.get('reminder_time') or r.get('notif_scheduled_time') or '').strip()
            visit_date = ''
            visit_time = ''
            if raw_sched:
                m_date = re.search(r'(\d{4}-\d{2}-\d{2})', raw_sched)
                if m_date:
                    visit_date = m_date.group(1)
                m_time = re.search(r'(\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?)', raw_sched)
                if m_time:
                    t_str = m_time.group(1).strip()
                    if 'am' not in t_str.lower() and 'pm' not in t_str.lower():
                        try:
                            hh, mm = map(int, t_str.split(':'))
                            ampm = 'AM' if hh < 12 else 'PM'
                            hh12 = hh % 12 or 12
                            t_str = f"{hh12:02d}:{mm:02d} {ampm}"
                        except Exception:
                            pass
                    visit_time = t_str.upper()

            if not visit_date:
                visit_date = normalize_date_str(r.get('status_date') or r.get('created_time') or '') or get_ist_now().strftime('%Y-%m-%d')
            if not visit_time:
                visit_time = 'Time TBD'

            r['visit_date'] = visit_date
            r['visit_time'] = visit_time
            visits.append(r)

        return jsonify({"visits": visits, "total": len(visits)})
    finally:
        conn.close()

@app.route('/api/analytics', methods=['GET'])
@require_auth
def get_analytics():
    conn = get_db()
    cursor = conn.cursor()

    base_cte = '''
    WITH partitioned_leads AS (
        SELECT 
            leads.*,
            MAX(CASE WHEN call_done = 1 OR (lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '') THEN 1 ELSE 0 END) 
                OVER (PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END) as any_call_done,
            ROW_NUMBER() OVER (
                PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END
                ORDER BY 
                    CASE WHEN COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END DESC,
                    COALESCE(amount_paid, 0) DESC,
                    CASE WHEN sales_person IS NOT NULL AND TRIM(sales_person) != '' AND LOWER(TRIM(sales_person)) != 'unassigned' THEN 1 ELSE 0 END DESC,
                    CASE WHEN call_done = 1 THEN 1 ELSE 0 END DESC,
                    CASE WHEN lead_stage IS NOT NULL AND lead_stage != 'New Lead' AND lead_stage != '' THEN 1 ELSE 0 END DESC,
                    row_index DESC, 
                    id DESC
            ) as rn
        FROM leads
    )
    '''

    where_sql, params = build_lead_filter_sql(request.args)
    base_where = "WHERE rn = 1 AND (lead_stage IS NULL OR lead_stage != 'Already Enrolled')"
    if where_sql:
        base_where += ' AND ' + where_sql

    date_preset = request.args.get('date_preset', 'last_7_days').strip().lower()
    start_date = request.args.get('start_date', '').strip()
    end_date = request.args.get('end_date', '').strip()
    today_dt = get_ist_now()

    from datetime import timedelta
    if date_preset == 'today':
        start_date = today_dt.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset == 'yesterday':
        yest = today_dt - timedelta(days=1)
        start_date = yest.strftime('%Y-%m-%d')
        end_date = start_date
    elif date_preset == 'last_7_days':
        start_date = (today_dt - timedelta(days=6)).strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'last_14_days':
        start_date = (today_dt - timedelta(days=13)).strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'last_30_days':
        start_date = (today_dt - timedelta(days=29)).strftime('%Y-%m-%d')
        end_date = today_dt.strftime('%Y-%m-%d')
    elif date_preset == 'this_month':
        start_date = today_dt.strftime('%Y-%m-01')
        end_date = today_dt.strftime('%Y-%m-%d')

    # 1. Summary KPIs
    kpi_query = f'''
    {base_cte}
    SELECT 
        COUNT(*) as total_leads,
        SUM(CASE WHEN any_call_done = 1 THEN 1 ELSE 0 END) as calls_done,
        SUM(CASE WHEN any_call_done = 0 THEN 1 ELSE 0 END) as uncontacted,
        SUM(CASE WHEN lead_stage = 'DNP' THEN 1 ELSE 0 END) as dnp_count,
        SUM(CASE WHEN lead_stage IN ('Follow Up', 'Follow-up') THEN 1 ELSE 0 END) as follow_up_count,
        SUM(CASE WHEN lead_stage = 'Callback required' THEN 1 ELSE 0 END) as callback_required_count,
        SUM(CASE WHEN lead_stage = 'Visit Schedule' THEN 1 ELSE 0 END) as demo_booked_count,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled_count,
        SUM(CASE WHEN lead_stage = 'Not Interested' THEN 1 ELSE 0 END) as not_interested_count,
        SUM(CASE WHEN lead_stage IN ('Invalid', 'Wrong Number', 'Out of Service', 'Switch Off') THEN 1 ELSE 0 END) as invalid_count,
        SUM(COALESCE(amount_paid, 0)) as total_revenue,
        SUM(COALESCE(pending_amount, 0)) as total_pending
    FROM partitioned_leads
    {base_where}
    '''
    cursor.execute(kpi_query, params)
    kpi_row = cursor.fetchone()

    total_leads = (kpi_row['total_leads'] or 0) if kpi_row else 0
    calls_done = (kpi_row['calls_done'] or 0) if kpi_row else 0
    uncontacted = (kpi_row['uncontacted'] or 0) if kpi_row else 0
    dnp_count = (kpi_row['dnp_count'] or 0) if kpi_row else 0
    follow_up_count = (kpi_row['follow_up_count'] or 0) if kpi_row else 0
    callback_required_count = (kpi_row['callback_required_count'] or 0) if kpi_row else 0
    demo_booked_count = (kpi_row['demo_booked_count'] or 0) if kpi_row else 0
    enrolled_count = (kpi_row['enrolled_count'] or 0) if kpi_row else 0
    not_interested_count = (kpi_row['not_interested_count'] or 0) if kpi_row else 0
    invalid_count = (kpi_row['invalid_count'] or 0) if kpi_row else 0
    total_revenue = float(kpi_row['total_revenue'] or 0.0) if kpi_row else 0.0
    total_pending = float(kpi_row['total_pending'] or 0.0) if kpi_row else 0.0

    conv_rate = round((enrolled_count / total_leads * 100), 1) if total_leads > 0 else 0.0
    contact_rate = round((calls_done / total_leads * 100), 1) if total_leads > 0 else 0.0
    demo_rate = round((demo_booked_count / total_leads * 100), 1) if total_leads > 0 else 0.0
    dnp_rate = round((dnp_count / total_leads * 100), 1) if total_leads > 0 else 0.0

    # 2. Daily Trend Query
    daily_query = f'''
    {base_cte}
    SELECT 
        norm_date(created_time) as lead_date,
        COUNT(*) as total_added,
        SUM(CASE WHEN any_call_done = 1 THEN 1 ELSE 0 END) as contacted,
        SUM(CASE WHEN any_call_done = 0 THEN 1 ELSE 0 END) as uncalled,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled,
        SUM(CASE WHEN lead_stage = 'DNP' THEN 1 ELSE 0 END) as dnp,
        SUM(CASE WHEN lead_stage IN ('Follow Up', 'Follow-up', 'Callback required') THEN 1 ELSE 0 END) as follow_up,
        SUM(CASE WHEN lead_stage = 'Visit Schedule' THEN 1 ELSE 0 END) as demos,
        SUM(CASE WHEN lead_stage = 'Visit Done' THEN 1 ELSE 0 END) as visit_done,
        SUM(CASE WHEN lead_stage != 'Visit Done' THEN 1 ELSE 0 END) as not_visited,
        SUM(CASE WHEN lead_stage IN ('Not Interested', 'Area Issue', 'Wrong Number', 'Out of Service', 'Switch Off') THEN 1 ELSE 0 END) as not_interested,
        SUM(COALESCE(amount_paid, 0)) as revenue
    FROM partitioned_leads
    {base_where}
    GROUP BY lead_date
    HAVING lead_date IS NOT NULL AND lead_date != ''
    ORDER BY lead_date ASC
    '''
    cursor.execute(daily_query, params)
    daily_rows = [dict(r) for r in cursor.fetchall()]

    daily_map = {}
    if start_date and end_date:
        try:
            curr_dt = datetime.strptime(start_date, '%Y-%m-%d')
            end_dt = datetime.strptime(end_date, '%Y-%m-%d')
            while curr_dt <= end_dt:
                d_str = curr_dt.strftime('%Y-%m-%d')
                daily_map[d_str] = {
                    "date": d_str,
                    "day_label": curr_dt.strftime('%d %b'),
                    "day_name": curr_dt.strftime('%a'),
                    "total_added": 0,
                    "contacted": 0,
                    "uncalled": 0,
                    "enrolled": 0,
                    "dnp": 0,
                    "follow_up": 0,
                    "demos": 0,
                    "visit_done": 0,
                    "not_visited": 0,
                    "not_interested": 0,
                    "revenue": 0.0
                }
                curr_dt += timedelta(days=1)
        except Exception:
            pass

    for r in daily_rows:
        d = r['lead_date']
        if d in daily_map:
            daily_map[d]["total_added"] = r['total_added'] or 0
            daily_map[d]["contacted"] = r['contacted'] or 0
            daily_map[d]["uncalled"] = r['uncalled'] or 0
            daily_map[d]["enrolled"] = r['enrolled'] or 0
            daily_map[d]["dnp"] = r['dnp'] or 0
            daily_map[d]["follow_up"] = r['follow_up'] or 0
            daily_map[d]["demos"] = r['demos'] or 0
            daily_map[d]["visit_done"] = r['visit_done'] or 0
            daily_map[d]["not_visited"] = r['not_visited'] or 0
            daily_map[d]["not_interested"] = r['not_interested'] or 0
            daily_map[d]["revenue"] = float(r['revenue'] or 0.0)
        else:
            try:
                dt = datetime.strptime(d, '%Y-%m-%d')
                lbl = dt.strftime('%d %b')
                day_name = dt.strftime('%a')
            except Exception:
                lbl = d
                day_name = ''
            daily_map[d] = {
                "date": d,
                "day_label": lbl,
                "day_name": day_name,
                "total_added": r['total_added'] or 0,
                "contacted": r['contacted'] or 0,
                "uncalled": r['uncalled'] or 0,
                "enrolled": r['enrolled'] or 0,
                "dnp": r['dnp'] or 0,
                "follow_up": r['follow_up'] or 0,
                "demos": r['demos'] or 0,
                "visit_done": r['visit_done'] or 0,
                "not_visited": r['not_visited'] or 0,
                "not_interested": r['not_interested'] or 0,
                "revenue": float(r['revenue'] or 0.0)
            }

    daily_trend = sorted(list(daily_map.values()), key=lambda x: x['date'])
    num_days = len(daily_trend) if daily_trend else 1
    avg_daily_leads = round(total_leads / num_days, 1)

    # 3. Stage Breakdown
    stage_query = f'''
    {base_cte}
    SELECT 
        CASE 
            WHEN lead_stage IS NULL OR TRIM(lead_stage) = '' OR lead_stage = 'New Lead' THEN 'New / Uncontacted'
            ELSE lead_stage 
        END as stage_name,
        COUNT(*) as count,
        SUM(COALESCE(amount_paid, 0)) as revenue
    FROM partitioned_leads
    {base_where}
    GROUP BY stage_name
    ORDER BY count DESC
    '''
    cursor.execute(stage_query, params)
    stage_rows = []
    STAGE_COLORS = {
        'New / Uncontacted': '#94a3b8',
        'DNP': '#f59e0b',
        'Follow Up': '#3b82f6',
        'Callback required': '#0284c7',
        'Visit Schedule': '#8b5cf6',
        'Enrolled': '#10b981',
        'Not Interested': '#ef4444',
        'Area Issue': '#f97316',
        'Interested': '#06b6d4',
        'Visit Done': '#14b8a6',
        'Wrong Number': '#64748b',
        'Out of Service': '#64748b',
        'Switch Off': '#64748b'
    }
    for r in cursor.fetchall():
        s_name = r['stage_name']
        cnt = r['count'] or 0
        pct = round(cnt / total_leads * 100, 1) if total_leads > 0 else 0.0
        stage_rows.append({
            "stage": s_name,
            "count": cnt,
            "percentage": pct,
            "revenue": float(r['revenue'] or 0.0),
            "color": STAGE_COLORS.get(s_name, '#6366f1')
        })

    # 4. Sales Person Performance Leaderboard
    sales_query = f'''
    {base_cte}
    SELECT 
        COALESCE(NULLIF(TRIM(sales_person), ''), 'Unassigned') as agent_name,
        COUNT(*) as total_assigned,
        SUM(CASE WHEN any_call_done = 1 THEN 1 ELSE 0 END) as calls_done,
        SUM(CASE WHEN lead_stage = 'DNP' THEN 1 ELSE 0 END) as dnp,
        SUM(CASE WHEN lead_stage IN ('Follow Up', 'Follow-up') THEN 1 ELSE 0 END) as followups,
        SUM(CASE WHEN lead_stage = 'Visit Schedule' THEN 1 ELSE 0 END) as demos,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled,
        SUM(COALESCE(amount_paid, 0)) as revenue
    FROM partitioned_leads
    {base_where}
    GROUP BY agent_name
    ORDER BY enrolled DESC, total_assigned DESC
    '''
    cursor.execute(sales_query, params)
    sales_rows = []
    for r in cursor.fetchall():
        tot_assigned = r['total_assigned'] or 0
        enr = r['enrolled'] or 0
        c_rate = round(enr / tot_assigned * 100, 1) if tot_assigned > 0 else 0.0
        sales_rows.append({
            "name": r['agent_name'],
            "total_assigned": tot_assigned,
            "calls_done": r['calls_done'] or 0,
            "dnp": r['dnp'] or 0,
            "followups": r['followups'] or 0,
            "demos": r['demos'] or 0,
            "enrolled": enr,
            "conversion_rate": c_rate,
            "revenue": float(r['revenue'] or 0.0)
        })

    # 5. Lead Source / Type Breakdown
    src_query = f'''
    {base_cte}
    SELECT 
        COALESCE(NULLIF(TRIM(lead_source), ''), 'Meta Ad / Direct') as src_name,
        COUNT(*) as total,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled,
        SUM(COALESCE(amount_paid, 0)) as revenue
    FROM partitioned_leads
    {base_where}
    GROUP BY src_name
    ORDER BY total DESC
    '''
    cursor.execute(src_query, params)
    source_rows = []
    for r in cursor.fetchall():
        tot = r['total'] or 0
        enr = r['enrolled'] or 0
        source_rows.append({
            "source": r['src_name'],
            "total": tot,
            "enrolled": enr,
            "conversion_rate": round(enr / tot * 100, 1) if tot > 0 else 0.0,
            "revenue": float(r['revenue'] or 0.0)
        })

    # 6. City Breakdown
    city_query = f'''
    {base_cte}
    SELECT 
        COALESCE(NULLIF(TRIM(city), ''), 'Unknown') as city_name,
        COUNT(*) as total,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled,
        SUM(COALESCE(amount_paid, 0)) as revenue
    FROM partitioned_leads
    {base_where}
    GROUP BY city_name
    ORDER BY total DESC
    LIMIT 12
    '''
    cursor.execute(city_query, params)
    city_rows = []
    for r in cursor.fetchall():
        tot = r['total'] or 0
        enr = r['enrolled'] or 0
        city_rows.append({
            "city": r['city_name'],
            "total": tot,
            "enrolled": enr,
            "conversion_rate": round(enr / tot * 100, 1) if tot > 0 else 0.0,
            "revenue": float(r['revenue'] or 0.0)
        })

    # 7. Centers Breakdown
    center_query = f'''
    {base_cte}
    SELECT 
        COALESCE(NULLIF(TRIM(center), ''), 'General / Unspecified') as center_name,
        COUNT(*) as total,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled,
        SUM(COALESCE(amount_paid, 0)) as revenue
    FROM partitioned_leads
    {base_where}
    GROUP BY center_name
    ORDER BY total DESC
    LIMIT 12
    '''
    cursor.execute(center_query, params)
    center_rows = []
    for r in cursor.fetchall():
        tot = r['total'] or 0
        enr = r['enrolled'] or 0
        center_rows.append({
            "center": r['center_name'],
            "total": tot,
            "enrolled": enr,
            "revenue": float(r['revenue'] or 0.0)
        })

    # 8. Sports Breakdown
    sport_query = f'''
    {base_cte}
    SELECT 
        COALESCE(NULLIF(TRIM(sport), ''), NULLIF(TRIM(training_program), ''), 'General / Other') as sport_name,
        COUNT(*) as total,
        SUM(CASE WHEN lead_stage = 'Enrolled' OR COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END) as enrolled,
        SUM(COALESCE(amount_paid, 0)) as revenue
    FROM partitioned_leads
    {base_where}
    GROUP BY sport_name
    ORDER BY total DESC
    LIMIT 12
    '''
    cursor.execute(sport_query, params)
    sport_rows = []
    for r in cursor.fetchall():
        tot = r['total'] or 0
        enr = r['enrolled'] or 0
        sport_rows.append({
            "sport": r['sport_name'],
            "total": tot,
            "enrolled": enr,
            "conversion_rate": round(enr / tot * 100, 1) if tot > 0 else 0.0,
            "revenue": float(r['revenue'] or 0.0)
        })

    conn.close()

    return jsonify({
        "success": True,
        "kpis": {
            "total_leads": total_leads,
            "calls_done": calls_done,
            "uncontacted": uncontacted,
            "dnp_count": dnp_count,
            "follow_up_count": follow_up_count,
            "demo_booked_count": demo_booked_count,
            "enrolled_count": enrolled_count,
            "not_interested_count": not_interested_count,
            "invalid_count": invalid_count,
            "total_revenue": total_revenue,
            "total_pending": total_pending,
            "conversion_rate": conv_rate,
            "contact_rate": contact_rate,
            "demo_rate": demo_rate,
            "dnp_rate": dnp_rate,
            "avg_daily_leads": avg_daily_leads,
            "days_count": num_days
        },
        "daily_trend": daily_trend,
        "stages_breakdown": stage_rows,
        "sales_performance": sales_rows,
        "sources_breakdown": source_rows,
        "cities_breakdown": city_rows,
        "centers_breakdown": center_rows,
        "sports_breakdown": sport_rows,
        "active_filters": {
            "date_preset": date_preset,
            "start_date": start_date,
            "end_date": end_date,
            "city": request.args.get('city', 'all'),
            "sport": request.args.get('sport', request.args.get('program', 'all')),
            "source": request.args.get('source', 'all'),
            "sales_person": request.args.get('sales_person', 'all'),
            "center": request.args.get('center', '')
        }
    })

@app.route('/api/notifications', methods=['GET'])
@require_auth
def get_notifications():
    date_filter = request.args.get('date', 'today').strip().lower()
    today_ist = get_ist_now().strftime('%Y-%m-%d')

    conn = get_db()
    cursor = conn.cursor()

    where_date = ""
    date_params = []
    if date_filter == 'today':
        where_date = " AND (n.scheduled_time LIKE ? OR substr(n.scheduled_time, 1, 10) = ?)"
        date_params = [f"{today_ist}%", today_ist]
    elif date_filter == 'overdue':
        where_date = " AND substr(n.scheduled_time, 1, 10) < ? AND n.is_completed = 0"
        date_params = [today_ist]
    elif date_filter == 'upcoming':
        where_date = " AND substr(n.scheduled_time, 1, 10) > ?"
        date_params = [today_ist]
    elif date_filter == 'all':
        where_date = ""
        date_params = []
    else:
        # Default to today
        where_date = " AND (n.scheduled_time LIKE ? OR substr(n.scheduled_time, 1, 10) = ?)"
        date_params = [f"{today_ist}%", today_ist]

    user = getattr(request, 'current_user', None)
    sp_filter_clause = ""
    sp_params = []
    if user and not getattr(user, 'is_admin', True):
        assigned_sp = getattr(user, 'sales_person_name', '') or getattr(user, 'name', '') or ''
        if assigned_sp:
            sp_filter_clause = " AND LOWER(TRIM(COALESCE(NULLIF(l.sales_person, ''), NULLIF(lp.sales_person, ''), 'Unassigned'))) = LOWER(TRIM(?))"
            sp_params = [assigned_sp]
        else:
            sp_filter_clause = " AND 1 = 0"

    query = f'''
    WITH distinct_notifs AS (
        SELECT 
            n.*,
            ROW_NUMBER() OVER (
                PARTITION BY n.phone_number, n.scheduled_time
                ORDER BY n.is_completed ASC, n.id DESC
            ) as rn
        FROM notifications n
        WHERE n.is_dismissed = 0 {where_date}
    )
    SELECT 
        n.*,
        COALESCE(NULLIF(l.sales_person, ''), NULLIF(lp.sales_person, ''), 'Unassigned') AS sales_person,
        COALESCE(NULLIF(l.lead_stage, ''), NULLIF(lp.lead_stage, ''), n.reminder_type, 'Follow Up') AS lead_stage
    FROM distinct_notifs n
    LEFT JOIN leads l ON n.lead_id = l.id
    LEFT JOIN (
        SELECT phone_number, MAX(sales_person) AS sales_person, MAX(lead_stage) AS lead_stage 
        FROM leads 
        GROUP BY phone_number
    ) lp ON (l.id IS NULL AND n.phone_number = lp.phone_number)
    WHERE n.rn = 1 {sp_filter_clause}
    ORDER BY n.is_completed ASC, n.scheduled_time ASC, n.id DESC
    LIMIT 300
    '''
    cursor.execute(query, date_params + sp_params)
    notifs = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return jsonify(notifs)

@app.route('/api/notifications/<int:notif_id>/action', methods=['POST'])
@require_auth
def notification_action(notif_id):
    action = request.json.get('action', 'complete') # 'complete', 'dismiss'
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM notifications WHERE id = ?', (notif_id,))
    notif = cursor.fetchone()

    if notif:
        phone = notif['phone_number']
        sched = notif['scheduled_time']
        if action == 'complete':
            cursor.execute('UPDATE notifications SET is_completed = 1 WHERE id = ? OR (phone_number = ? AND scheduled_time = ?)', (notif_id, phone, sched))
        elif action == 'dismiss':
            cursor.execute('UPDATE notifications SET is_dismissed = 1 WHERE id = ? OR (phone_number = ? AND scheduled_time = ?)', (notif_id, phone, sched))
        conn.commit()

        # Push to Google Sheet so dismissals/completions persist across updates!
        cursor.execute('SELECT value FROM config WHERE key = "gsheet_webhook_url"')
        cfg_row = cursor.fetchone()
        webhook_url = (cfg_row['value'] if cfg_row and cfg_row['value'] else DEFAULT_WEBHOOK_URL).strip()
        conn.close()

        def async_push_notif():
            if not webhook_url: return
            try:
                requests.post(webhook_url, json={
                    "action": "update_notification",
                    "phone_number": phone,
                    "scheduled_time": sched,
                    "status_type": action
                }, timeout=10, allow_redirects=True)
            except Exception as e:
                pass
        threading.Thread(target=async_push_notif, daemon=True).start()
    else:
        conn.close()
    return jsonify({"success": True})

@app.route('/api/edits', methods=['GET'])
@require_auth
def get_edits():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM main_edits ORDER BY edit_id DESC LIMIT 200')
    edits = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return jsonify(edits)

@app.route('/api/sync-google-sheet', methods=['POST'])
@app.route('/api/sync-database', methods=['POST'])
@require_auth
def sync_gsheet():
    res = sync_from_supabase()
    return jsonify(res)

@app.route('/api/clear-all-data', methods=['POST'])
@require_auth
def clear_all_data():
    return jsonify({"success": False, "error": "Clear all data has been permanently disabled to protect data integrity. Supabase Cloud Database is your secure persistent database."}), 403

@app.route('/api/download-sample-csv', methods=['GET'])
@require_auth
def download_sample_csv():
    sample_type = request.args.get('type', 'standard').strip().lower()
    file_format = request.args.get('format', 'csv').strip().lower()

    if sample_type in ['standard', 'single', 'main', 'leads', 'general']:
        base_name = "TIDA_Standard_Leads_Sample"
        headers = [
            "Date", "Customer Name", "Contact Number", "City", "Sport / Program", "Preferred Slot", "Lead Stage", "Remarks", "Sales Person", "Amount Paid"
        ]
        sample_rows = [
            ["07-Oct-2026", "Aarav Sharma", "9876543210", "Chandigarh", "Skating", "Evening 5-7 PM", "New Lead", "Meta Ad inquiry for academy", "Shalu Thakur", ""],
            ["06-Oct-2026", "Meera Patel", "9812345678", "Mohali", "Badminton", "Morning 6-8 AM", "Follow Up", "Interested in weekend batch", "Jyoti Chaudhry", ""],
            ["05-Oct-2026", "Ananya Gupta", "9845678901", "Panchkula", "Personal Fitness", "Morning 7-8 AM", "Enrolled", "Enrolled for 3 months package", "Subi Kumari", "6500"]
        ]
    elif sample_type in ['academy_leads', 'academy_meta', 'meta_ad', 'academy_lead', 'academy']:
        base_name = "TIDA_Academy_Leads_Sample"
        headers = [
            "Date", "Customer Name", "Contact Number", "City", "Center", "Sport", "Preferred Slot", "Sales Person", "Remarks"
        ]
        sample_rows = [
            ["07-Oct-2026", "Aarav Sharma", "9876500001", "Mohali", "Mohali Sports Academy", "Badminton Coaching", "Evening 5-7 PM", "Shalu Thakur", "Meta Ad inquiry for academy training"],
            ["06-Oct-2026", "Riya Verma", "9876500002", "Chandigarh", "Chandigarh Center", "Swimming Academy", "Morning 6-8 AM", "Jyoti Chaudhry", "Meta Ad lead - child trial query"],
            ["05-Oct-2026", "Devansh Gupta", "9876500003", "Panchkula", "Panchkula Arena", "Cricket Academy", "Weekend Batch", "Simranjeet Kaur", "Clicked Meta Ad for junior academy trial"]
        ]
    elif sample_type in ['pending_payments', 'pending', 'payment']:
        base_name = "TIDA_Pending_Payments_Sample"
        headers = [
            "Date of Enrollment", "Name of Customer", "Contact number", "City", "Package", "Amount", "Center", "Sport", "Sales Person", "Remarks"
        ]
        sample_rows = [
            ["06-Oct-2026", "Vikram Singhania", "9812340001", "Chandigarh", "Quarterly Academy Training", "3500", "Sector 17 Center", "Badminton", "Shalu Thakur", "Attempted payment, gateway timeout"],
            ["05-Oct-2026", "Ananya Roy", "9812340002", "Mohali", "Monthly Elite Coaching", "2200", "Mohali Sports Complex", "Swimming", "Jyoti Chaudhry", "Card declined, requested callback"],
            ["04-Oct-2026", "Karan Malhotra", "9812340003", "Panchkula", "Annual Pro Membership", "12000", "Panchkula Sports Arena", "Cricket", "Simranjeet Kaur", "UPI payment pending confirmation"]
        ]
    elif sample_type in ['center_traffic', 'traffic', 'center']:
        base_name = "TIDA_Center_Traffic_Sample"
        headers = [
            "Date", "Name of Customer", "Contact number", "City", "Center", "Sport", "Sales Person", "Remarks"
        ]
        sample_rows = [
            ["06-Oct-2026", "Rohit Mehra", "9876540001", "Panchkula", "Panchkula Sports Arena", "Cricket", "Simranjeet Kaur", "Viewed center membership page"],
            ["05-Oct-2026", "Pooja Bansal", "9876540002", "Chandigarh", "Chandigarh Academy", "Lawn Tennis", "Khushi", "Inquired about evening batch timings"],
            ["04-Oct-2026", "Siddharth Jain", "9876540003", "Mohali", "Mohali Center", "Swimming", "Manjeet", "Viewed weekend training package"]
        ]
    elif sample_type in ['fitness_tests_done', 'fitness_tests', 'fitness_test', 'fitness']:
        base_name = "TIDA_Fitness_Tests_Done_Sample"
        headers = [
            "Name", "Phone Number", "School Name", "Date of Birth", "Gender", "Class", "Sales Person"
        ]
        sample_rows = [
            ["Aarav Sharma", "9876500001", "DAV Public School", "15/04/2012", "Male", "6th", "Shalu Thakur"],
            ["Seerat Kaur", "9876500002", "APJ Public School", "22-Aug-2013", "Female", "5th", "Jyoti Chaudhry"],
            ["Gurinder Singh", "9876500003", "Sacred Heart High School", "2011-11-05", "Male", "7th", "Simranjeet Kaur"]
        ]
    elif sample_type in ['website_leads', 'website_lead', 'website']:
        base_name = "TIDA_Website_Leads_Sample"
        headers = [
            "User Name", "Phone Number", "Date", "Message", "Sales Person"
        ]
        sample_rows = [
            ["Rahul Sharma", "9876543210", "28-Oct-2026", "Inquired from website contact form about badminton coaching", "Shalu Thakur"],
            ["", "9812345678", "27-Oct-2026", "Interested in trial session for football academy", "Manjeet"],
            ["Amanpreet Singh", "9780123456", "26-Oct-2026", "Requested fee details for swimming training via website", "Simranjeet Kaur"]
        ]
    else:
        base_name = "TIDA_Home_Training_Sample"
        headers = [
            "Full Name", "Phone Number", "City", "Email", "Training Program Interested In", "Preferred Time Slot", "Lead Stage", "Remarks", "Sales Person"
        ]
        sample_rows = [
            ["Rajesh Kumar", "9876543210", "Chandigarh", "rajesh.kumar@example.com", "Personal Fitness / Strength & Fat Loss", "Morning 6:00 AM - 7:00 AM", "New Lead", "Interested in home session 3 days weekly", "Shalu Thakur"],
            ["Priya Sharma", "9812345678", "Mohali", "priya.sharma@example.com", "Yoga", "Evening 5:00 PM - 6:00 PM", "New Lead", "Looking for female yoga trainer", "Khushi"],
            ["Amit Verma", "9780123456", "Panchkula", "amit.verma@example.com", "MMA / Kickboxing", "Morning 7:00 AM - 8:00 AM", "New Lead", "Wants home trial class on Saturday", "Rishab"]
        ]

    if file_format in ['xlsx', 'excel']:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from io import BytesIO

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sample Template"

        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="107C41", end_color="107C41", fill_type="solid")
        align_center = Alignment(horizontal="center", vertical="center")
        align_left = Alignment(horizontal="left", vertical="center")
        thin_border = Border(
            left=Side(style='thin', color='CBD5E1'),
            right=Side(style='thin', color='CBD5E1'),
            top=Side(style='thin', color='CBD5E1'),
            bottom=Side(style='thin', color='CBD5E1')
        )

        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = align_center

        for r in sample_rows:
            ws.append(r)
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=ws.max_row, column=col_idx)
                cell.border = thin_border
                cell.alignment = align_left

        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = openpyxl.utils.get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 5, 16)

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        return send_file(
            output,
            as_attachment=True,
            download_name=f"{base_name}.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    else:
        from io import StringIO, BytesIO
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(headers)
        for row in sample_rows:
            writer.writerow(row)

        csv_bytes = output.getvalue().encode('utf-8-sig')
        mem_file = BytesIO(csv_bytes)
        mem_file.seek(0)

        response = send_file(
            mem_file,
            as_attachment=True,
            download_name=f"{base_name}.csv",
            mimetype="text/csv"
        )
        response.headers["Content-Type"] = "text/csv; charset=utf-8"
        response.headers["Content-Disposition"] = f'attachment; filename="{base_name}.csv"'
        return response

def execute_leads_import(raw_rows, user_source='auto', filename='data.csv'):
    conn = get_db()
    cursor = conn.cursor()
    now_iso = get_ist_iso()
    import_ts = int(time.time())

    # Create initial import history record
    cursor.execute('''
    INSERT INTO import_history (filename, category, total_rows, imported_rows, skipped_rows, status, progress_percent, created_at)
    VALUES (?, ?, 0, 0, 0, 'In Progress', 0, ?)
    ''', (filename, user_source or 'Pending Payment', now_iso))
    conn.commit()
    import_job_id = cursor.lastrowid

    try:
        if len(raw_rows) <= 1:
            cursor.execute('UPDATE import_history SET status = "Failed", error_message = "File is empty or contains only headers", completed_at = ? WHERE id = ?', (datetime.now().isoformat(), import_job_id))
            conn.commit()
            conn.close()
            return jsonify({"success": False, "error": "Sheet/CSV file is empty or contains only headers."}), 400

        header_row = [h.strip().lower() for h in raw_rows[0]]

        def find_idx(keywords, fallback_idx=-1):
            # Pass 1: exact match
            for kw in keywords:
                for i, h in enumerate(header_row):
                    if h == kw:
                        return i
            # Pass 2: substring match, ignoring ad_name / campaign_name / form_name / adset_name / package_name for person names
            for kw in keywords:
                for i, h in enumerate(header_row):
                    if kw in h:
                        if kw in ['name', 'customer', 'prospect', 'client'] and any(bad in h for bad in ['ad_name', 'ad name', 'campaign_name', 'campaign name', 'form_name', 'form name', 'adset_name', 'adset name', 'package name', 'package_name']):
                            continue
                        return i
            return fallback_idx

        # Flexible Generalized Column Detection (do NOT match 'slot' or generic 'time' to avoid corrupting date with slot)
        date_idx = -1
        for i, h in enumerate(header_row):
            if any(kw in h for kw in ['date of enrollment', 'enrollment date', 'enrollment', 'created_time', 'created time', 'created_date', 'entry_date', 'date']):
                if 'slot' not in h:
                    date_idx = i
                    break
        name_idx = find_idx(['name of customer', 'customer name', 'user name', 'username', 'user', 'full_name', 'full name', 'candidate name', 'customer', 'name', 'client', 'prospect'], 0)
        phone_idx = find_idx(['contact number', 'phone_number', 'phone number', 'phone', 'mobile', 'contact', 'number'], 1)
        package_idx = find_idx(['package', 'plan', 'membership', 'subscription', 'package name'])
        amount_idx = find_idx(['amount', 'amount attempted', 'fee', 'price', 'payment', 'pending amount'])
        center_idx = find_idx(['center', 'centre', 'branch', 'academy center'])
        sport_idx = find_idx(['sport', 'sports', 'game', 'activity'])
        prog_idx = find_idx(['which_at-home_training_program_are_you_most_interested_in?', 'training program', 'program', 'interested in', 'fitness'])
        slot_idx = find_idx(['what_time_slot_works_best_for_your_home_session?', 'time slot', 'slot', 'preferred time'])
        city_idx = find_idx(['city', 'location', 'address'])
        email_idx = find_idx(['email', 'mail', 'e-mail'])
        stage_idx = find_idx(['lead stage', 'stage', 'status'])
        remarks_idx = find_idx(['message', 'msg', 'user message', 'query', 'enquiry', 'detailed remarks', 'remark', 'remarks', 'notes', 'comment'])
        sp_idx = find_idx(['sales person', 'sales_person', 'agent', 'assigned', 'caller'])
        school_idx = find_idx(['school name', 'school_name', 'school', 'institution', 'academy center'])
        dob_idx = find_idx(['date of birth', 'dob', 'birth date', 'birthdate', 'd.o.b', 'd.o.b.'])
        gender_idx = find_idx(['gender', 'sex'])
        class_idx = find_idx(['class', 'grade', 'standard'])

        filename_lower = filename.lower()
        header_joined = ' '.join(header_row).lower()

        # Determine Lead Source
        user_source_clean = (user_source or '').strip().lower()
        if user_source_clean and user_source_clean != 'auto':
            if 'fitness' in user_source_clean:
                detected_source = 'Fitness Tests Done'
            elif 'website' in user_source_clean or 'web' in user_source_clean:
                detected_source = 'Website Leads'
            elif 'pending' in user_source_clean:
                detected_source = 'Pending Payment'
            elif 'academy' in user_source_clean or 'meta' in user_source_clean:
                detected_source = 'Academy Leads (Meta Ad)'
            elif 'center' in user_source_clean or 'traffic' in user_source_clean:
                detected_source = 'Center Traffic'
            elif 'home' in user_source_clean:
                detected_source = 'Home Training'
            else:
                detected_source = user_source
        # 0. Fitness Tests Done detection (Keywords in Filename or Headers)
        elif any(kw in filename_lower for kw in ['fitness', 'fitness_test', 'fitness test']):
            detected_source = 'Fitness Tests Done'
        elif any(kw in header_joined for kw in ['fitness test', 'school name', 'date of birth', 'dob']) and any(c in header_joined for c in ['class', 'grade', 'gender', 'school']):
            detected_source = 'Fitness Tests Done'
        # 1. Website Leads detection (Keywords in Filename or Headers)
        elif any(kw in filename_lower for kw in ['website', 'weblead', 'web_lead', 'web-lead', 'site_lead', 'contact_us', 'contact-us', 'inquiry', 'enquiry']):
            detected_source = 'Website Leads'
        elif 'message' in header_joined and any(p in header_joined for p in ['phone', 'contact', 'user', 'mobile']):
            detected_source = 'Website Leads'
        # 2. Academy Meta Leads detection (Keywords in Filename)
        elif any(kw in filename_lower for kw in [
            'academy', 'meta', 'meta_ad', 'meta ad', 'meta_ads', 'meta ads',
            'meta_lead', 'meta lead', 'meta_leads', 'meta leads',
            'academy_lead', 'academy lead', 'academy_leads', 'academy leads',
            'academy_meta', 'facebook', 'fb_lead', 'fb lead', 'instagram', 'meta lead'
        ]):
            detected_source = 'Academy Leads (Meta Ad)'
        # 2. Academy Meta Leads detection (Keywords in Headers)
        elif any(kw in header_joined for kw in [
            'academy', 'meta ad', 'meta ads', 'meta lead', 'meta leads',
            'ad_name', 'ad name', 'campaign_name', 'campaign name',
            'adset_name', 'adset name', 'form_name', 'form name', 'platform'
        ]):
            detected_source = 'Academy Leads (Meta Ad)'
        # 3. Pending Payment detection
        elif any(kw in filename_lower for kw in ['pending', 'payment']):
            detected_source = 'Pending Payment'
        elif any(kw in header_joined for kw in ['pending amount', 'payment attempted', 'amount attempted', 'date of enrollment']):
            detected_source = 'Pending Payment'
        elif package_idx != -1 or amount_idx != -1 or (center_idx != -1 and sport_idx != -1 and prog_idx == -1 and 'payment' in header_joined):
            detected_source = 'Pending Payment'
        # 4. Center Traffic detection (STRICT: only if traffic/visit/visitor/center view is explicitly present)
        elif any(kw in filename_lower for kw in ['traffic', 'visit', 'visitor', 'center_view', 'center view', 'walkin', 'walk-in']):
            detected_source = 'Center Traffic'
        elif any(kw in header_joined for kw in ['traffic', 'visitor', 'visit', 'center view', 'center_view', 'walk-in', 'walkin']):
            detected_source = 'Center Traffic'
        # 5. Sports without payment = Academy Leads
        elif sport_idx != -1 and prog_idx == -1 and package_idx == -1 and amount_idx == -1:
            detected_source = 'Academy Leads (Meta Ad)'
        elif center_idx != -1 and sport_idx != -1 and prog_idx == -1:
            detected_source = 'Academy Leads (Meta Ad)'
        # 6. Center venue only without sports/package/training
        elif center_idx != -1 and prog_idx == -1 and package_idx == -1 and amount_idx == -1 and sport_idx == -1:
            detected_source = 'Center Traffic'
        elif any(kw in header_joined for kw in ['training program', 'home session', 'fitness']):
            detected_source = 'Home Training'
        else:
            detected_source = 'Home Training'

        # Update category in history record
        cursor.execute('UPDATE import_history SET category = ?, total_rows = ? WHERE id = ?',
                       (detected_source, len(raw_rows) - 1, import_job_id))
        conn.commit()

        # Get current max row_index
        cursor.execute('SELECT MAX(COALESCE(row_index, 0)) as max_idx FROM leads')
        max_idx_row = cursor.fetchone()
        next_row_idx = (max_idx_row['max_idx'] or 0) + 1

        imported_count = 0
        skipped_count = 0
        called_count = 0
        new_count = 0
        stages_breakdown = {}
        leads_to_push = []
        created_lead_ids = []
        batch_prefix = f"import_{import_ts}_"
        data_rows = raw_rows[1:]
        total_data_rows = len(data_rows)

        for idx, row in enumerate(data_rows, start=1):
            try:
                # 1. Skip completely empty or blank rows safely without stopping remaining rows!
                if not row or not any(cell.strip() for cell in row):
                    skipped_count += 1
                    continue

                name = row[name_idx].strip() if name_idx != -1 and name_idx < len(row) else ''
                phone = row[phone_idx].strip() if phone_idx != -1 and phone_idx < len(row) else ''

                # Phone is strictly mandatory
                clean_p_check = clean_phone_number(phone)
                if not clean_p_check or len(clean_p_check) < 7:
                    skipped_count += 1
                    continue

                # User Name is not mandatory
                if not name:
                    if detected_source == 'Website Leads':
                        name = 'Website User'
                    elif detected_source == 'Fitness Tests Done':
                        name = 'Student'
                    else:
                        name = 'Customer'

                raw_date = row[date_idx].strip() if date_idx != -1 and date_idx < len(row) else ''
                date_val = normalize_date_str(raw_date) if raw_date else now_iso
                package_val = row[package_idx].strip() if package_idx != -1 and package_idx < len(row) else ''

                school_val = row[school_idx].strip() if school_idx != -1 and school_idx < len(row) else ''
                dob_val = row[dob_idx].strip() if dob_idx != -1 and dob_idx < len(row) else ''
                gender_val = row[gender_idx].strip() if gender_idx != -1 and gender_idx < len(row) else ''
                class_val = row[class_idx].strip() if class_idx != -1 and class_idx < len(row) else ''

                # Parse amount
                amount_val = 0.0
                if amount_idx != -1 and amount_idx < len(row):
                    raw_amt = row[amount_idx].strip().replace('₹', '').replace(',', '').replace('/-', '')
                    try:
                        amount_val = float(raw_amt)
                    except (ValueError, TypeError):
                        amount_val = 0.0

                center_val = row[center_idx].strip() if center_idx != -1 and center_idx < len(row) else ''
                sport_val = row[sport_idx].strip() if sport_idx != -1 and sport_idx < len(row) else ''

                if detected_source == 'Fitness Tests Done':
                    if not center_val and school_val:
                        center_val = school_val
                    if not sport_val:
                        sport_val = 'Fitness Test'

                # Program / Sport display
                prog = row[prog_idx].strip() if prog_idx != -1 and prog_idx < len(row) else ''
                if not prog:
                    if sport_val and package_val:
                        prog = f"{sport_val} - {package_val}"
                    elif sport_val:
                        prog = sport_val
                    elif package_val:
                        prog = package_val
                    elif detected_source == 'Center Traffic':
                        prog = f"Center Traffic"
                    elif detected_source == 'Academy Leads (Meta Ad)':
                        prog = f"Academy Sports"
                    elif detected_source == 'Website Leads':
                        prog = "Website Enquiry"
                    elif detected_source == 'Fitness Tests Done':
                        prog = f"Fitness Test - Class {class_val}" if class_val else "Fitness Test"
                    else:
                        prog = "General"

                slot = row[slot_idx].strip() if slot_idx != -1 and slot_idx < len(row) else ''
                city = row[city_idx].strip() if city_idx != -1 and city_idx < len(row) else ''
                if not city and center_val:
                    city = center_val

                email = row[email_idx].strip() if email_idx != -1 and email_idx < len(row) else ''
                raw_stage = row[stage_idx].strip() if stage_idx != -1 and stage_idx < len(row) else ''
                remarks = row[remarks_idx].strip() if remarks_idx != -1 and remarks_idx < len(row) else ''
                sp = row[sp_idx].strip() if sp_idx != -1 and sp_idx < len(row) else 'Unassigned'

                norm_stage = normalize_stage(raw_stage) if raw_stage else 'New Lead'
                stages_breakdown[norm_stage] = stages_breakdown.get(norm_stage, 0) + 1

                if norm_stage in ['New Lead', '']:
                    call_done = 0
                    new_count += 1
                elif norm_stage in ['DNP', 'Follow Up', 'Visit Schedule', 'Callback required', 'Enrolled', 'Not Interested', 'Area Issue', 'Interested', 'Visit Done', 'Already Enrolled', 'Wrong Number', 'Out of Service', 'Switch Off']:
                    call_done = 1
                    called_count += 1
                else:
                    call_done = 0
                    new_count += 1

                if sp:
                    if is_valid_sales_person_name(sp):
                        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sp, now_iso))
                    else:
                        if remarks:
                            remarks = f"Note: {sp}\n{remarks}".strip()
                        else:
                            remarks = sp
                        sp = 'Unassigned'

                if detected_source == 'Pending Payment' or norm_stage != 'Enrolled':
                    paid_amount = 0.0
                    pending_amt = amount_val
                else:
                    paid_amount = amount_val
                    pending_amt = 0.0

                # Check if lead already exists in DB by cleaned phone number
                clean_p = clean_phone_number(phone)
                existing_lead = None
                if clean_p and len(clean_p) >= 8:
                    cursor.execute("SELECT * FROM leads WHERE phone_number LIKE ? LIMIT 1", (f"%{clean_p}%",))
                    existing_lead = cursor.fetchone()

                if existing_lead:
                    is_status_updated = (existing_lead['call_done'] == 1) or \
                                        (existing_lead['lead_stage'] not in ['New Lead', '', None]) or \
                                        bool(existing_lead['detailed_remarks'])

                    if is_status_updated:
                        stage_to_save = existing_lead['lead_stage']
                        remarks_to_save = existing_lead['detailed_remarks']
                        call_done_to_save = existing_lead['call_done']
                        sp_to_save = existing_lead['sales_person'] or sp or 'Unassigned'
                    else:
                        stage_to_save = norm_stage
                        remarks_to_save = remarks or existing_lead['detailed_remarks'] or ''
                        call_done_to_save = call_done
                        sp_to_save = sp or existing_lead['sales_person'] or 'Unassigned'

                    cursor.execute('''
                    UPDATE leads SET
                        lead_stage = ?,
                        detailed_remarks = ?,
                        call_done = ?,
                        sales_person = ?,
                        city = CASE WHEN ? != '' THEN ? ELSE city END,
                        center = CASE WHEN ? != '' THEN ? ELSE center END,
                        sport = CASE WHEN ? != '' THEN ? ELSE sport END,
                        package = CASE WHEN ? != '' THEN ? ELSE package END,
                        lead_source = CASE WHEN ? != '' THEN ? ELSE lead_source END,
                        pending_amount = CASE WHEN ? > 0 THEN ? ELSE pending_amount END,
                        status_date = CASE WHEN status_date IS NULL OR status_date = '' THEN ? ELSE status_date END,
                        school_name = CASE WHEN ? != '' THEN ? ELSE school_name END,
                        dob = CASE WHEN ? != '' THEN ? ELSE dob END,
                        gender = CASE WHEN ? != '' THEN ? ELSE gender END,
                        student_class = CASE WHEN ? != '' THEN ? ELSE student_class END,
                        last_updated_at = ?
                    WHERE id = ?
                    ''', (
                        stage_to_save, remarks_to_save, call_done_to_save, sp_to_save,
                        city, city, center_val, center_val, sport_val, sport_val, package_val, package_val,
                        detected_source, detected_source, pending_amt, pending_amt,
                        normalize_date_str(date_val) if date_val else now_iso[:10],
                        school_val, school_val, dob_val, dob_val, gender_val, gender_val, class_val, class_val,
                        now_iso, existing_lead['id']
                    ))
                    lead_id = existing_lead['id']
                else:
                    lead_row_idx = next_row_idx
                    lead_id = f"import_{import_ts}_{idx}"
                    import_status_date = normalize_date_str(date_val) if date_val else now_iso[:10]
                    cursor.execute('''
                    INSERT INTO leads (
                        id, row_index, created_time, ad_id, ad_name, adset_id, adset_name,
                        campaign_id, campaign_name, form_id, form_name, is_organic, platform,
                        training_program, time_slot, full_name, phone_number, city, email,
                        lead_stage, detailed_remarks, extra_remarks, updated_status,
                        amount_paid, sales_person, call_done, last_updated_at,
                        center, sport, package, lead_source, pending_amount, status_date,
                        school_name, dob, gender, student_class
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        lead_id, lead_row_idx, date_val, '', f'CSV Import - {detected_source}', '', '',
                        '', f'CSV Import - {detected_source}', '', '', '0', 'CSV Import',
                        prog, slot, name, phone, city, email,
                        norm_stage, remarks, '', '',
                        paid_amount, sp or 'Unassigned', call_done, now_iso,
                        center_val, sport_val, package_val, detected_source, pending_amt, import_status_date,
                        school_val, dob_val, gender_val, class_val
                    ))
                    next_row_idx += 1
                    created_lead_ids.append(lead_id)

                leads_to_push.append({
                    "id": lead_id,
                    "row_index": existing_lead['row_index'] if existing_lead else lead_row_idx,
                    "full_name": name,
                    "phone_number": phone,
                    "city": city,
                    "email": email,
                    "training_program": prog,
                    "time_slot": slot,
                    "lead_stage": norm_stage,
                    "detailed_remarks": remarks,
                    "sales_person": sp or 'Unassigned',
                    "created_time": date_val,
                    "center": center_val,
                    "sport": sport_val,
                    "package": package_val,
                    "amount": amount_val,
                    "pending_amount": pending_amt,
                    "lead_source": detected_source,
                    "status_date": normalize_date_str(date_val) if date_val else now_iso[:10],
                    "school_name": school_val,
                    "dob": dob_val,
                    "gender": gender_val,
                    "student_class": class_val
                })

                imported_count += 1

                # Periodically update progress in database for live UI status bar
                if idx % 25 == 0 or idx == total_data_rows:
                    pct = min(99, int((idx / total_data_rows) * 100))
                    cursor.execute('UPDATE import_history SET imported_rows = ?, skipped_rows = ?, progress_percent = ? WHERE id = ?',
                                   (imported_count, skipped_count, pct, import_job_id))
                    conn.commit()

            except Exception as row_err:
                print(f"[Import Row {idx} Error]: {row_err}")
                skipped_count += 1
                continue

        # Mark import as completed
        cursor.execute('''
        UPDATE import_history SET
            imported_rows = ?,
            skipped_rows = ?,
            status = 'Completed',
            progress_percent = 100,
            completed_at = ?,
            lead_ids = ?,
            batch_prefix = ?
        WHERE id = ?
        ''', (imported_count, skipped_count, datetime.now().isoformat(), json.dumps(created_lead_ids), batch_prefix, import_job_id))
        cursor.execute('INSERT OR REPLACE INTO config (key, value) VALUES ("auto_sync_paused", "0")')
        conn.commit()

        conn.close()

        # Save imported leads and import history directly to Cloud Database (Supabase) in background
        def async_push_import_to_db():
            try:
                # 1. Save import job to Supabase import_history table
                save_import_history_to_supabase({
                    "filename": filename,
                    "category": detected_source,
                    "total_rows": total_data_rows,
                    "imported_rows": imported_count,
                    "skipped_rows": skipped_count,
                    "status": "Completed",
                    "progress_percent": 100,
                    "created_at": now_iso,
                    "completed_at": datetime.now().isoformat(),
                    "lead_ids": json.dumps(created_lead_ids),
                    "batch_prefix": batch_prefix
                })

                # 2. Batch insert/upsert leads directly into Supabase leads table
                if leads_to_push:
                    save_batch_leads_to_supabase(leads_to_push)
            except Exception as e:
                print("Supabase batch import push warning:", e)

        threading.Thread(target=async_push_import_to_db, daemon=True).start()

        msg = f"Successfully imported {imported_count} {detected_source} leads ({new_count} New Leads, {called_count} in Follow Up / DNP / Booked) into Cloud Database!"
        if skipped_count > 0:
            msg += f" ({skipped_count} empty/invalid rows skipped safely)"

        return jsonify({
            "success": True,
            "count": imported_count,
            "total_rows": total_data_rows,
            "skipped": skipped_count,
            "source": detected_source,
            "job_id": import_job_id,
            "created_count": len(created_lead_ids),
            "can_undo": len(created_lead_ids) > 0,
            "stages_breakdown": stages_breakdown,
            "called_count": called_count,
            "new_count": new_count,
            "message": msg
        })

    except Exception as e:
        cursor.execute('UPDATE import_history SET status = "Failed", error_message = ?, completed_at = ? WHERE id = ?',
                       (str(e), datetime.now().isoformat(), import_job_id))
        conn.commit()
        conn.close()
        return jsonify({"success": False, "error": f"Error processing import: {str(e)}"}), 500


@app.route('/api/import-csv', methods=['POST'])
@require_auth
def import_csv():
    if 'file' not in request.files:
        return jsonify({"success": False, "error": "No file uploaded. Please select a CSV file."}), 400

    uploaded_file = request.files['file']
    filename = uploaded_file.filename or ''

    if not filename.lower().endswith('.csv'):
        return jsonify({"success": False, "error": "Invalid file format. The uploaded file must be in CSV format (.csv)."}), 400

    user_source = request.form.get('lead_source', 'auto').strip()

    try:
        content_bytes = uploaded_file.read()
        try:
            content_str = content_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                content_str = content_bytes.decode('utf-8')
            except UnicodeDecodeError:
                content_str = content_bytes.decode('latin-1')

        lines = content_str.splitlines()
        reader = csv.reader(lines)
        raw_rows = list(reader)
        return execute_leads_import(raw_rows, user_source=user_source, filename=filename)
    except Exception as e:
        return jsonify({"success": False, "error": f"Error reading file: {str(e)}"}), 400


@app.route('/api/import-google-sheet', methods=['POST'])
@require_auth
def import_google_sheet_link():
    data = request.json or {}
    sheet_url = data.get('sheet_url', '').strip()
    user_source = data.get('lead_source', 'auto').strip()

    if not sheet_url:
        return jsonify({"success": False, "error": "Please provide a valid Google Sheet link."}), 400

    doc_id_match = re.search(r'/spreadsheets/d/([a-zA-Z0-9-_]+)', sheet_url)
    if not doc_id_match:
        return jsonify({"success": False, "error": "Invalid Google Sheet link. Please check the URL and ensure it has sharing access set to 'Anyone with link'."}), 400

    doc_id = doc_id_match.group(1)
    gid_match = re.search(r'[#&?]gid=([0-9]+)', sheet_url)
    gid = gid_match.group(1) if gid_match else None
    sheet_name_match = re.search(r'[#&?]sheet=([^&#]+)', sheet_url)
    sheet_param = f"&sheet={sheet_name_match.group(1)}" if sheet_name_match else ""
    gid_param = f"&gid={gid}" if gid else ""

    candidate_urls = [
        f"https://docs.google.com/spreadsheets/d/{doc_id}/export?format=csv{gid_param}{sheet_param}",
        f"https://docs.google.com/spreadsheets/d/{doc_id}/gviz/tq?tqx=out:csv{gid_param}{sheet_param}",
        f"https://docs.google.com/spreadsheets/d/{doc_id}/export?format=csv",
        f"https://docs.google.com/spreadsheets/d/{doc_id}/gviz/tq?tqx=out:csv"
    ]

    try:
        resp = None
        for test_url in candidate_urls:
            try:
                r = requests.get(test_url, timeout=25)
                if r.status_code == 200 and len(r.text.strip()) > 0:
                    resp = r
                    break
            except Exception:
                continue

        if not resp or resp.status_code != 200:
            return jsonify({"success": False, "error": "Could not read Google Sheet. Ensure link sharing is set to 'Anyone with link can view'."}), 400

        lines = resp.text.splitlines()
        reader = csv.reader(lines)
        raw_rows = list(reader)
        filename = f"Google Sheet ({doc_id[:12]}...)"
        return execute_leads_import(raw_rows, user_source=user_source, filename=filename)
    except Exception as e:
        return jsonify({"success": False, "error": f"Error fetching Google Sheet: {str(e)}"}), 500


@app.route('/api/import-grid', methods=['POST'])
@require_auth
def import_grid():
    data = request.json or {}
    category = (data.get('category') or 'auto').strip()
    headers = data.get('headers') or []
    rows = data.get('rows') or []

    if not rows:
        return jsonify({"success": False, "error": "No rows provided to import."}), 400

    raw_rows = [headers] + rows
    filename = f"Grid Paste ({category}) - {len(rows)} rows"
    return execute_leads_import(raw_rows, user_source=category, filename=filename)


@app.route('/api/import-undo', methods=['POST'])
@require_auth
def undo_import_route():
    data = request.json or {}
    job_id = data.get('job_id')
    if not job_id:
        return jsonify({"success": False, "error": "Import Job ID is required"}), 400
    try:
        job_id = int(job_id)
    except (ValueError, TypeError):
        return jsonify({"success": False, "error": "Invalid Job ID"}), 400

    success, count_deleted, msg = undo_import(job_id)
    if success:
        return jsonify({"success": True, "count": count_deleted, "message": msg})
    else:
        return jsonify({"success": False, "error": msg}), 400


@app.route('/api/import-history', methods=['GET'])
@require_auth
def get_import_history():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM import_history ORDER BY id DESC LIMIT 50')
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return jsonify({"success": True, "history": rows})


@app.route('/api/import-status', methods=['GET'])
@require_auth
def get_import_status():
    conn = get_db()
    cursor = conn.cursor()
    # Check if there is an active import in progress, otherwise return the most recent import
    cursor.execute('SELECT * FROM import_history WHERE status = "In Progress" ORDER BY id DESC LIMIT 1')
    active_row = cursor.fetchone()
    if active_row:
        conn.close()
        return jsonify({"success": True, "active": True, "job": dict(active_row)})

    cursor.execute('SELECT * FROM import_history ORDER BY id DESC LIMIT 1')
    latest_row = cursor.fetchone()
    conn.close()
    return jsonify({"success": True, "active": False, "job": dict(latest_row) if latest_row else None})

@app.route('/api/push-all-to-gsheet', methods=['POST'])
@app.route('/api/push-all-to-database', methods=['POST'])
@require_auth
def push_all_to_gsheet():
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM leads ORDER BY row_index ASC')
        leads = [dict(r) for r in cursor.fetchall()]
        conn.close()

        if not leads:
            return jsonify({"success": True, "count": 0, "message": "No leads found to synchronize."})

        success = save_batch_leads_to_supabase(leads)
        if success:
            return jsonify({
                "success": True,
                "count": len(leads),
                "message": f"Successfully synchronized all {len(leads)} leads with Supabase Cloud Database!"
            })
        else:
            return jsonify({"success": False, "error": "Failed to push leads to Cloud Database"}), 500
    except Exception as e:
        return jsonify({"success": False, "error": f"Failed pushing to Database: {str(e)}"}), 500


@app.route('/api/config', methods=['GET', 'POST'])
@require_auth
def handle_config():
    conn = get_db()
    cursor = conn.cursor()
    if request.method == 'POST':
        data = request.json or {}
        for k, v in data.items():
            cursor.execute('INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)', (k, str(v)))
        conn.commit()
        conn.close()
        return jsonify({"success": True, "message": "Configuration saved"})
    else:
        cursor.execute('SELECT key, value FROM config')
        configs = {r['key']: r['value'] for r in cursor.fetchall()}
        if 'gsheet_webhook_url' not in configs or not configs['gsheet_webhook_url']:
            configs['gsheet_webhook_url'] = DEFAULT_WEBHOOK_URL
        conn.close()
        return jsonify(configs)

def format_timestamp(ts):
    if not ts:
        return ''
    s = str(ts).strip()
    if 'T' in s:
        date_part, time_part = s.split('T', 1)
        time_clean = time_part.split('+')[0].split('.')[0]
        return f"{date_part} {time_clean}"
    return s

def build_excel_export_workbook(leads, edits, is_filtered=False, filter_desc=""):
    wb = openpyxl.Workbook()

    # Typography & Color Palette
    font_family = "Calibri"
    navy_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    blue_header_fill = PatternFill(start_color="1E40AF", end_color="1E40AF", fill_type="solid")
    sky_header_fill = PatternFill(start_color="0284C7", end_color="0284C7", fill_type="solid")
    teal_header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    indigo_header_fill = PatternFill(start_color="4338CA", end_color="4338CA", fill_type="solid")
    sub_fill = PatternFill(start_color="3B82F6", end_color="3B82F6", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    total_row_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")

    card_blue_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
    card_green_fill = PatternFill(start_color="ECFDF5", end_color="ECFDF5", fill_type="solid")
    card_amber_fill = PatternFill(start_color="FFFBEB", end_color="FFFBEB", fill_type="solid")
    card_purple_fill = PatternFill(start_color="F5F3FF", end_color="F5F3FF", fill_type="solid")
    card_rose_fill = PatternFill(start_color="FFF1F2", end_color="FFF1F2", fill_type="solid")

    font_white_bold_16 = Font(name=font_family, size=15, bold=True, color="FFFFFF")
    font_white_sub = Font(name=font_family, size=10, italic=True, color="FFFFFF")
    font_header_11 = Font(name=font_family, size=11, bold=True, color="FFFFFF")
    font_total = Font(name=font_family, size=11, bold=True, color="0F172A")
    font_data = Font(name=font_family, size=10, color="1E293B")
    font_card_title = Font(name=font_family, size=9, bold=True, color="475569")

    border_side = Side(style='thin', color="CBD5E1")
    card_border_side = Side(style='thin', color="94A3B8")
    double_bottom_side = Side(style='double', color="0F172A")
    top_thick_side = Side(style='thin', color="0F172A")

    thin_border = Border(left=border_side, right=border_side, top=border_side, bottom=border_side)
    card_border = Border(left=card_border_side, right=card_border_side, top=card_border_side, bottom=card_border_side)
    total_border = Border(left=border_side, right=border_side, top=top_thick_side, bottom=double_bottom_side)

    center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left_align = Alignment(horizontal="left", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    total_leads = len(leads)
    uncalled_count = sum(1 for l in leads if not l.get('call_done'))
    called_count = sum(1 for l in leads if l.get('call_done'))
    enrolled_count = sum(1 for l in leads if (l.get('lead_stage') or '').strip().lower() == 'enrolled' or float(l.get('amount_paid') or 0) > 0)
    dnp_count = sum(1 for l in leads if 'dnp' in (l.get('lead_stage') or '').strip().lower())
    interested_count = sum(1 for l in leads if 'interested' in (l.get('lead_stage') or '').strip().lower() and 'not' not in (l.get('lead_stage') or '').strip().lower())
    total_paid = sum(float(l.get('amount_paid') or 0.0) for l in leads)
    total_pending = sum(float(l.get('pending_amount') or 0.0) for l in leads)

    # =========================================================================
    # SHEET 1: Dashboard Summary
    # =========================================================================
    ws_dash = wb.active
    ws_dash.title = "Dashboard Summary"
    ws_dash.views.sheetView[0].showGridLines = True

    # Title Banner
    ws_dash.merge_cells('A2:H2')
    cell_title = ws_dash['A2']
    cell_title.value = "TIDA LEAD MANAGER - EXECUTIVE SUMMARY & ANALYTICS DASHBOARD"
    cell_title.fill = navy_fill
    cell_title.font = font_white_bold_16
    cell_title.alignment = center_align
    ws_dash.row_dimensions[2].height = 36

    now_str = datetime.now().strftime("%d-%b-%Y %I:%M %p")
    scope_str = filter_desc if is_filtered and filter_desc else ("Filtered Leads Export" if is_filtered else "Entire Database (All Leads)")
    ws_dash.merge_cells('A3:H3')
    cell_sub = ws_dash['A3']
    cell_sub.value = f"Generated: {now_str}  |  Scope: {scope_str}  |  Total Leads: {total_leads:,}"
    cell_sub.fill = sub_fill
    cell_sub.font = font_white_sub
    cell_sub.alignment = center_align
    ws_dash.row_dimensions[3].height = 20

    # Helper for KPI cards
    def create_kpi_card(start_col, start_row, end_col, title, value_str, sub_text, bg_fill, val_color="1E3A8A"):
        sc_idx = openpyxl.utils.column_index_from_string(start_col)
        ec_idx = openpyxl.utils.column_index_from_string(end_col)
        
        r_title = start_row
        r_val = start_row + 1
        r_sub = start_row + 2
        
        ws_dash.merge_cells(f"{start_col}{r_title}:{end_col}{r_title}")
        c_t = ws_dash[f"{start_col}{r_title}"]
        c_t.value = title
        c_t.font = font_card_title
        c_t.alignment = Alignment(horizontal="center", vertical="center")
        
        ws_dash.merge_cells(f"{start_col}{r_val}:{end_col}{r_val}")
        c_v = ws_dash[f"{start_col}{r_val}"]
        c_v.value = value_str
        c_v.font = Font(name=font_family, size=16, bold=True, color=val_color)
        c_v.alignment = Alignment(horizontal="center", vertical="center")
        
        ws_dash.merge_cells(f"{start_col}{r_sub}:{end_col}{r_sub}")
        c_s = ws_dash[f"{start_col}{r_sub}"]
        c_s.value = sub_text
        c_s.font = Font(name=font_family, size=9, italic=True, color="64748B")
        c_s.alignment = Alignment(horizontal="center", vertical="center")

        ws_dash.row_dimensions[r_title].height = 18
        ws_dash.row_dimensions[r_val].height = 26
        ws_dash.row_dimensions[r_sub].height = 16

        for r in range(r_title, r_sub + 1):
            for c in range(sc_idx, ec_idx + 1):
                cell = ws_dash.cell(row=r, column=c)
                cell.fill = bg_fill
                cell.border = card_border

    # Row 1 of KPI Cards (Rows 5-7)
    pct_uncalled = f"{(uncalled_count/total_leads*100):.1f}% of total" if total_leads > 0 else "0%"
    pct_called = f"{(called_count/total_leads*100):.1f}% call rate" if total_leads > 0 else "0%"
    pct_enrolled = f"{(enrolled_count/total_leads*100):.1f}% conversion" if total_leads > 0 else "0%"

    create_kpi_card('A', 5, 'B', "TOTAL LEADS", f"{total_leads:,}", "100% of records", card_blue_fill, "1E3A8A")
    create_kpi_card('C', 5, 'D', "NEW / UNCALLED", f"{uncalled_count:,}", pct_uncalled, card_amber_fill, "B45309")
    create_kpi_card('E', 5, 'F', "CALLS COMPLETED", f"{called_count:,}", pct_called, card_green_fill, "047857")
    create_kpi_card('G', 5, 'H', "ENROLLED CLIENTS", f"{enrolled_count:,}", pct_enrolled, card_green_fill, "15803D")

    # Row 2 of KPI Cards (Rows 9-11)
    pct_dnp = f"{(dnp_count/total_leads*100):.1f}% of total" if total_leads > 0 else "0%"
    pct_int = f"{(interested_count/total_leads*100):.1f}% of total" if total_leads > 0 else "0%"

    create_kpi_card('A', 9, 'B', "DNP COUNT", f"{dnp_count:,}", pct_dnp, card_rose_fill, "BE123C")
    create_kpi_card('C', 9, 'D', "INTERESTED COUNT", f"{interested_count:,}", pct_int, card_purple_fill, "6D28D9")
    create_kpi_card('E', 9, 'F', "TOTAL REVENUE COLLECTED", f"INR {total_paid:,.2f}", "Confirmed payments", card_green_fill, "065F46")
    create_kpi_card('G', 9, 'H', "TOTAL PENDING AMOUNT", f"INR {total_pending:,.2f}", "Pending follow up", card_amber_fill, "C2410C")

    # -------------------------------------------------------------------------
    # TABLES SECTION (Row 13 onwards)
    # Left: Stage Breakdown Table (Cols A-D)
    # Right: Source / Category Table (Cols F-H)
    # -------------------------------------------------------------------------
    start_table_row = 13

    # Section 1 Header (Stage Breakdown)
    ws_dash.merge_cells(f"A{start_table_row}:D{start_table_row}")
    sec1_cell = ws_dash[f"A{start_table_row}"]
    sec1_cell.value = "📌 LEAD STAGES & DISPOSITION BREAKDOWN"
    sec1_cell.fill = blue_header_fill
    sec1_cell.font = font_header_11
    sec1_cell.alignment = left_align
    ws_dash.row_dimensions[start_table_row].height = 24

    stage_headers = ["Lead Stage", "Leads Count", "% Share", "Revenue (INR)"]
    for i, h in enumerate(stage_headers, start=1):
        c = ws_dash.cell(row=start_table_row + 1, column=i)
        c.value = h
        c.fill = sky_header_fill
        c.font = Font(name=font_family, size=10, bold=True, color="FFFFFF")
        c.alignment = center_align if i in [2, 3] else (right_align if i == 4 else left_align)
        c.border = thin_border
    ws_dash.row_dimensions[start_table_row + 1].height = 20

    # Aggregate Stages
    stage_data = {}
    for l in leads:
        st = (l.get('lead_stage') or '').strip() or 'New Lead'
        if st not in stage_data:
            stage_data[st] = {'count': 0, 'paid': 0.0}
        stage_data[st]['count'] += 1
        stage_data[st]['paid'] += float(l.get('amount_paid') or 0.0)

    priority_order = [
        'New Lead', 'DNP', 'Follow Up', 'Callback required', 'Visit Schedule', 'Interested', 'Enrolled',
        'Visit Done', 'Area Issue', 'Not Interested', 'Wrong Number', 'Out of Service', 'Switch Off'
    ]
    sorted_stages = sorted(stage_data.keys(), key=lambda s: (priority_order.index(s) if s in priority_order else 999, -stage_data[s]['count']))

    curr_row = start_table_row + 2
    for s_name in sorted_stages:
        s_cnt = stage_data[s_name]['count']
        s_pct = (s_cnt / total_leads * 100) if total_leads > 0 else 0.0
        s_paid = stage_data[s_name]['paid']

        row_fill = zebra_fill if (curr_row % 2 == 0) else PatternFill(fill_type=None)
        if s_name == 'DNP':
            row_fill = PatternFill(start_color="FFF1F2", end_color="FFF1F2", fill_type="solid")
        elif s_name == 'Interested':
            row_fill = PatternFill(start_color="F5F3FF", end_color="F5F3FF", fill_type="solid")
        elif s_name == 'Enrolled':
            row_fill = PatternFill(start_color="ECFDF5", end_color="ECFDF5", fill_type="solid")
        elif s_name == 'Follow Up':
            row_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")

        c1 = ws_dash.cell(row=curr_row, column=1, value=s_name)
        c2 = ws_dash.cell(row=curr_row, column=2, value=s_cnt)
        c3 = ws_dash.cell(row=curr_row, column=3, value=f"{s_pct:.1f}%")
        c4 = ws_dash.cell(row=curr_row, column=4, value=s_paid)
        c4.number_format = '₹#,##0.00'

        for idx, c in enumerate([c1, c2, c3, c4], start=1):
            c.font = font_data
            c.border = thin_border
            if row_fill.fill_type:
                c.fill = row_fill
            c.alignment = center_align if idx in [2, 3] else (right_align if idx == 4 else left_align)

        ws_dash.row_dimensions[curr_row].height = 19
        curr_row += 1

    # Total Row for Stages
    c1 = ws_dash.cell(row=curr_row, column=1, value="Total")
    c2 = ws_dash.cell(row=curr_row, column=2, value=total_leads)
    c3 = ws_dash.cell(row=curr_row, column=3, value="100.0%")
    c4 = ws_dash.cell(row=curr_row, column=4, value=total_paid)
    c4.number_format = '₹#,##0.00'
    for idx, c in enumerate([c1, c2, c3, c4], start=1):
        c.font = font_total
        c.fill = total_row_fill
        c.border = total_border
        c.alignment = center_align if idx in [2, 3] else (right_align if idx == 4 else left_align)
    ws_dash.row_dimensions[curr_row].height = 21
    stage_bottom_row = curr_row

    # Section 2 Header (Category / Source Breakdown - Cols F to H)
    ws_dash.merge_cells(f"F{start_table_row}:H{start_table_row}")
    sec2_cell = ws_dash[f"F{start_table_row}"]
    sec2_cell.value = "🎯 LEADS BY CATEGORY / SOURCE"
    sec2_cell.fill = teal_header_fill
    sec2_cell.font = font_header_11
    sec2_cell.alignment = left_align

    source_headers = ["Category / Source", "Total Leads", "Revenue (INR)"]
    for i, h in enumerate(source_headers, start=6):
        c = ws_dash.cell(row=start_table_row + 1, column=i)
        c.value = h
        c.fill = PatternFill(start_color="14B8A6", end_color="14B8A6", fill_type="solid")
        c.font = Font(name=font_family, size=10, bold=True, color="FFFFFF")
        c.alignment = center_align if i == 7 else (right_align if i == 8 else left_align)
        c.border = thin_border

    # Aggregate Sources
    source_data = {}
    for l in leads:
        src = (l.get('lead_source') or '').strip() or 'Home Training'
        if src not in source_data:
            source_data[src] = {'count': 0, 'paid': 0.0}
        source_data[src]['count'] += 1
        source_data[src]['paid'] += float(l.get('amount_paid') or 0.0)

    curr_src_row = start_table_row + 2
    for src_name in sorted(source_data.keys(), key=lambda s: -source_data[s]['count']):
        s_cnt = source_data[src_name]['count']
        s_paid = source_data[src_name]['paid']
        row_fill = zebra_fill if (curr_src_row % 2 == 0) else PatternFill(fill_type=None)

        c1 = ws_dash.cell(row=curr_src_row, column=6, value=src_name)
        c2 = ws_dash.cell(row=curr_src_row, column=7, value=s_cnt)
        c3 = ws_dash.cell(row=curr_src_row, column=8, value=s_paid)
        c3.number_format = '₹#,##0.00'

        for idx, c in enumerate([c1, c2, c3], start=6):
            c.font = font_data
            c.border = thin_border
            if row_fill.fill_type:
                c.fill = row_fill
            c.alignment = center_align if idx == 7 else (right_align if idx == 8 else left_align)

        ws_dash.row_dimensions[curr_src_row].height = 19
        curr_src_row += 1

    # Total Row for Source
    c1 = ws_dash.cell(row=curr_src_row, column=6, value="Total")
    c2 = ws_dash.cell(row=curr_src_row, column=7, value=total_leads)
    c3 = ws_dash.cell(row=curr_src_row, column=8, value=total_paid)
    c3.number_format = '₹#,##0.00'
    for idx, c in enumerate([c1, c2, c3], start=6):
        c.font = font_total
        c.fill = total_row_fill
        c.border = total_border
        c.alignment = center_align if idx == 7 else (right_align if idx == 8 else left_align)
    ws_dash.row_dimensions[curr_src_row].height = 21

    # -------------------------------------------------------------------------
    # Section 3: Sales Person Performance Breakdown (below stage/source tables)
    # -------------------------------------------------------------------------
    sp_start_row = max(stage_bottom_row, curr_src_row) + 3
    ws_dash.merge_cells(f"A{sp_start_row}:H{sp_start_row}")
    sec3_cell = ws_dash[f"A{sp_start_row}"]
    sec3_cell.value = "👤 SALES TEAM PERFORMANCE BREAKDOWN"
    sec3_cell.fill = indigo_header_fill
    sec3_cell.font = font_header_11
    sec3_cell.alignment = left_align
    ws_dash.row_dimensions[sp_start_row].height = 24

    sp_headers = ["Sales Agent", "Total Leads", "Calls Done", "DNP", "Interested", "Enrolled", "Conversion %", "Revenue (INR)"]
    for i, h in enumerate(sp_headers, start=1):
        c = ws_dash.cell(row=sp_start_row + 1, column=i)
        c.value = h
        c.fill = PatternFill(start_color="6366F1", end_color="6366F1", fill_type="solid")
        c.font = Font(name=font_family, size=10, bold=True, color="FFFFFF")
        c.alignment = right_align if i == 8 else (center_align if i > 1 else left_align)
        c.border = thin_border
    ws_dash.row_dimensions[sp_start_row + 1].height = 20

    # Aggregate Sales Persons
    sp_data = {}
    for l in leads:
        sp = (l.get('sales_person') or '').strip() or 'Unassigned'
        if sp not in sp_data:
            sp_data[sp] = {'total': 0, 'called': 0, 'dnp': 0, 'interested': 0, 'enrolled': 0, 'paid': 0.0}
        sp_data[sp]['total'] += 1
        if l.get('call_done'):
            sp_data[sp]['called'] += 1
        st_low = (l.get('lead_stage') or '').strip().lower()
        if 'dnp' in st_low:
            sp_data[sp]['dnp'] += 1
        elif 'interested' in st_low and 'not' not in st_low:
            sp_data[sp]['interested'] += 1
        if st_low == 'enrolled' or float(l.get('amount_paid') or 0) > 0:
            sp_data[sp]['enrolled'] += 1
        sp_data[sp]['paid'] += float(l.get('amount_paid') or 0.0)

    curr_sp_row = sp_start_row + 2
    for sp_name in sorted(sp_data.keys(), key=lambda s: -sp_data[s]['total']):
        sd = sp_data[sp_name]
        conv_pct = (sd['enrolled'] / sd['total'] * 100) if sd['total'] > 0 else 0.0
        row_fill = zebra_fill if (curr_sp_row % 2 == 0) else PatternFill(fill_type=None)

        vals = [
            sp_name,
            sd['total'],
            sd['called'],
            sd['dnp'],
            sd['interested'],
            sd['enrolled'],
            f"{conv_pct:.1f}%",
            sd['paid']
        ]

        for idx, val in enumerate(vals, start=1):
            c = ws_dash.cell(row=curr_sp_row, column=idx, value=val)
            c.font = font_data
            c.border = thin_border
            if row_fill.fill_type:
                c.fill = row_fill
            if idx == 8:
                c.number_format = '₹#,##0.00'
                c.alignment = right_align
            elif idx > 1:
                c.alignment = center_align
            else:
                c.alignment = left_align

        ws_dash.row_dimensions[curr_sp_row].height = 19
        curr_sp_row += 1

    # Total Row for Sales Persons
    total_sp_conv = (enrolled_count / total_leads * 100) if total_leads > 0 else 0.0
    tot_sp_vals = [
        "Total",
        total_leads,
        called_count,
        dnp_count,
        interested_count,
        enrolled_count,
        f"{total_sp_conv:.1f}%",
        total_paid
    ]
    for idx, val in enumerate(tot_sp_vals, start=1):
        c = ws_dash.cell(row=curr_sp_row, column=idx, value=val)
        c.font = font_total
        c.fill = total_row_fill
        c.border = total_border
        if idx == 8:
            c.number_format = '₹#,##0.00'
            c.alignment = right_align
        elif idx > 1:
            c.alignment = center_align
        else:
            c.alignment = left_align
    ws_dash.row_dimensions[curr_sp_row].height = 21

    dash_col_widths = {'A': 24, 'B': 14, 'C': 14, 'D': 18, 'E': 6, 'F': 26, 'G': 14, 'H': 18}
    for col_letter, w in dash_col_widths.items():
        ws_dash.column_dimensions[col_letter].width = w

    # =========================================================================
    # SHEET 2: Lead Details (All details + Call Status + Call Date + Last Updated)
    # =========================================================================
    ws_leads = wb.create_sheet(title="Filtered Leads" if is_filtered else "Lead Details")
    ws_leads.views.sheetView[0].showGridLines = True

    lead_headers = [
        "Lead ID",
        "Customer Name",
        "Contact Number",
        "Call Status",
        "Call Date",
        "Last Updated",
        "Lead Stage",
        "Sales Person",
        "City",
        "Center",
        "Category / Source",
        "Program",
        "Sport",
        "Package",
        "Amount Paid (INR)",
        "Pending Amount (INR)",
        "Payment Date",
        "Scheduled Reminder",
        "Date Added",
        "Time Slot",
        "Email",
        "Detailed Remarks",
        "Extra Notes",
        "Campaign Name",
        "Ad Name",
        "Platform"
    ]

    ws_leads.append(lead_headers)
    ws_leads.row_dimensions[1].height = 26
    ws_leads.freeze_panes = "A2"

    for col_idx in range(1, len(lead_headers) + 1):
        cell = ws_leads.cell(row=1, column=col_idx)
        cell.fill = blue_header_fill
        cell.font = font_header_11
        cell.alignment = center_align

    for l in leads:
        is_called = bool(l.get('call_done'))
        call_status_str = "Completed (Called)" if is_called else "New (Uncalled)"
        
        # Call Date: status_date or reminder_time or substr(last_updated_at, 1, 10)
        call_date = l.get('status_date') or ''
        if not call_date and is_called and l.get('last_updated_at'):
            call_date = str(l.get('last_updated_at'))[:10]
        if not call_date and is_called and l.get('reminder_time'):
            call_date = str(l.get('reminder_time'))[:10]
        if not call_date and not is_called:
            call_date = "Not Called Yet"

        last_updated_str = format_timestamp(l.get('last_updated_at'))

        row_vals = [
            l.get('id') or '',
            l.get('full_name') or '',
            l.get('phone_number') or '',
            call_status_str,
            call_date,
            last_updated_str,
            l.get('lead_stage') or 'New Lead',
            l.get('sales_person') or 'Unassigned',
            l.get('city') or '',
            l.get('center') or '',
            l.get('lead_source') or 'Meta Ad',
            l.get('training_program') or '',
            l.get('sport') or '',
            l.get('package') or '',
            float(l.get('amount_paid') or 0.0),
            float(l.get('pending_amount') or 0.0),
            l.get('payment_date') or '',
            l.get('reminder_time') or '',
            l.get('created_time') or '',
            l.get('time_slot') or '',
            l.get('email') or '',
            l.get('detailed_remarks') or '',
            l.get('extra_remarks') or '',
            l.get('campaign_name') or '',
            l.get('ad_name') or '',
            l.get('platform') or ''
        ]
        ws_leads.append(row_vals)

    # Style Lead Details rows
    for r_idx in range(2, ws_leads.max_row + 1):
        ws_leads.row_dimensions[r_idx].height = 20
        row_fill = zebra_fill if (r_idx % 2 == 0) else PatternFill(fill_type=None)
        
        for c_idx in range(1, len(lead_headers) + 1):
            cell = ws_leads.cell(row=r_idx, column=c_idx)
            cell.font = font_data
            cell.border = thin_border
            if row_fill.fill_type:
                cell.fill = row_fill
            
            if c_idx in [15, 16]:  # Amount Paid, Pending Amount
                cell.number_format = '₹#,##0.00'
                cell.alignment = right_align
            elif c_idx in [1, 3, 4, 5, 6, 7, 17, 18, 19]:
                cell.alignment = center_align
            else:
                cell.alignment = left_align

    # Column widths for Lead Details
    for col in ws_leads.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws_leads.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 40)

    # =========================================================================
    # SHEET 3: Call & Edit History (main_edits)
    # =========================================================================
    if edits:
        ws_edits = wb.create_sheet(title="Call & Edit History")
        ws_edits.views.sheetView[0].showGridLines = True
        ws_edits.freeze_panes = "A2"

        edits_headers = [
            "Edit ID", "Timestamp", "Lead ID", "Customer Name", "Phone Number", "City",
            "Previous Stage", "New Stage", "Package", "Scheduled Time", "Amount Paid (INR)", "Agent Notes", "Sales Person", "Edited By"
        ]
        ws_edits.append(edits_headers)
        ws_edits.row_dimensions[1].height = 26

        for col_idx in range(1, len(edits_headers) + 1):
            cell = ws_edits.cell(row=1, column=col_idx)
            cell.fill = sky_header_fill
            cell.font = font_header_11
            cell.alignment = center_align

        for e in edits:
            ws_edits.append([
                e.get('edit_id'),
                format_timestamp(e.get('edited_at')),
                e.get('lead_id') or '',
                e.get('lead_name') or '',
                e.get('phone_number') or '',
                e.get('city') or '',
                e.get('previous_stage') or '',
                e.get('new_stage') or '',
                e.get('package') or '',
                e.get('scheduled_time') or '',
                float(e.get('amount_paid') or 0.0),
                e.get('notes') or '',
                e.get('sales_person') or 'Unassigned',
                e.get('edited_by') or ''
            ])

        for r_idx in range(2, ws_edits.max_row + 1):
            ws_edits.row_dimensions[r_idx].height = 20
            row_fill = zebra_fill if (r_idx % 2 == 0) else PatternFill(fill_type=None)
            for c_idx in range(1, len(edits_headers) + 1):
                cell = ws_edits.cell(row=r_idx, column=c_idx)
                cell.font = font_data
                cell.border = thin_border
                if row_fill.fill_type:
                    cell.fill = row_fill
                if c_idx == 11:
                    cell.number_format = '₹#,##0.00'
                    cell.alignment = right_align
                elif c_idx in [1, 2, 5, 7, 8, 10]:
                    cell.alignment = center_align
                else:
                    cell.alignment = left_align

        for col in ws_edits.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws_edits.column_dimensions[col_letter].width = min(max(max_len + 3, 13), 40)

    return wb

@app.route('/api/export-excel', methods=['GET'])
@require_auth
def export_excel():
    stage = request.args.get('stage', 'all').strip()
    call_filter = request.args.get('call_status', 'all').strip().lower()

    is_filtered = any([
        request.args.get('search'),
        stage and stage != 'all',
        call_filter and call_filter != 'all',
        request.args.get('sales_person') and request.args.get('sales_person').lower() != 'all',
        request.args.get('source') and request.args.get('source').lower() != 'all',
        request.args.get('center'),
        request.args.get('city') and request.args.get('city').lower() != 'all',
        request.args.get('program'),
        request.args.get('date_preset') and request.args.get('date_preset').lower() != 'all',
        request.args.get('start_date'),
        request.args.get('end_date'),
        request.args.get('has_paid'),
        request.args.get('payment_status') and request.args.get('payment_status').lower() != 'all',
        request.args.get('filtered') == '1'
    ])

    filter_descriptions = []
    if request.args.get('search'):
        filter_descriptions.append(f"Search: '{request.args.get('search')}'")
    if stage and stage != 'all':
        filter_descriptions.append(f"Stage: {stage}")
    if call_filter and call_filter != 'all':
        filter_descriptions.append(f"Call Status: {call_filter.capitalize()}")
    if request.args.get('sales_person') and request.args.get('sales_person').lower() != 'all':
        filter_descriptions.append(f"Agent: {request.args.get('sales_person')}")
    if request.args.get('source') and request.args.get('source').lower() != 'all':
        filter_descriptions.append(f"Source: {request.args.get('source')}")
    if request.args.get('city') and request.args.get('city').lower() != 'all':
        filter_descriptions.append(f"City: {request.args.get('city')}")
    if request.args.get('date_preset') and request.args.get('date_preset').lower() != 'all':
        filter_descriptions.append(f"Date: {request.args.get('date_preset')}")

    filter_desc = " | ".join(filter_descriptions) if filter_descriptions else ""

    conn = get_db()
    cursor = conn.cursor()

    if is_filtered:
        query, params = build_leads_query(request.args)
        cursor.execute(query, params)
        leads = [dict(r) for r in cursor.fetchall()]

        edits = []
        if leads:
            lead_ids = [l['id'] for l in leads if l.get('id')]
            batch_size = 500
            for i in range(0, min(len(lead_ids), 2000), batch_size):
                batch = lead_ids[i:i + batch_size]
                placeholders = ','.join(['?'] * len(batch))
                cursor.execute(f'SELECT * FROM main_edits WHERE lead_id IN ({placeholders}) ORDER BY edit_id DESC LIMIT 1000', batch)
                edits.extend([dict(r) for r in cursor.fetchall()])
            edits.reverse()
    else:
        cursor.execute('SELECT * FROM leads ORDER BY row_index ASC')
        leads = [dict(r) for r in cursor.fetchall()]
        cursor.execute('SELECT * FROM main_edits ORDER BY edit_id DESC LIMIT 5000')
        edits = [dict(r) for r in cursor.fetchall()]
        edits.reverse()

    conn.close()

    # Build Excel Workbook with Dashboard Summary, Lead Details, and Call History
    wb = build_excel_export_workbook(leads, edits, is_filtered=is_filtered, filter_desc=filter_desc)

    now_tag = datetime.now().strftime("%Y-%m-%d")
    download_name = f"TIDA_Filtered_Leads_{now_tag}.xlsx" if is_filtered else f"TIDA_Leads_With_Dashboard_{now_tag}.xlsx"
    export_path = os.path.join(os.path.dirname(__file__), '..', download_name)
    wb.save(export_path)

    return send_file(export_path, as_attachment=True, download_name=download_name)

@app.route('/api/backup-db', methods=['GET'])
@require_admin
def backup_db():
    if os.path.exists(DB_PATH):
        now_str = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        try:
            backup_dir = os.path.join(os.path.dirname(DB_PATH), 'backups')
            os.makedirs(backup_dir, exist_ok=True)
            shutil.copy2(DB_PATH, os.path.join(backup_dir, f"leads_backup_{now_str}.db"))
        except Exception as e:
            print("Auto-backup warning:", e)
        return send_file(DB_PATH, as_attachment=True, download_name=f"tida_leads_backup_{now_str}.db")
    return jsonify({"error": "Database file not found"}), 404

@app.route('/api/apps-script-code', methods=['GET'])
@require_admin
def get_apps_script_code():
    code = """// Paste this script in your Google Sheet under: Extensions > Apps Script
// Then click "Deploy" > "New deployment" > Select type: "Web app"
// Set "Execute as": Me, "Who has access": Anyone
// Copy the Web App URL and paste it in TIDA Lead Manager Settings!

function doPost(e) {
  try {
    var data = JSON.parse(e.postData.contents);
    var ss = SpreadsheetApp.getActiveSpreadsheet();

    // 1. Log Import History
    if (data.action == 'log_import') {
      var histSheet = ss.getSheetByName('import_history');
      if (!histSheet) {
        histSheet = ss.insertSheet('import_history');
        histSheet.appendRow(['Filename', 'Category', 'Total Rows', 'Imported Rows', 'Skipped Rows', 'Status', 'Timestamp']);
        histSheet.getRange(1, 1, 1, 7).setBackground('#059669').setFontColor('#FFFFFF').setFontWeight('bold');
      }
      histSheet.appendRow([
        data.filename || '',
        data.category || '',
        data.total_rows || 0,
        data.imported_rows || 0,
        data.skipped_rows || 0,
        data.status || 'Completed',
        data.created_at || new Date().toISOString()
      ]);
      return ContentService.createTextOutput(JSON.stringify({status: 'success', message: 'Import logged'}))
        .setMimeType(ContentService.MimeType.JSON);
    }

    // 2. Update Notification Status (Complete / Dismiss)
    if (data.action == 'update_notification') {
      var notifSheet = ss.getSheetByName('notifications');
      if (notifSheet) {
        var nData = notifSheet.getDataRange().getValues();
        for (var n = 1; n < nData.length; n++) {
          var rowPhone = (nData[n][3] || '').toString();
          var rowSched = (nData[n][5] || '').toString();
          if (rowPhone == (data.phone_number || '') && (!data.scheduled_time || rowSched == data.scheduled_time)) {
            if (data.status_type == 'complete') {
              notifSheet.getRange(n + 1, 8).setValue(1); // Col 8: Is Completed
            } else if (data.status_type == 'dismiss') {
              notifSheet.getRange(n + 1, 9).setValue(1); // Col 9: Is Dismissed
            }
            break;
          }
        }
      }
      return ContentService.createTextOutput(JSON.stringify({status: 'success', message: 'Notification updated'}))
        .setMimeType(ContentService.MimeType.JSON);
    }

    // 3. Batch import new leads directly into Main sheet (Fast bulk insertion)
    if (data.action == 'batch_import' && data.leads && data.leads.length > 0) {
      var mainSheet = ss.getSheetByName('Main') || ss.getSheets()[0];
      if (mainSheet) {
        var rowsToAppend = [];
        for (var k = 0; k < data.leads.length; k++) {
          var ld = data.leads[k];
          var notes = ld.detailed_remarks || '';
          if (ld.lead_source && ld.lead_source !== 'Home Training') {
            var extraInfo = '[' + ld.lead_source;
            if (ld.package) extraInfo += ' • ' + ld.package;
            if (ld.amount) extraInfo += ' • Rs.' + ld.amount;
            if (ld.center) extraInfo += ' • ' + ld.center;
            extraInfo += '] ';
            notes = extraInfo + notes;
          }
          rowsToAppend.push([
            ld.id || '',
            ld.created_time || new Date().toISOString(),
            '', '', '', '', '', '', '', '', '', (ld.lead_source ? 'CSV (' + ld.lead_source + ')' : 'CSV Import'),
            ld.training_program || ld.sport || '',
            ld.time_slot || '',
            ld.full_name || '',
            ld.phone_number || '',
            ld.city || ld.center || '',
            ld.email || '',
            ld.lead_stage || 'New Lead',
            notes,
            '', '', '', '', '', '',
            ld.sales_person || 'Unassigned'
          ]);
        }
        if (rowsToAppend.length > 0) {
          var lastRow = mainSheet.getLastRow();
          mainSheet.getRange(lastRow + 1, 1, rowsToAppend.length, rowsToAppend[0].length).setValues(rowsToAppend);
        }
      }
      return ContentService.createTextOutput(JSON.stringify({status: 'success', imported: data.leads.length}))
        .setMimeType(ContentService.MimeType.JSON);
    }
    
    // 3.5 Bulk update phone numbers in Main sheet if missing
    if (data.action == 'sync_phones' && data.phones && data.phones.length > 0) {
      var mainSheet = ss.getSheetByName('Main') || ss.getSheets()[0];
      if (mainSheet) {
        var dataRange = mainSheet.getDataRange().getValues();
        var phoneMap = {};
        for (var p = 0; p < data.phones.length; p++) {
          phoneMap[data.phones[p].id] = data.phones[p].phone;
        }
        for (var r = 1; r < dataRange.length; r++) {
          var rowId = dataRange[r][0];
          if (phoneMap[rowId] && (!dataRange[r][15] || dataRange[r][15].toString().trim() === '')) {
            mainSheet.getRange(r + 1, 16).setValue(phoneMap[rowId]);
          }
        }
      }
      return ContentService.createTextOutput(JSON.stringify({status: 'success', message: 'Phones synced'}))
        .setMimeType(ContentService.MimeType.JSON);
    }
    var editSheet = ss.getSheetByName('main_edits');
    if (!editSheet) {
      editSheet = ss.insertSheet('main_edits');
      editSheet.appendRow([
        'Timestamp', 'Lead ID', 'Lead Name', 'Phone Number', 'City',
        'Previous Stage', 'New Stage', 'Scheduled Time', 'Amount Paid', 'Notes', 'Sales Person', 'Edited By'
      ]);
      editSheet.getRange(1, 1, 1, 12).setBackground('#0284C7').setFontColor('#FFFFFF').setFontWeight('bold');
    }
    
    // Append the edit record
    editSheet.appendRow([
      data.edited_at || new Date().toISOString(),
      data.lead_id || '',
      data.lead_name || '',
      data.phone_number || '',
      data.city || '',
      data.previous_stage || '',
      data.new_stage || '',
      data.scheduled_time || '',
      data.amount_paid || 0,
      data.notes || '',
      data.sales_person || 'Unassigned',
      data.edited_by || 'Sales Agent'
    ]);

    // 5. If scheduled_time is set, check or create 'notifications' sheet so reminders persist!
    if (data.scheduled_time && data.scheduled_time !== '') {
      var notifSheet = ss.getSheetByName('notifications');
      if (!notifSheet) {
        notifSheet = ss.insertSheet('notifications');
        notifSheet.appendRow([
          'ID', 'Lead ID', 'Lead Name', 'Phone Number', 'Reminder Type', 'Scheduled Time',
          'Message', 'Is Completed', 'Is Dismissed', 'Created At'
        ]);
        notifSheet.getRange(1, 1, 1, 10).setBackground('#7C3AED').setFontColor('#FFFFFF').setFontWeight('bold');
      }
      var cleanP = (data.phone_number || '').replace('p:', '').trim();
      var notifMsg = (data.new_stage || 'Follow Up') + ' call scheduled with ' + (data.lead_name || 'Lead') + ' (' + cleanP + ') for ' + data.scheduled_time;
      notifSheet.appendRow([
        'notif_' + new Date().getTime(),
        data.lead_id || '',
        data.lead_name || '',
        data.phone_number || '',
        data.new_stage || 'Follow Up',
        data.scheduled_time || '',
        notifMsg,
        0,
        0,
        data.edited_at || new Date().toISOString()
      ]);
    }
    
    // 6. Optionally update the row in 'Main' sheet
    var mainSheet = ss.getSheetByName('Main');
    if (mainSheet && data.lead_id) {
      var dataRange = mainSheet.getDataRange().getValues();
      var headers = dataRange[0];
      var spColIdx = -1;
      for (var h = 0; h < headers.length; h++) {
        var hl = (headers[h] || '').toString().toLowerCase();
        if (hl.indexOf('sales') !== -1 || hl.indexOf('assigned') !== -1 || hl.indexOf('caller') !== -1) {
          spColIdx = h;
          break;
        }
      }

        for (var i = 1; i < dataRange.length; i++) {
        // Match by Col A (id) or Col P (phone)
        if (dataRange[i][0] == data.lead_id || dataRange[i][15] == data.phone_number) {
          // Preserve / Backfill Phone Number in Col P (Col 16) if blank
          if (data.phone_number && (!dataRange[i][15] || dataRange[i][15].toString().trim() === '')) {
            mainSheet.getRange(i + 1, 16).setValue(data.phone_number);
          }
          // Col S (Col 19) is Lead Stage
          mainSheet.getRange(i + 1, 19).setValue(data.new_stage);
          // Col T (Col 20) is Detailed Remarks
          if (data.notes) {
            var existingRemarks = dataRange[i][19] || '';
            if (existingRemarks.indexOf(data.notes) === -1) {
              var newRemarks = '[' + new Date().toLocaleDateString() + ' ' + data.new_stage + ']: ' + data.notes + '\\n' + existingRemarks;
              mainSheet.getRange(i + 1, 20).setValue(newRemarks);
            }
          }
          // Update Sales Person if column found
          if (spColIdx !== -1 && data.sales_person && data.sales_person !== 'Unassigned') {
            mainSheet.getRange(i + 1, spColIdx + 1).setValue(data.sales_person);
          }
          break;
        }
      }
    }
    
    return ContentService.createTextOutput(JSON.stringify({status: 'success'}))
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(JSON.stringify({status: 'error', message: err.toString()}))
      .setMimeType(ContentService.MimeType.JSON);
  }
}
"""
    return jsonify({"code": code})


STOP_WORDS_FOR_FILTER = [
    r'\bleads\b', r'\blead\b', r'\bdata\b', r'\blist\b', r'\bshow\b', r'\bme\b',
    r'\bgive\b', r'\bfind\b', r'\bsearch\b', r'\bfilter\b', r'\bwhere\b', r'\bis\b',
    r'\bwritten\b', r'\ball\b', r'\bwant\b', r'\bi\b', r'\bfor\b', r'\bof\b',
    r'\bin\b', r'\bfrom\b', r'\bplease\b', r'\bcan\b', r'\byou\b', r'\bget\b',
    r'\bview\b', r'\bopen\b', r'\bnumbers\b', r'\bnumber\b'
]

def extract_filter_keyword(text):
    cleaned = re.sub(r'[^\w\s]', ' ', text.lower())
    for p in STOP_WORDS_FOR_FILTER:
        cleaned = re.sub(p, ' ', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()

def get_filter_counts(raw_keyword):
    kw_clean = raw_keyword.lower().strip()
    search_terms = SPORT_SYNONYMS.get(kw_clean, [kw_clean])
    conn = get_db()
    cursor = conn.cursor()
    cte = """
    WITH partitioned_leads AS (
        SELECT 
            leads.*,
            ROW_NUMBER() OVER (
                PARTITION BY CASE WHEN clean_phone(phone_number) != '' THEN clean_phone(phone_number) ELSE id END
                ORDER BY 
                    CASE WHEN COALESCE(amount_paid, 0) > 0 THEN 1 ELSE 0 END DESC,
                    COALESCE(amount_paid, 0) DESC,
                    row_index DESC, 
                    id DESC
            ) as rn
        FROM leads
    )
    SELECT * FROM partitioned_leads WHERE rn = 1 AND (lead_stage IS NULL OR lead_stage != 'Already Enrolled')
    """
    or_clauses = []
    params = []
    for term in search_terms:
        pat = f"%{term}%"
        or_clauses.append("""(
            LOWER(full_name) LIKE ? OR
            LOWER(phone_number) LIKE ? OR
            LOWER(city) LIKE ? OR
            LOWER(training_program) LIKE ? OR
            LOWER(sales_person) LIKE ? OR
            LOWER(COALESCE(center, '')) LIKE ? OR
            LOWER(COALESCE(sport, '')) LIKE ? OR
            LOWER(COALESCE(package, '')) LIKE ? OR
            LOWER(COALESCE(lead_source, '')) LIKE ?
        )""")
        params.extend([pat] * 9)
        
    where_match = f" AND ({' OR '.join(or_clauses)})"
    
    # Total
    q_all = cte + where_match
    q_all_cnt = q_all.replace('SELECT * FROM partitioned_leads', 'SELECT COUNT(*) as cnt FROM partitioned_leads', 1)
    cursor.execute(q_all_cnt, params)
    total_cnt = cursor.fetchone()['cnt']
    
    # Pending Payments (attempted payment / pending status BUT NOT YET COMPLETED PAID)
    q_pending = cte + where_match + " AND (LOWER(COALESCE(lead_source, '')) = 'pending payment' OR COALESCE(pending_amount, 0) > 0) AND (COALESCE(amount_paid, 0) = 0 AND (lead_stage IS NULL OR lead_stage != 'Enrolled'))"
    q_pending_cnt = q_pending.replace('SELECT * FROM partitioned_leads', 'SELECT COUNT(*) as cnt FROM partitioned_leads', 1)
    cursor.execute(q_pending_cnt, params)
    pending_cnt = cursor.fetchone()['cnt']
    
    # Complete Payments
    q_complete = cte + where_match + " AND (COALESCE(amount_paid, 0) > 0 OR lead_stage = 'Enrolled')"
    q_complete_cnt = q_complete.replace('SELECT * FROM partitioned_leads', 'SELECT COUNT(*) as cnt FROM partitioned_leads', 1)
    cursor.execute(q_complete_cnt, params)
    complete_cnt = cursor.fetchone()['cnt']
    
    conn.close()
    return {
        'keyword': raw_keyword,
        'total': total_cnt,
        'all': total_cnt,
        'pending': pending_cnt,
        'complete': complete_cnt
    }

@app.route('/api/chatbot', methods=['POST'])
@require_auth
def chatbot_query():
    data = request.json or {}
    message = (data.get('message') or '').strip()
    msg_lower = message.lower()

    if not msg_lower:
        return jsonify({
            "reply": "Hello! 👋 Type any filter (e.g. **Badminton leads**, **Patiala**, **Football**, **Martial Arts**, or a phone number) to explore leads instantly!",
            "has_dev_contact": False
        })

    # A. Active Filter Context selection (user answering Pending / Complete / All or clicking option)
    filter_context = data.get('filter_context') or {}
    ctx_kw = (filter_context.get('keyword') or '').strip()
    ctx_type = (data.get('list_type') or '').strip().lower()

    if ctx_kw:
        chosen_type = None
        if ctx_type in ['pending', 'complete', 'all']:
            chosen_type = ctx_type
        elif any(w in msg_lower for w in ['1', 'pending', 'unpaid', 'attempt']):
            chosen_type = 'pending'
        elif any(w in msg_lower for w in ['2', 'complete', 'completed', 'paid', 'enrolled', 'success']):
            chosen_type = 'complete'
        elif any(w in msg_lower for w in ['3', 'all', 'everything', 'entire', 'full', 'both']):
            chosen_type = 'all'

        if chosen_type:
            counts = get_filter_counts(ctx_kw)
            display_name = ctx_kw.title()
            cnt = counts.get(chosen_type, counts.get('total', 0))
            label_map = {
                'pending': 'Pending Payments List',
                'complete': 'Complete Payment List',
                'all': 'All Leads List'
            }
            lbl = label_map.get(chosen_type, 'All Leads List')
            reply = (
                f"🎯 **Selected: {lbl} for {display_name}**\n\n"
                f"Found **{cnt} leads** matching your selection.\n\n"
                f"Click the button below to load and explore all {cnt} leads directly in your Dashboard:"
            )
            return jsonify({
                "reply": reply,
                "action": "explore_dashboard",
                "action_label": f"🚀 Explore {cnt} {display_name} Leads in Dashboard",
                "filter_keyword": ctx_kw,
                "display_name": display_name,
                "list_type": chosen_type,
                "lead_count": cnt
            })

    # B. Phone Number Customer Lookup (detects 10-digit phone numbers, +91 prefixes, or formatted numbers)
    phone_match = re.search(r'(\+?\d[\d\s\-]{8,14}\d)', message)
    if phone_match:
        digits = re.sub(r'\D', '', phone_match.group(0))
        if len(digits) >= 10:
            phone_suffix = digits[-10:]
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM leads WHERE phone_number LIKE ? ORDER BY row_index DESC",
                (f"%{phone_suffix}%",)
            )
            leads = [dict(r) for r in cursor.fetchall()]
            conn.close()

            if leads:
                lead = leads[0]
                clean_phone_num = re.sub(r'[^0-9+]', '', lead.get('phone_number') or '').replace('p:', '')

                reply = f"👤 **Customer Data Found:**\n\n"
                reply += f"• **Customer Name**: **{lead.get('full_name') or 'Prospect'}**\n"
                reply += f"• **Contact Number**: `{clean_phone_num}`\n"
                reply += f"• **Category / Source**: {lead.get('lead_source') or 'Home Training'}\n"
                reply += f"• **Lead Stage**: **{lead.get('lead_stage') or 'New Lead'}**\n"

                if lead.get('sport'):
                    reply += f"• **Sport**: {lead.get('sport')}\n"
                elif lead.get('training_program'):
                    reply += f"• **Training Program**: {lead.get('training_program')}\n"

                if lead.get('package'):
                    reply += f"• **Package**: {lead.get('package')}\n"

                amt = lead.get('amount_paid')
                if amt and float(amt) > 0:
                    amt_label = "Attempted Fee" if lead.get('lead_source') == 'Pending Payment' else "Paid Amount"
                    reply += f"• **{amt_label}**: ₹{float(amt):,.0f}\n"

                loc = lead.get('center') or lead.get('city')
                if loc:
                    reply += f"• **Center / Location**: {loc}\n"

                if lead.get('time_slot'):
                    reply += f"• **Preferred Slot**: {lead.get('time_slot')}\n"

                sp = lead.get('sales_person') or 'Unassigned'
                reply += f"• **Assigned Sales Person**: {sp}\n"

                if lead.get('created_time'):
                    reply += f"• **Date / Created**: {lead.get('created_time')}\n"

                remarks = lead.get('detailed_remarks')
                if remarks:
                    reply += f"\n📝 **Remarks & Notes History**:\n{remarks}\n"
                else:
                    reply += "\n📝 **Remarks**: No prior remarks recorded.\n"

                if len(leads) > 1:
                    reply += f"\n*(Note: Found {len(leads)} matching records for this number)*"

                return jsonify({
                    "reply": reply,
                    "has_dev_contact": False,
                    "action": "open_lead_modal",
                    "action_label": f"📋 Open {lead.get('full_name')}'s Full Profile",
                    "lead_id": lead.get('id'),
                    "phone": clean_phone_num
                })
            else:
                reply = (
                    f"🔍 **No Customer Found for Phone: {phone_suffix}**\n\n"
                    f"We searched the entire database but couldn't find any lead matching this contact number.\n\n"
                    f"• Please check the 10-digit number.\n"
                    f"• If this is a new lead, you can upload it using **Import Sheet** or click **Sync Now**.\n"
                    f"• If you have any doubt, reach out to my Developer!"
                )
                return jsonify({
                    "reply": reply,
                    "has_dev_contact": True,
                    "action": "whatsapp_dev",
                    "action_label": "💬 Ask Developer (7973799859)",
                    "url": f"https://wa.me/917973799859?text=Hi%20Developer%2C%20lead%20with%20phone%20{phone_suffix}%20not%20found"
                })

    # C. Greetings (Exact word match)
    words = set(re.findall(r'\b\w+\b', msg_lower))
    if words.intersection({'hi', 'hello', 'hey', 'namaste', 'hola'}) and len(words) <= 3:
        return jsonify({
            "reply": (
                "Hello! 👋 I am your **TIDA Sports Assistant**.\n\n"
                "I can filter any leads instantly across the database:\n"
                "• **Sports**: Type `Badminton leads`, `Football`, `Martial Arts`, `Cricket`, etc.\n"
                "• **Locations**: Type `Patiala`, `Moga`, `Chandigarh`, etc.\n"
                "• **Status**: Type `Pending Payments` or enter a 10-digit customer phone.\n\n"
                "Just type what you're looking for, and I'll give you **Pending Payments**, **Complete Payments**, or **All Leads** with a button to explore in your Dashboard!"
            ),
            "has_dev_contact": False
        })

    # D. Help Guides (when not asking for a filter or leads)
    if any(k in msg_lower for k in ['how to import', 'import csv', 'upload csv', 'csv format', 'sample csv']):
        reply = (
            "📥 **How to Import Leads:**\n\n"
            "1. Click the **Import Sheet** button in the top navigation.\n"
            "2. **Step 1 - Download Sample**: We support 3 formats:\n"
            "   - **💳 Pending Payments**: For customers who attempted payment (Package, Amount, Center, Sport).\n"
            "   - **🏬 Center Traffic**: For users who viewed a center venue.\n"
            "   - **🏠 Home Training**: Standard Meta Ads leads.\n"
            "3. **Step 2 - Upload CSV**: Upload your file. Headers & lead types are auto-detected!\n\n"
            "💡 *Note: The file must be in `.csv` format (in Excel, choose 'Save As CSV').*"
        )
        return jsonify({
            "reply": reply,
            "action": "open_import",
            "action_label": "📥 Open Import Sheet Window",
            "has_dev_contact": False
        })

    if any(k in msg_lower for k in ['explain stage', 'explain lead stage', 'what is dnp', 'lead stages', 'dnp callback']):
        reply = (
            "🏷️ **Lead Stages & Actions:**\n\n"
            "• **DNP (Did Not Pick)**: For missed calls. Pick a callback time (+15m, +30m, +1h, Tomorrow 10am). An alarm will ring when due!\n"
            "• **Follow Up**: For prospects requesting later contact. Pick a specific callback date and time.\n"
            "• **Callback required**: For prospects who asked for a callback or need to be called back.\n"
            "• **Visit Schedule**: When a trial workout or center visit is scheduled.\n"
            "• **Enrolled**: Enter the paid amount to automatically update revenue and marked call completed.\n"
            "• **Already Enrolled**: Lead is already an existing active TIDA member.\n"
            "• **Not Interested**: Concludes the lead lifecycle.\n"
            "• **Wrong Number**: Incorrect or invalid contact number.\n"
            "• **Out of Service**: Number is temporarily or permanently unreachable.\n"
            "• **Switch Off**: Phone is switched off or powered down."
        )
        return jsonify({
            "reply": reply,
            "has_dev_contact": False
        })

    if any(k in msg_lower for k in ['how to sync', 'sheet sync', 'sync with google', 'sync now']):
        reply = (
            "🔄 **Google Sheets 2-Way Sync:**\n\n"
            "• **Pulling**: Click **Sync Now** to pull new rows and sales team members from your Google Sheet.\n"
            "• **Real-Time Push**: Any remark or stage change is automatically pushed to Google Sheet Main & main_edits via Webhook.\n"
            "• **Batch Import**: Imported CSV leads are pushed to your Google Sheet automatically in the background!"
        )
        return jsonify({
            "reply": reply,
            "action": "sync_sheet",
            "action_label": "🔄 Sync Google Sheet Now",
            "has_dev_contact": False
        })

    if any(k in msg_lower for k in ['contact developer', 'dev support', 'reach developer', 'whatsapp developer']):
        dev_reply = (
            "🤖 **Need Developer Support?**\n\n"
            "Please contact my Developer directly for assistance, bug reports, or custom features:\n\n"
            "• **Developer / Tech Team**: +91 7973799859\n"
            "• **Available**: 24/7 on WhatsApp"
        )
        return jsonify({
            "reply": dev_reply,
            "has_dev_contact": True,
            "action": "whatsapp_dev",
            "action_label": "💬 WhatsApp Developer (7973799859)",
            "url": "https://wa.me/917973799859?text=Hi%20Developer%2C%20I%20have%20a%20query%20regarding%20TIDA%20Lead%20Manager"
        })

    # E. Compound Filter Query (e.g. "badminton pending leads" or "football complete leads")
    extracted_kw = extract_filter_keyword(msg_lower)
    if any(w in msg_lower for w in ['pending', 'unpaid', 'attempt']) and extracted_kw and extracted_kw != 'pending':
        sub_kw = re.sub(r'\bpending\b|\bpayments?\b', '', extracted_kw).strip()
        if sub_kw:
            counts = get_filter_counts(sub_kw)
            cnt = counts['pending']
            d_name = sub_kw.title()
            reply = (
                f"🎯 **Found {cnt} Pending Payment Leads for {d_name}**\n\n"
                f"• 💳 **Pending Payments**: {cnt} leads\n"
                f"• ✅ **Complete Payment**: {counts['complete']} leads\n"
                f"• 📋 **All Leads**: {counts['total']} leads\n\n"
                f"Click below to explore these {cnt} leads in your Dashboard:"
            )
            return jsonify({
                "reply": reply,
                "action": "explore_dashboard",
                "action_label": f"🚀 Explore {cnt} {d_name} Leads in Dashboard",
                "filter_keyword": sub_kw,
                "display_name": d_name,
                "list_type": "pending",
                "lead_count": cnt
            })

    if any(w in msg_lower for w in ['complete', 'paid', 'enrolled']) and extracted_kw:
        sub_kw = re.sub(r'\bcomplete\b|\bpayments?\b|\bpaid\b|\benrolled\b', '', extracted_kw).strip()
        if sub_kw:
            counts = get_filter_counts(sub_kw)
            cnt = counts['complete']
            d_name = sub_kw.title()
            reply = (
                f"🎯 **Found {cnt} Complete Payment Leads for {d_name}**\n\n"
                f"• ✅ **Complete Payment**: {cnt} leads\n"
                f"• 💳 **Pending Payments**: {counts['pending']} leads\n"
                f"• 📋 **All Leads**: {counts['total']} leads\n\n"
                f"Click below to explore these {cnt} leads in your Dashboard:"
            )
            return jsonify({
                "reply": reply,
                "action": "explore_dashboard",
                "action_label": f"🚀 Explore {cnt} {d_name} Leads in Dashboard",
                "filter_keyword": sub_kw,
                "display_name": d_name,
                "list_type": "complete",
                "lead_count": cnt
            })

    # F. Standard Smart Filter Inquiry (e.g. "badminton leads", "Patiala", "Moga", "Football", "Martial Arts", "pending")
    target_filter = extracted_kw or msg_lower
    counts = get_filter_counts(target_filter)
    display_name = target_filter.title()

    reply = (
        f"🎯 **Filter Recognized: {display_name}**\n\n"
        f"I found **{counts['total']} leads** matching **\"{display_name}\"**.\n\n"
        f"Which list would you like to explore?\n"
        f"1️⃣ **💳 Pending Payments List** ({counts['pending']} leads)\n"
        f"2️⃣ **✅ Complete Payment List** ({counts['complete']} leads)\n"
        f"3️⃣ **📋 All Leads List** ({counts['total']} leads)\n\n"
        f"👇 *Select an option below or type 1, 2, or 3:*"
    )

    return jsonify({
        "reply": reply,
        "filter_detected": True,
        "filter_keyword": target_filter,
        "display_name": display_name,
        "counts": counts,
        "options": [
            {
                "id": "pending",
                "label": f"💳 Pending Payments List ({counts['pending']})",
                "badge": f"{counts['pending']} leads",
                "filter_keyword": target_filter,
                "list_type": "pending"
            },
            {
                "id": "complete",
                "label": f"✅ Complete Payment List ({counts['complete']})",
                "badge": f"{counts['complete']} leads",
                "filter_keyword": target_filter,
                "list_type": "complete"
            },
            {
                "id": "all",
                "label": f"📋 All Leads List ({counts['total']})",
                "badge": f"{counts['total']} leads",
                "filter_keyword": target_filter,
                "list_type": "all"
            }
        ]
    })


if __name__ == '__main__':
    from werkzeug.serving import ThreadedWSGIServer
    ThreadedWSGIServer.request_queue_size = 256
    ThreadedWSGIServer.daemon_threads = True
    port = int(os.environ.get('PORT', 5000))
    debug_mode = os.environ.get('FLASK_DEBUG', '').strip() == '1'
    print(f"Starting TIDA Lead Manager on http://localhost:{port} (threaded, backlog=256)")
    app.run(host='0.0.0.0', port=port, debug=debug_mode, threaded=True, use_reloader=debug_mode)
