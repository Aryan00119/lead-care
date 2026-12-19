import hashlib
import sqlite3
import csv
import os
import shutil
import requests
import re
import threading
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import unquote

IST = ZoneInfo('Asia/Kolkata')

def get_ist_now():
    return datetime.now(IST)

def get_ist_iso():
    return datetime.now(IST).isoformat()

try:
    import psycopg2
    from psycopg2.extras import execute_batch, RealDictCursor
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False

def _load_dotenv_file():
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env')
    if os.path.exists(env_path):
        try:
            with open(env_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#') or '=' not in line:
                        continue
                    k, v = line.split('=', 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k and k not in os.environ:
                        os.environ[k] = v
        except Exception:
            pass

_load_dotenv_file()

AUTH_SALT = os.environ.get('TIDA_AUTH_SALT', "TIDA_SPORTS_SECURE_AUTH_SALT_2026")

DEFAULT_SUPABASE_URL = None
SUPABASE_URL = os.environ.get('SUPABASE_URL') or os.environ.get('DATABASE_URL')

def hash_password(password: str) -> str:
    return hashlib.sha256((AUTH_SALT + str(password)).encode('utf-8')).hexdigest()

def verify_password(password: str, hashed: str) -> bool:
    return hash_password(password) == hashed

def get_supabase_conn():
    if not SUPABASE_URL or not PSYCOPG2_AVAILABLE:
        return None
    try:
        url = SUPABASE_URL
        if '://' in url:
            proto, body = url.split('://', 1)
            if '@' in body:
                user_pass, host_part = body.rsplit('@', 1)
                user, password = user_pass.split(':', 1) if ':' in user_pass else (user_pass, '')
                password = unquote(password)
                host_port, dbname = host_part.split('/', 1) if '/' in host_part else (host_part, 'postgres')
                if '?' in dbname: dbname = dbname.split('?')[0]
                host, port = host_port.split(':', 1) if ':' in host_port else (host_port, '5432')
                return psycopg2.connect(
                    user=user,
                    password=password,
                    host=host,
                    port=int(port),
                    dbname=dbname,
                    sslmode='require',
                    connect_timeout=15
                )
        return psycopg2.connect(url, sslmode='require', connect_timeout=15)
    except Exception as e:
        print("Supabase connection warning:", e)
        return None

def save_credentials_to_supabase(email, password, role='Sales Person', name='', sales_person_name='', is_active=1):
    # Save directly to Cloud Database users table
    try:
        conn = get_supabase_conn()
        if conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO users (email, password_hash, role, name, sales_person_name, is_active, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (email) DO UPDATE SET
                    password_hash = EXCLUDED.password_hash,
                    role = EXCLUDED.role,
                    name = EXCLUDED.name,
                    sales_person_name = EXCLUDED.sales_person_name,
                    is_active = EXCLUDED.is_active;
            """, (email.strip().lower(), hash_password(password), role, name, sales_person_name, is_active, datetime.now().isoformat()))
            conn.commit()
            cur.close()
            conn.close()
    except Exception as e:
        print("Supabase save credentials warning:", e)

def delete_user_from_supabase(email):
    try:
        conn = get_supabase_conn()
        if conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM users WHERE LOWER(email) = %s", (email.strip().lower(),))
            conn.commit()
            cur.close()
            conn.close()
    except Exception as e:
        print("Supabase delete user warning:", e)

def save_credentials_to_gsheet(email, password, role='Sales Person', name='', sales_person_name='', is_active=1):
    save_credentials_to_supabase(email, password, role, name, sales_person_name, is_active)

IS_SERVERLESS = bool(os.environ.get('VERCEL') or os.environ.get('AWS_LAMBDA_FUNCTION_NAME') or os.environ.get('LAMBDA_TASK_ROOT'))

if IS_SERVERLESS:
    TMP_DIR = '/tmp'
    DB_PATH = os.path.join(TMP_DIR, 'leads.db')
    CSV_PATH = os.path.join(TMP_DIR, 'main_sheet.csv')

    bundled_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'leads.db')
    if not os.path.exists(DB_PATH) and os.path.exists(bundled_db):
        try:
            shutil.copy2(bundled_db, DB_PATH)
        except Exception as e:
            print("Warning copying bundled DB to /tmp:", e)

    bundled_csv = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'main_sheet.csv')
    if not os.path.exists(CSV_PATH) and os.path.exists(bundled_csv):
        try:
            shutil.copy2(bundled_csv, CSV_PATH)
        except Exception as e:
            print("Warning copying bundled CSV to /tmp:", e)
else:
    DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'leads.db')
    CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'main_sheet.csv')

DEFAULT_GSHEET_URL = 'https://docs.google.com/spreadsheets/d/17WpY4vbu0oQ828Jwd90C4pCcHppDDfwUrCiyBQpyMV4/gviz/tq?tqx=out:csv&sheet=Main'
DEFAULT_WEBHOOK_URL = 'https://script.google.com/macros/s/AKfycbxLb-ScHULhlGsOqytoR4tPJuuz086r1AcOT8sEQDG1XYu3YXGTnLvh1l1lgDzN-uDbuA/exec'

DEFAULT_SALES_PERSONS = [
    'Shalu Thakur',
    'Jyoti Chaudhry',
    'Jyoti Kanaujia',
    'Subi Kumari',
    'Simranjeet Kaur',
    'Khushi',
    'Shivdutt',
    'Manjeet',
    'Rishab',
    'Suhail Kanwar',
    'Harpreet Kaur',
    'Jagjeet Kaur'
]

def normalize_date_str(date_str):
    if not date_str:
        return ''
    s = str(date_str).strip()
    if not s:
        return ''
    if s.startswith('2027-01-14'):
        return '2026-10-14'
    if len(s) >= 10 and s[4] == '-' and s[7] == '-':
        return s[:10]

    formats = (
        '%d-%b-%Y', '%d %b %Y', '%d-%B-%Y', '%d %B %Y',
        '%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y',
        '%d/%m/%y', '%d-%m-%y', '%d.%m.%y',
        '%Y-%m-%d', '%Y/%m/%d', '%b %d, %Y', '%B %d, %Y',
        '%m/%d/%Y', '%m-%d-%Y'
    )
    for fmt in formats:
        for candidate in [s, s.split()[0].strip().rstrip(','), s[:11].strip().rstrip(',')]:
            try:
                dt = datetime.strptime(candidate, fmt)
                res = dt.strftime('%Y-%m-%d')
                if res.startswith('2027-01-14'):
                    return '2026-10-14'
                return res
            except Exception:
                pass
    return s[:10]

norm_date = normalize_date_str

def clean_phone_number(phone):
    if not phone:
        return ''
    import re
    s = re.sub(r'\D', '', str(phone).strip())
    if len(s) == 12 and s.startswith('91'):
        return s[2:]
    if len(s) == 11 and s.startswith('0'):
        return s[1:]
    return s

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA cache_size = -64000;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA mmap_size = 268435456;")
    except Exception:
        pass
    conn.create_function('norm_date', 1, normalize_date_str)
    conn.create_function('clean_phone', 1, clean_phone_number)
    return conn

LEAD_COLUMNS = [
    'id', 'row_index', 'created_time', 'ad_id', 'ad_name', 'adset_id', 'adset_name',
    'campaign_id', 'campaign_name', 'form_id', 'form_name', 'is_organic', 'platform',
    'training_program', 'time_slot', 'full_name', 'phone_number', 'city', 'email',
    'lead_stage', 'detailed_remarks', 'extra_remarks', 'updated_status',
    'amount_paid', 'reminder_time', 'reminder_type', 'call_done', 'last_updated_at',
    'sales_person', 'center', 'sport', 'package', 'lead_source', 'pending_amount', 'payment_date',
    'status_date', 'school_name', 'dob', 'gender', 'student_class'
]

def save_lead_to_supabase(lead_dict):
    conn = get_supabase_conn()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        cols = ", ".join(LEAD_COLUMNS)
        vals = ", ".join([f"%({c})s" for c in LEAD_COLUMNS])
        safe_dict = {c: lead_dict.get(c, None) for c in LEAD_COLUMNS}
        if safe_dict.get('amount_paid') is None: safe_dict['amount_paid'] = 0.0
        if safe_dict.get('pending_amount') is None: safe_dict['pending_amount'] = 0.0
        if safe_dict.get('call_done') is None: safe_dict['call_done'] = 0

        query = f"""
        INSERT INTO leads ({cols}) VALUES ({vals})
        ON CONFLICT (id) DO UPDATE SET
            row_index = COALESCE(EXCLUDED.row_index, leads.row_index),
            created_time = COALESCE(EXCLUDED.created_time, leads.created_time),
            lead_source = COALESCE(EXCLUDED.lead_source, leads.lead_source),
            city = COALESCE(EXCLUDED.city, leads.city),
            lead_stage = EXCLUDED.lead_stage,
            detailed_remarks = EXCLUDED.detailed_remarks,
            amount_paid = EXCLUDED.amount_paid,
            pending_amount = EXCLUDED.pending_amount,
            payment_date = EXCLUDED.payment_date,
            status_date = EXCLUDED.status_date,
            sales_person = EXCLUDED.sales_person,
            package = EXCLUDED.package,
            center = EXCLUDED.center,
            sport = EXCLUDED.sport,
            school_name = COALESCE(EXCLUDED.school_name, leads.school_name),
            dob = COALESCE(EXCLUDED.dob, leads.dob),
            gender = COALESCE(EXCLUDED.gender, leads.gender),
            student_class = COALESCE(EXCLUDED.student_class, leads.student_class),
            call_done = EXCLUDED.call_done,
            reminder_time = EXCLUDED.reminder_time,
            reminder_type = EXCLUDED.reminder_type,
            last_updated_at = EXCLUDED.last_updated_at;
        """
        cur.execute(query, safe_dict)
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception as e:
        print("save_lead_to_supabase error:", e)
        try: conn.close()
        except: pass
        return False

def save_batch_leads_to_supabase(leads_list):
    if not leads_list:
        return True
    conn = get_supabase_conn()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        cols = ", ".join(LEAD_COLUMNS)
        vals = ", ".join([f"%({c})s" for c in LEAD_COLUMNS])
        
        safe_rows = []
        for l in leads_list:
            d = {c: l.get(c, None) for c in LEAD_COLUMNS}
            if d.get('amount_paid') is None: d['amount_paid'] = 0.0
            if d.get('pending_amount') is None: d['pending_amount'] = 0.0
            if d.get('call_done') is None: d['call_done'] = 0
            safe_rows.append(d)

        query = f"""
        INSERT INTO leads ({cols}) VALUES ({vals})
        ON CONFLICT (id) DO UPDATE SET
            row_index = COALESCE(EXCLUDED.row_index, leads.row_index),
            created_time = COALESCE(EXCLUDED.created_time, leads.created_time),
            lead_source = COALESCE(EXCLUDED.lead_source, leads.lead_source),
            city = COALESCE(EXCLUDED.city, leads.city),
            lead_stage = EXCLUDED.lead_stage,
            detailed_remarks = EXCLUDED.detailed_remarks,
            amount_paid = EXCLUDED.amount_paid,
            pending_amount = EXCLUDED.pending_amount,
            payment_date = EXCLUDED.payment_date,
            status_date = EXCLUDED.status_date,
            sales_person = EXCLUDED.sales_person,
            package = EXCLUDED.package,
            center = EXCLUDED.center,
            sport = EXCLUDED.sport,
            school_name = COALESCE(EXCLUDED.school_name, leads.school_name),
            dob = COALESCE(EXCLUDED.dob, leads.dob),
            gender = COALESCE(EXCLUDED.gender, leads.gender),
            student_class = COALESCE(EXCLUDED.student_class, leads.student_class),
            call_done = EXCLUDED.call_done,
            reminder_time = EXCLUDED.reminder_time,
            reminder_type = EXCLUDED.reminder_type,
            last_updated_at = EXCLUDED.last_updated_at;
        """
        execute_batch(cur, query, safe_rows, page_size=200)
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception as e:
        print("save_batch_leads_to_supabase error:", e)
        try: conn.close()
        except: pass
        return False

def save_edit_to_supabase(edit_dict):
    conn = get_supabase_conn()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        query = """
        INSERT INTO main_edits (
            lead_id, lead_name, phone_number, city, previous_stage, new_stage,
            scheduled_time, amount_paid, notes, edited_by, edited_at, sales_person, package
        ) VALUES (
            %(lead_id)s, %(lead_name)s, %(phone_number)s, %(city)s, %(previous_stage)s, %(new_stage)s,
            %(scheduled_time)s, %(amount_paid)s, %(notes)s, %(edited_by)s, %(edited_at)s, %(sales_person)s, %(package)s
        );
        """
        d = {
            'lead_id': edit_dict.get('lead_id', ''),
            'lead_name': edit_dict.get('lead_name', ''),
            'phone_number': edit_dict.get('phone_number', ''),
            'city': edit_dict.get('city', ''),
            'previous_stage': edit_dict.get('previous_stage', ''),
            'new_stage': edit_dict.get('new_stage', ''),
            'scheduled_time': edit_dict.get('scheduled_time', ''),
            'amount_paid': float(edit_dict.get('amount_paid', 0) or 0),
            'notes': edit_dict.get('notes', ''),
            'edited_by': edit_dict.get('edited_by', 'Sales Agent'),
            'edited_at': edit_dict.get('edited_at', datetime.now().isoformat()),
            'sales_person': edit_dict.get('sales_person', 'Unassigned'),
            'package': edit_dict.get('package', '')
        }
        cur.execute(query, d)
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception as e:
        print("save_edit_to_supabase error:", e)
        try: conn.close()
        except: pass
        return False

def save_batch_edits_to_supabase(edits_list):
    if not edits_list:
        return True
    conn = get_supabase_conn()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        query = """
        INSERT INTO main_edits (
            lead_id, lead_name, phone_number, city, previous_stage, new_stage,
            scheduled_time, amount_paid, notes, edited_by, edited_at, sales_person, package
        ) VALUES (
            %(lead_id)s, %(lead_name)s, %(phone_number)s, %(city)s, %(previous_stage)s, %(new_stage)s,
            %(scheduled_time)s, %(amount_paid)s, %(notes)s, %(edited_by)s, %(edited_at)s, %(sales_person)s, %(package)s
        );
        """
        safe_rows = []
        for e in edits_list:
            safe_rows.append({
                'lead_id': e.get('lead_id', ''),
                'lead_name': e.get('lead_name', ''),
                'phone_number': e.get('phone_number', ''),
                'city': e.get('city', ''),
                'previous_stage': e.get('previous_stage', ''),
                'new_stage': e.get('new_stage', ''),
                'scheduled_time': e.get('scheduled_time', ''),
                'amount_paid': float(e.get('amount_paid', 0) or 0),
                'notes': e.get('notes', ''),
                'edited_by': e.get('edited_by', 'Sales Agent'),
                'edited_at': e.get('edited_at', datetime.now().isoformat()),
                'sales_person': e.get('sales_person', 'Unassigned'),
                'package': e.get('package', '')
            })
        execute_batch(cur, query, safe_rows, page_size=200)
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception as e:
        print("save_batch_edits_to_supabase error:", e)
        try: conn.close()
        except: pass
        return False

def save_notification_to_supabase(notif_dict):
    conn = get_supabase_conn()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        query = """
        INSERT INTO notifications (
            lead_id, lead_name, phone_number, reminder_type, scheduled_time,
            message, is_completed, is_dismissed, created_at
        ) VALUES (
            %(lead_id)s, %(lead_name)s, %(phone_number)s, %(reminder_type)s, %(scheduled_time)s,
            %(message)s, %(is_completed)s, %(is_dismissed)s, %(created_at)s
        );
        """
        d = {
            'lead_id': notif_dict.get('lead_id', ''),
            'lead_name': notif_dict.get('lead_name', ''),
            'phone_number': notif_dict.get('phone_number', ''),
            'reminder_type': notif_dict.get('reminder_type', ''),
            'scheduled_time': notif_dict.get('scheduled_time', ''),
            'message': notif_dict.get('message', ''),
            'is_completed': int(notif_dict.get('is_completed', 0) or 0),
            'is_dismissed': int(notif_dict.get('is_dismissed', 0) or 0),
            'created_at': notif_dict.get('created_at', datetime.now().isoformat())
        }
        cur.execute(query, d)
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception as e:
        print("save_notification_to_supabase error:", e)
        try: conn.close()
        except: pass
        return False

def is_valid_sales_person_name(name: str) -> bool:
    if not name:
        return False
    s = str(name).strip()
    if not s or s.lower() in ('unassigned', 'all', 'none', '-', 'null'):
        return False
    if len(s) < 2 or len(s) > 35:
        return False
    lower_s = s.lower()
    garbage_keywords = (
        'school', 'class', 'age', 'year', 'height', 'male', 'female',
        'student', 'grade', 'nagar', 'ngr', 'ludhiana', 'child', 'dugri',
        'public', 'admission', 'interested', 'batch', 'session', 'sec-'
    )
    if any(k in lower_s for k in garbage_keywords):
        return False
    if re.search(r'\d', s):
        return False
    return True

def save_sales_person_to_supabase(name):
    if not is_valid_sales_person_name(name):
        return False
    conn = get_supabase_conn()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        cur.execute("INSERT INTO sales_persons (name, added_at) VALUES (%s, %s) ON CONFLICT (name) DO NOTHING",
                    (name.strip(), datetime.now().isoformat()))
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception as e:
        print("save_sales_person_to_supabase error:", e)
        try: conn.close()
        except: pass
        return False

def save_import_history_to_supabase(job_dict):
    conn = get_supabase_conn()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        query = """
        INSERT INTO import_history (
            filename, category, total_rows, imported_rows, skipped_rows, status, progress_percent, error_message, created_at, completed_at, lead_ids, batch_prefix
        ) VALUES (
            %(filename)s, %(category)s, %(total_rows)s, %(imported_rows)s, %(skipped_rows)s, %(status)s, %(progress_percent)s, %(error_message)s, %(created_at)s, %(completed_at)s, %(lead_ids)s, %(batch_prefix)s
        );
        """
        d = {
            'filename': job_dict.get('filename', ''),
            'category': job_dict.get('category', ''),
            'total_rows': int(job_dict.get('total_rows', 0) or 0),
            'imported_rows': int(job_dict.get('imported_rows', 0) or 0),
            'skipped_rows': int(job_dict.get('skipped_rows', 0) or 0),
            'status': job_dict.get('status', 'Completed'),
            'progress_percent': int(job_dict.get('progress_percent', 100) or 100),
            'error_message': job_dict.get('error_message', ''),
            'created_at': job_dict.get('created_at', datetime.now().isoformat()),
            'completed_at': job_dict.get('completed_at', datetime.now().isoformat()),
            'lead_ids': job_dict.get('lead_ids', None),
            'batch_prefix': job_dict.get('batch_prefix', None)
        }
        cur.execute(query, d)
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception as e:
        print("save_import_history_to_supabase error:", e)
        try: conn.close()
        except: pass
        return False

def undo_import(job_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM import_history WHERE id = ?', (job_id,))
    job = cursor.fetchone()

    # If job in SQLite is missing or missing lead_ids/batch_prefix, lookup in Supabase
    pg_conn = get_supabase_conn()
    pg_job = None
    if pg_conn:
        try:
            pg_cur = pg_conn.cursor(cursor_factory=RealDictCursor) if PSYCOPG2_AVAILABLE else pg_conn.cursor()
            pg_cur.execute('SELECT * FROM import_history WHERE id = %s', (job_id,))
            pg_job = pg_cur.fetchone()
            if not pg_job and job:
                # Try matching by created_at or filename & category
                pg_cur.execute('SELECT * FROM import_history WHERE created_at = %s OR (filename = %s AND category = %s) ORDER BY id DESC LIMIT 1',
                               (job['created_at'], job['filename'], job['category']))
                pg_job = pg_cur.fetchone()
        except Exception as e:
            print("Supabase job lookup warning:", e)

    if not job and not pg_job:
        conn.close()
        if pg_conn:
            try: pg_conn.close()
            except: pass
        return False, 0, f"Import record #{job_id} not found."

    import json
    lead_ids = []
    batch_prefix = None

    if job:
        lead_ids_raw = job['lead_ids'] if 'lead_ids' in job.keys() else None
        batch_prefix = job['batch_prefix'] if 'batch_prefix' in job.keys() else None
        if lead_ids_raw:
            try:
                lead_ids = json.loads(lead_ids_raw)
            except Exception:
                lead_ids = []

    # If empty, extract lead_ids / batch_prefix from pg_job
    if (not lead_ids or not batch_prefix) and pg_job:
        if not batch_prefix:
            batch_prefix = pg_job.get('batch_prefix')
        if not lead_ids and pg_job.get('lead_ids'):
            raw = pg_job.get('lead_ids')
            try:
                lead_ids = json.loads(raw) if isinstance(raw, str) else list(raw)
            except Exception:
                pass

    # If still no lead_ids but batch_prefix is present, fetch matching leads
    if not lead_ids and batch_prefix:
        cursor.execute("SELECT id FROM leads WHERE id LIKE ?", (f"{batch_prefix}%",))
        lead_ids = [r['id'] for r in cursor.fetchall()]
        if not lead_ids and pg_conn:
            try:
                pg_cur = pg_conn.cursor()
                pg_cur.execute("SELECT id FROM leads WHERE id LIKE %s", (f"{batch_prefix}%",))
                lead_ids = [r[0] for r in pg_cur.fetchall()]
            except Exception:
                pass

    # Fallback: if batch_prefix is missing, infer from created_at
    if not lead_ids:
        created_at_val = (job['created_at'] if job else None) or (pg_job.get('created_at') if pg_job else None)
        if created_at_val:
            try:
                dt = datetime.fromisoformat(created_at_val.replace('Z', '+00:00'))
                ts = int(dt.timestamp())
                cursor.execute("SELECT id FROM leads WHERE id LIKE ?", (f"import_{ts}%",))
                inferred = [r['id'] for r in cursor.fetchall()]
                if inferred:
                    lead_ids = inferred
                    batch_prefix = f"import_{ts}_"
            except Exception:
                pass

    if not lead_ids:
        conn.close()
        if pg_conn:
            try: pg_conn.close()
            except: pass
        return False, 0, "No imported leads found in this batch to remove."

    placeholders = ", ".join(["?" for _ in lead_ids])
    cursor.execute(f"DELETE FROM leads WHERE id IN ({placeholders})", lead_ids)
    deleted_count = cursor.rowcount
    cursor.execute(f"DELETE FROM notifications WHERE lead_id IN ({placeholders})", lead_ids)
    cursor.execute(f"DELETE FROM main_edits WHERE lead_id IN ({placeholders})", lead_ids)
    
    # Update local SQLite import_history
    cursor.execute("UPDATE import_history SET status = 'Undone', error_message = 'Rolled back by user' WHERE id = ? OR batch_prefix = ? OR created_at = ?",
                   (job_id, batch_prefix, job['created_at'] if job else ''))
    conn.commit()
    conn.close()

    # Also remove from Supabase Cloud Database
    if pg_conn:
        try:
            pg_cur = pg_conn.cursor()
            pg_cur.execute("DELETE FROM leads WHERE id = ANY(%s)", (lead_ids,))
            pg_deleted = pg_cur.rowcount
            if pg_deleted > deleted_count:
                deleted_count = pg_deleted
            pg_cur.execute("DELETE FROM notifications WHERE lead_id = ANY(%s)", (lead_ids,))
            pg_cur.execute("DELETE FROM main_edits WHERE lead_id = ANY(%s)", (lead_ids,))
            
            pg_id = pg_job['id'] if pg_job else job_id
            pg_cur.execute("UPDATE import_history SET status = 'Undone', error_message = 'Rolled back by user' WHERE id = %s OR batch_prefix = %s OR created_at = %s",
                           (pg_id, batch_prefix, str(job['created_at'] if job else '')))
            pg_conn.commit()
            pg_cur.close()
            pg_conn.close()
        except Exception as e:
            print("Supabase undo rollback warning:", e)
            try: pg_conn.close()
            except: pass

    return True, deleted_count, f"Import successfully rolled back. {deleted_count} leads safely removed."

_sync_lock = threading.Lock()

def sync_from_supabase():
    return {"success": True, "count": 0, "message": "Standalone mode - External database connection disabled."}

def sync_from_google_sheet(sheet_url=None, full_replace=False):
    return {"success": True, "message": "Standalone mode - External sync disabled."}

def init_db():
    conn = get_db()
    cursor = conn.cursor()

    # Leads table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS leads (
        id TEXT PRIMARY KEY,
        row_index INTEGER,
        created_time TEXT,
        ad_id TEXT,
        ad_name TEXT,
        adset_id TEXT,
        adset_name TEXT,
        campaign_id TEXT,
        campaign_name TEXT,
        form_id TEXT,
        form_name TEXT,
        is_organic TEXT,
        platform TEXT,
        training_program TEXT,
        time_slot TEXT,
        full_name TEXT,
        phone_number TEXT,
        city TEXT,
        email TEXT,
        lead_stage TEXT,
        detailed_remarks TEXT,
        extra_remarks TEXT,
        updated_status TEXT,
        amount_paid REAL DEFAULT 0,
        reminder_time TEXT,
        reminder_type TEXT,
        call_done INTEGER DEFAULT 0,
        last_updated_at TEXT
    )
    ''')

    # Main edits table (as requested: separate sheet / table tracking all edits)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS main_edits (
        edit_id INTEGER PRIMARY KEY AUTOINCREMENT,
        lead_id TEXT,
        lead_name TEXT,
        phone_number TEXT,
        city TEXT,
        previous_stage TEXT,
        new_stage TEXT,
        scheduled_time TEXT,
        amount_paid REAL DEFAULT 0,
        notes TEXT,
        edited_by TEXT DEFAULT 'Sales Agent',
        edited_at TEXT,
        synced_to_gsheet INTEGER DEFAULT 0
    )
    ''')

    # Notifications table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lead_id TEXT,
        lead_name TEXT,
        phone_number TEXT,
        reminder_type TEXT,
        scheduled_time TEXT,
        message TEXT,
        is_completed INTEGER DEFAULT 0,
        is_dismissed INTEGER DEFAULT 0,
        created_at TEXT
    )
    ''')

    # Sales Persons table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS sales_persons (
        name TEXT PRIMARY KEY,
        added_at TEXT
    )
    ''')

    for sp in DEFAULT_SALES_PERSONS:
        cursor.execute('INSERT OR IGNORE INTO sales_persons (name, added_at) VALUES (?, ?)', (sp, datetime.now().isoformat()))

    # Ensure sales_person column exists on leads table
    try:
        cursor.execute("ALTER TABLE leads ADD COLUMN sales_person TEXT DEFAULT 'Unassigned'")
    except sqlite3.OperationalError:
        pass

    # Ensure generalized lead columns exist (Center, Sport, Package, Lead Source, Pending Amount, Payment Date, Status Date)
    for col_def in [
        ("center", "TEXT"),
        ("sport", "TEXT"),
        ("package", "TEXT"),
        ("lead_source", "TEXT DEFAULT 'Home Training'"),
        ("pending_amount", "REAL DEFAULT 0"),
        ("payment_date", "TEXT"),
        ("status_date", "TEXT"),
        ("school_name", "TEXT"),
        ("dob", "TEXT"),
        ("gender", "TEXT"),
        ("student_class", "TEXT"),
        ("organisation", "TEXT DEFAULT 'Lead Care'")
    ]:
        try:
            cursor.execute(f"ALTER TABLE leads ADD COLUMN {col_def[0]} {col_def[1]}")
        except sqlite3.OperationalError:
            pass

    try:
        cursor.execute("UPDATE leads SET organisation = 'Lead Care' WHERE organisation IS NULL OR TRIM(organisation) = ''")
    except Exception:
        pass

    # Ensure status_date is backfilled for existing leads
    try:
        cursor.execute('''
            UPDATE leads
            SET status_date = COALESCE(payment_date, SUBSTR(last_updated_at, 1, 10), norm_date(created_time))
            WHERE status_date IS NULL OR status_date = ''
        ''')
        conn.commit()
    except Exception:
        pass

    # Ensure payment_date is backfilled for existing paid leads
    try:
        cursor.execute('''
            UPDATE leads 
            SET payment_date = (
                SELECT SUBSTR(MIN(edited_at), 1, 10)
                FROM main_edits 
                WHERE main_edits.lead_id = leads.id AND (main_edits.amount_paid > 0 OR main_edits.new_stage = 'Enrolled')
            )
            WHERE (payment_date IS NULL OR payment_date = '') 
              AND (amount_paid > 0 OR lead_stage = 'Enrolled')
              AND EXISTS (
                SELECT 1 FROM main_edits 
                WHERE main_edits.lead_id = leads.id AND (main_edits.amount_paid > 0 OR main_edits.new_stage = 'Enrolled')
              )
        ''')
        cursor.execute('''
            UPDATE leads
            SET payment_date = norm_date(created_time)
            WHERE (payment_date IS NULL OR payment_date = '') AND (amount_paid > 0 OR lead_stage = 'Enrolled')
        ''')
        conn.commit()
    except Exception as e:
        pass

    # Ensure manual entry leads default to Academy Leads (Meta Ad)
    try:
        cursor.execute('''
            UPDATE leads
            SET lead_source = 'Academy Leads (Meta Ad)'
            WHERE id LIKE 'manual_%' AND (lead_source = 'Manual Entry' OR lead_source = 'Home Training' OR lead_source IS NULL)
        ''')
        conn.commit()
    except Exception:
        pass

    # Ensure sales_person and package columns exist on main_edits table
    for col_def in [
        ("sales_person", "TEXT DEFAULT 'Unassigned'"),
        ("package", "TEXT")
    ]:
        try:
            cursor.execute(f"ALTER TABLE main_edits ADD COLUMN {col_def[0]} {col_def[1]}")
        except sqlite3.OperationalError:
            pass

    # Config table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS config (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    ''')

    cursor.execute('INSERT OR IGNORE INTO config (key, value) VALUES (?, ?)', ('gsheet_webhook_url', DEFAULT_WEBHOOK_URL))
    cursor.execute('UPDATE config SET value = ? WHERE key = "gsheet_webhook_url" AND (value IS NULL OR value = "")', (DEFAULT_WEBHOOK_URL,))

    # Users table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT DEFAULT 'Sales Person',
        name TEXT,
        sales_person_name TEXT,
        is_active INTEGER DEFAULT 1,
        created_at TEXT
    )
    ''')

    for col_def in [("name", "TEXT"), ("sales_person_name", "TEXT"), ("is_active", "INTEGER DEFAULT 1"), ("plain_password", "TEXT"), ("created_by", "TEXT"), ("organisation", "TEXT")]:
        try:
            cursor.execute(f"ALTER TABLE users ADD COLUMN {col_def[0]} {col_def[1]}")
        except sqlite3.OperationalError:
            pass

    # Sessions table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        user_email TEXT NOT NULL,
        created_at TEXT,
        expires_at TEXT
    )
    ''')

    # Data Import History & Status Tracking table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS import_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        filename TEXT,
        category TEXT,
        total_rows INTEGER DEFAULT 0,
        imported_rows INTEGER DEFAULT 0,
        skipped_rows INTEGER DEFAULT 0,
        status TEXT DEFAULT 'In Progress',
        progress_percent INTEGER DEFAULT 0,
        error_message TEXT,
        created_at TEXT,
        completed_at TEXT,
        lead_ids TEXT,
        batch_prefix TEXT
    )
    ''')

    for col_def in [("lead_ids", "TEXT"), ("batch_prefix", "TEXT")]:
        try:
            cursor.execute(f"ALTER TABLE import_history ADD COLUMN {col_def[0]} {col_def[1]}")
        except sqlite3.OperationalError:
            pass

    # Enable WAL mode once at startup for high-concurrency multi-user reads & writes
    try:
        cursor.execute('PRAGMA journal_mode = WAL;')
    except Exception:
        pass

    # High-Performance Indexes for multi-user concurrency and instant queries
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads(phone_number)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_sp ON leads(sales_person)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_stage ON leads(lead_stage)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_call_done ON leads(call_done)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_status_date ON leads(status_date)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_row_idx ON leads(row_index)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_created_time ON leads(created_time)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_school ON leads(school_name)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_source ON leads(lead_source)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_center ON leads(center)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_city ON leads(city)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_sport ON leads(sport)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_last_updated ON leads(last_updated_at)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_sp_call ON leads(sales_person, call_done)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_leads_org ON leads(organisation)')

    cursor.execute('CREATE INDEX IF NOT EXISTS idx_main_edits_lead_id ON main_edits(lead_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_main_edits_sp ON main_edits(sales_person)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_main_edits_edited_at ON main_edits(edited_at)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_main_edits_stage ON main_edits(new_stage)')

    cursor.execute('CREATE INDEX IF NOT EXISTS idx_notifs_lookup ON notifications(is_dismissed, is_completed, scheduled_time)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_notifs_lead ON notifications(lead_id)')

    cursor.execute('CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)')

    # One-time deduplication cleanup for bloated tables
    try:
        cursor.execute('''
            DELETE FROM main_edits
            WHERE edit_id NOT IN (
                SELECT MIN(edit_id)
                FROM main_edits
                GROUP BY lead_id, coalesce(previous_stage,''), coalesce(new_stage,''), coalesce(scheduled_time,''), coalesce(notes,''), coalesce(edited_by,''), coalesce(edited_at,'')
            )
        ''')
        cursor.execute('''
            DELETE FROM notifications
            WHERE id NOT IN (
                SELECT MIN(id)
                FROM notifications
                GROUP BY lead_id, coalesce(reminder_type,''), coalesce(scheduled_time,''), coalesce(message,''), coalesce(created_at,'')
            )
        ''')
    except Exception:
        pass

    # Seed default Admin Credentials (info@gmail.com / Krishan@108)
    default_email = 'info@gmail.com'
    default_pwd_hash = hash_password('Krishan@108')
    cursor.execute('''
        INSERT OR REPLACE INTO users (id, email, password_hash, role, name, sales_person_name, is_active, plain_password, created_by, organisation, created_at)
        VALUES ((SELECT id FROM users WHERE LOWER(email) = ?), ?, ?, 'Admin', 'Administrator', 'All', 1, ?, 'system', 'Lead Care', ?)
    ''', (default_email, default_email, default_pwd_hash, 'Krishan@108', datetime.now().isoformat()))

    # Seed Super Admin Credentials (aryan@gmail.com / 12345)
    sa_email = 'aryan@gmail.com'
    sa_pwd_hash = hash_password('12345')
    cursor.execute('''
        INSERT OR REPLACE INTO users (id, email, password_hash, role, name, sales_person_name, is_active, plain_password, created_by, organisation, created_at)
        VALUES ((SELECT id FROM users WHERE LOWER(email) = ?), ?, ?, 'Super Admin', 'Aryan (Super Admin)', 'All', 1, ?, 'system', 'Lead Care', ?)
    ''', (sa_email, sa_email, sa_pwd_hash, '12345', datetime.now().isoformat()))

    # Seed default Team Credentials (shalu@gmail.com / shalu123)
    team_email = 'shalu@gmail.com'
    team_pwd_hash = hash_password('shalu123')
    cursor.execute('''
        INSERT OR REPLACE INTO users (id, email, password_hash, role, name, sales_person_name, is_active, plain_password, created_by, organisation, created_at)
        VALUES ((SELECT id FROM users WHERE LOWER(email) = ?), ?, ?, 'Sales Person', 'Shalu Thakur', 'Shalu Thakur', 1, ?, 'system', 'Lead Care', ?)
    ''', (team_email, team_email, team_pwd_hash, 'shalu123', datetime.now().isoformat()))

    conn.commit()
    conn.close()

def is_call_done(stage, remarks):
    stage_str = (stage or '').strip().lower()
    # Contacted / Telecalled stages only:
    called_stages = [
        'dnp', 'in follow up', 'follow up', 'demo booked', 'visit schedule', 'visit scheduled', 'callback required', 'enrolled',
        'not intrested', 'not interested', 'callback', 'outstation lead',
        'demo done', 'booked but yet to conduct',
        'area issue', 'interested', 'visit done',
        'already enrolled', 'wrong number', 'out of service', 'switch off'
    ]
    if stage_str in called_stages:
        return 1
    # Check if caller remarks were logged through the CRM modal
    if remarks:
        rem_lower = remarks.lower()
        if any(f"[{st}" in rem_lower or f"- {st}" in rem_lower for st in ['dnp', 'follow up', 'demo booked', 'visit schedule', 'callback required', 'callback', 'enrolled', 'not int', 'area issue', 'interested', 'visit done', 'already enroll', 'wrong num', 'out of service', 'switch off']):
            return 1
    return 0

def normalize_stage(stage):
    s = (stage or '').strip().lower()
    if not s or s in ['new', 'new lead', 'uncalled', 'pending', 'pending payment', 'pending pay', 'pending payments']:
        return 'New Lead'
    if 'already' in s and 'enroll' in s:
        return 'Already Enrolled'
    if 'wrong' in s and 'num' in s:
        return 'Wrong Number'
    if 'out' in s and ('service' in s or 'coverage' in s):
        return 'Out of Service'
    if 'switch' in s or 'switched' in s or s == 'switch off':
        return 'Switch Off'
    if 'dnp' in s:
        return 'DNP'
    if 'callback' in s or 'call back' in s:
        return 'Callback required'
    if 'follow' in s:
        return 'Follow Up'
    if 'demo' in s or 'booked' in s or 'visit schedule' in s:
        return 'Visit Schedule'
    if 'enrolled' in s or 'joined' in s or s == 'paid':
        return 'Enrolled'
    if 'area' in s:
        return 'Area Issue'
    if 'visit' in s:
        return 'Visit Done'
    if 'not' in s and 'int' in s:
        return 'Not Interested'
    if 'outstation' in s:
        return 'Not Interested'
    if 'interested' in s or 'intrested' in s:
        return 'Interested'
    return stage.strip()

def seed_leads_from_csv(conn, csv_file=CSV_PATH):
    if not os.path.exists(csv_file):
        print(f"File {csv_file} not found for seeding.")
        return

    with open(csv_file, mode='r', encoding='utf-8', errors='replace') as f:
        reader = csv.reader(f)
        rows = list(reader)

    if len(rows) <= 1:
        return

    cursor = conn.cursor()
    leads_to_insert = []
    
    for idx, row in enumerate(rows[1:], start=1):
        # Pad row to at least 22 elements
        padded = row + [''] * max(0, 22 - len(row))
        
        raw_id = padded[0].strip()
        lead_id = raw_id if raw_id else f"lead_{idx}"
        
        created_time = padded[1].strip()
        ad_id = padded[2].strip()
        ad_name = padded[3].strip()
        adset_id = padded[4].strip()
        adset_name = padded[5].strip()
        campaign_id = padded[6].strip()
        campaign_name = padded[7].strip()
        form_id = padded[8].strip()
        form_name = padded[9].strip()
        is_organic = padded[10].strip()
        platform = padded[11].strip()
        
        # Cols M to T: Core sales data
        training_prog = padded[12].strip()
        time_slot = padded[13].strip()
        full_name = padded[14].strip()
        phone_number = padded[15].strip()
        city = padded[16].strip()
        email = padded[17].strip()
        lead_stage = padded[18].strip()
        detailed_remarks = padded[19].strip()
        extra_remarks = padded[20].strip()
        updated_status = padded[21].strip()
        
        call_done = is_call_done(lead_stage, detailed_remarks)
        norm_stage = normalize_stage(lead_stage) if lead_stage else 'New Lead'

        # Skip Already Enrolled leads so they are removed/excluded from Lead Manager
        if norm_stage == 'Already Enrolled':
            continue

        leads_to_insert.append((
            lead_id,
            idx,
            created_time,
            ad_id,
            ad_name,
            adset_id,
            adset_name,
            campaign_id,
            campaign_name,
            form_id,
            form_name,
            is_organic,
            platform,
            training_prog,
            time_slot,
            full_name,
            phone_number,
            city,
            email,
            norm_stage,
            detailed_remarks,
            extra_remarks,
            updated_status,
            0.0, # amount_paid
            '',  # reminder_time
            '',  # reminder_type
            call_done,
            datetime.now().isoformat()
        ))

    cursor.executemany('''
    INSERT OR REPLACE INTO leads (
        id, row_index, created_time, ad_id, ad_name, adset_id, adset_name,
        campaign_id, campaign_name, form_id, form_name, is_organic, platform,
        training_program, time_slot, full_name, phone_number, city, email,
        lead_stage, detailed_remarks, extra_remarks, updated_status,
        amount_paid, reminder_time, reminder_type, call_done, last_updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', leads_to_insert)

    conn.commit()
    print(f"Successfully seeded {len(leads_to_insert)} leads into database.")

def clear_all_leads_data():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM leads')
    cursor.execute('DELETE FROM main_edits')
    cursor.execute('DELETE FROM notifications')
    cursor.execute('INSERT OR REPLACE INTO config (key, value) VALUES ("auto_sync_paused", "1")')
    cursor.execute('INSERT OR REPLACE INTO config (key, value) VALUES ("last_sync_time", "")')
    conn.commit()
    conn.close()

    # Also clear from Cloud Database (Supabase)
    try:
        pg_conn = get_supabase_conn()
        if pg_conn:
            pg_cur = pg_conn.cursor()
            pg_cur.execute('DELETE FROM leads')
            pg_cur.execute('DELETE FROM main_edits')
            pg_cur.execute('DELETE FROM notifications')
            pg_conn.commit()
            pg_cur.close()
            pg_conn.close()
    except Exception as e:
        print("Supabase clear warning:", e)

    return {"success": True, "message": "All leads, edit history, and notifications have been cleared from Cloud Database and local cache."}

if __name__ == '__main__':
    init_db()
