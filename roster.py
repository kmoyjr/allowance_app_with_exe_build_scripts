# roster.py
from __future__ import annotations
import os, csv, io, json, re
from datetime import datetime, date
from zoneinfo import ZoneInfo
from typing import Dict, Any, List, Tuple, Optional, Set

from flask import (
    Blueprint, current_app, render_template, request, jsonify,
    send_from_directory, make_response
)
from flask_login import login_required, current_user

# -------- Integration hooks (use main app helpers if available) --------
HAVE_MAIN = False
try:
    # Your main app provides these helpers & file constants.
    from app import (
        load_csv as main_load_csv,
        save_csv as main_save_csv,
        store_read_text as main_store_read_text,
        store_write_bytes as main_store_write_bytes,
        append_audit as main_append_audit,
        EMP_FILE as MAIN_EMP_FILE,
    )
    HAVE_MAIN = True
except Exception:
    MAIN_EMP_FILE = 'employees.csv'
    pass

def _load_csv_local(path: str) -> Tuple[List[str], List[Dict[str, str]]]:
    if not os.path.exists(path): return ([], [])
    with open(path, 'r', encoding='utf-8-sig', newline='') as f:
        r = csv.DictReader(f)
        return (r.fieldnames or [], list(r))

def load_csv(path: str):
    if HAVE_MAIN:
        return main_load_csv(path)
    return _load_csv_local(path)

def store_write_bytes(name: str, data: bytes, content_type='text/csv'):
    if HAVE_MAIN:
        return main_store_write_bytes(name, data, content_type=content_type)
    # local fallback
    with open(os.path.join(os.getcwd(), name), 'wb') as f:
        f.write(data)

def store_read_text(name: str) -> str:
    if HAVE_MAIN:
        return main_store_read_text(name)
    try:
        with open(os.path.join(os.getcwd(), name), 'r', encoding='utf-8-sig') as f:
            return f.read()
    except Exception:
        return ''

def append_audit(section, action, key, field, old, new):
    if HAVE_MAIN:
        return main_append_audit(section, action, key, field, old, new)
    # minimal local fallback to audit_log.csv in CWD
    ts = datetime.now(ZoneInfo('America/Jamaica')).isoformat(timespec='seconds')
    path = 'audit_log.csv'
    headers, rows = _load_csv_local(path)
    if not headers:
        headers = ['timestamp','user','ip','section','action','key','field','old','new']
    rows.append({
        'timestamp': ts,
        'user': getattr(current_user, 'email', '') if current_user else '',
        'ip': request.remote_addr or '',
        'section': section, 'action': action, 'key': key, 'field': field,
        'old': old or '', 'new': new or ''
    })
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=headers); w.writeheader()
    for r in rows: w.writerow(r)
    with open(path, 'w', encoding='utf-8') as f: f.write(out.getvalue())

# -------- Files / constants --------
ROSTER_RATES_FILE = os.getenv('ROSTER_RATES_FILE', 'roster_rates.csv')
EMP_FILE          = MAIN_EMP_FILE
HOLIDAYS_FILE     = os.getenv('HOLIDAYS_FILE', 'holidays.csv')

# Optional GCS for drafts
DRAFT_BUCKET = os.getenv('DRAFT_BUCKET', '')  # if set, use GCS

# -------- Caches --------
_EMP_CACHE: Dict[str, Dict[str, str]] = {}
_RATES_CACHE: Dict[str, float] = {}
_HOLIDAY_SET: Set[str] = set()

# -------- Blueprint --------
roster_bp = Blueprint(
    'roster', __name__,
    url_prefix='/roster',
    template_folder='templates',   # expects templates/roster/index.html
    static_folder=None,
)

# -------- Helpers --------
def _employee_grade_from(job_post_no: str, job_title: str) -> str:
    """
    Decide grade for roster rates:
     - From Job Title: 'Senior House Officer', 'Medical Intern'
     - From Job Post No: 'HPC/MO 1', 'HPC/MO 2', 'HPC/MO 3', 'Locum Intern'
    """
    jp = (job_post_no or '').strip().upper()
    jt = (job_title   or '').strip().upper()

    # Titles first
    if 'SENIOR HOUSE OFFICER' in jt:
        return 'Senior House Officer'
    if 'MEDICAL INTERN' in jt:
        return 'Medical Intern'

    # MO 1–3 via job post
    if jp.startswith('HPC/MO 1') or re.search(r'\bMO\s*1\b', jp):
        return 'HPC/MO 1'
    if jp.startswith('HPC/MO 2') or re.search(r'\bMO\s*2\b', jp):
        return 'HPC/MO 2'
    if jp.startswith('HPC/MO 3') or re.search(r'\bMO\s*3\b', jp):
        return 'HPC/MO 3'

    # Locum Intern via job post
    if 'LOCUM' in jp and 'INTERN' in jp:
        return 'Locum Intern'

    return 'UNKNOWN'

def _load_employees_by_trn() -> Dict[str, Dict[str, str]]:
    global _EMP_CACHE
    if _EMP_CACHE:
        return _EMP_CACHE
    _, rows = load_csv(EMP_FILE)
    out = {}
    for e in rows:
        trn = (e.get('TRN') or '').strip()
        if not trn:
            continue
        job_post  = (e.get('Job Post No') or '').strip()
        job_title = (e.get('Job Title')   or '').strip()
        unit      = (e.get('Unit')        or '').strip()
        grade     = _employee_grade_from(job_post, job_title)
        out[trn] = {
            'TRN': trn,
            'id': e.get('Employee ID',''),
            'name': e.get('Name',''),
            'job_post': job_post,
            'job_title': job_title,
            'unit': unit,
            'grade': grade,
        }
    _EMP_CACHE = out
    return out

def _roster_load_rates() -> Dict[str, float]:
    global _RATES_CACHE
    if _RATES_CACHE:
        return _RATES_CACHE
    _, rows = load_csv(ROSTER_RATES_FILE)
    out: Dict[str, float] = {}
    for r in rows:
        key = (r.get('Key') or r.get('Grade - DayType') or '').strip()
        val = (r.get('Rate') or '').replace(',', '').strip()
        if not key:
            continue
        try:
            out[key] = float(val)
        except Exception:
            continue
    _RATES_CACHE = out
    return out

def _load_holidays() -> Set[str]:
    global _HOLIDAY_SET
    if _HOLIDAY_SET:
        return _HOLIDAY_SET
    _, rows = load_csv(HOLIDAYS_FILE)
    if rows:
        _HOLIDAY_SET = { (r.get('Date') or '').strip() for r in rows if (r.get('Date') or '').strip() }
    else:
        # fallback sample (adjust as needed)
        _HOLIDAY_SET = {
            "2025-01-01","2025-03-05","2025-04-18","2025-04-21",
            "2025-05-23","2025-08-01","2025-08-06","2025-10-20",
            "2025-12-25","2025-12-26"
        }
    return _HOLIDAY_SET

def _day_type(iso_date: str) -> str:
    """
    Map ISO date to 'Weekday', 'Saturday', 'Sunday & PH'
    """
    ds = (iso_date or '').strip()
    if not ds:
        return 'Weekday'
    if ds in _load_holidays():
        return 'Sunday & PH'
    try:
        y, m, d = map(int, ds.split('-'))
        wd = date(y, m, d).weekday()  # 0=Mon .. 6=Sun
        if wd == 5: return 'Saturday'
        if wd == 6: return 'Sunday & PH'
        return 'Weekday'
    except Exception:
        return 'Weekday'

def _rate_for(emp_grade: str, day_type: str) -> Optional[float]:
    key = f"{emp_grade} - {day_type}"
    return _roster_load_rates().get(key)

def _user_email() -> str:
    try:
        return getattr(current_user, 'email', '') or ''
    except Exception:
        return ''

# -------- UI routes --------
@roster_bp.route('/', methods=['GET'])
@login_required
def roster_home():
    # expects templates/roster/index.html
    return render_template('roster/index.html', user=current_user)

# Serve any extra static under templates/roster/ (optional)
@roster_bp.route('/assets/<path:path>')
@login_required
def roster_assets(path):
    root = os.path.join(current_app.root_path, 'templates', 'roster')
    return send_from_directory(root, path)

# -------- API --------
@roster_bp.route('/api/suggestions', methods=['GET'])
@login_required
def api_suggestions():
    emps = _load_employees_by_trn()
    # shape like your previous SPA wanted
    out = []
    for trn, e in emps.items():
        out.append({
            'trn': trn,
            'name': e['name'],
            'id': e['id'],
            'unit': e['unit'],
            'grade': e['grade'],
            'job_post': e['job_post'],
            'job_title': e['job_title'],
        })
    return jsonify(out)

@roster_bp.route('/api/fetch_info', methods=['POST'])
@login_required
def api_fetch_info():
    """
    Request JSON: { trn, date, hours, unit }
    Returns: { rate, pay, day, grade, name, id, unit }
    """
    data = request.get_json(silent=True) or {}
    trn   = (data.get('trn')   or '').strip()
    dstr  = (data.get('date')  or '').strip()
    hours = float(data.get('hours') or 0)
    unit  = (data.get('unit')  or '').strip()

    emps = _load_employees_by_trn()
    e = emps.get(trn)
    if not e:
        return jsonify(error=f'Employee with TRN {trn} not found'), 404

    dayt = _day_type(dstr)
    rate = _rate_for(e['grade'], dayt)
    if rate is None:
        return jsonify(error=f'Rate not found for {e["grade"]} - {dayt}'), 404

    try:
        pay = rate * hours
    except Exception:
        return jsonify(error='Invalid hours'), 400

    # audit
    append_audit('roster', 'compute', trn, 'fetch_info', '', json.dumps({
        'date': dstr, 'hours': hours, 'grade': e['grade'], 'rate': rate, 'pay': pay, 'unit': unit
    }, ensure_ascii=False))

    return jsonify(
        rate=round(rate, 2),
        pay=round(pay, 2),
        day=dayt,
        grade=e['grade'],
        name=e['name'],
        id=e['id'],
        unit=e['unit'] or unit
    )

@roster_bp.route('/api/export', methods=['POST'])
@login_required
def api_export_csv():
    """
    Request JSON: { entries: [ { trn, start, end, notes, name, id, hours, rate, pay, unit } ] }
    Responds with CSV download matching your column order.
    """
    data = request.get_json(silent=True) or {}
    entries: List[Dict[str, Any]] = data.get('entries', [])

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([
        'TRN','Emolument Code','Allowance/Deduction','Start Date','End Date',
        'Paycycle type','Amount','Percentage','Notes','GL Code','Paycycle','MDA',
        'Name','ID','Type','unit','Hours','Rate'
    ])
    for e in entries:
        w.writerow([
            e.get('trn',''),
            '1155',
            '+',
            e.get('start',''),
            e.get('end',''),
            'M',  # monthly
            e.get('pay',''),
            '',
            e.get('notes',''),
            '',
            '',
            'University Hospital of the West Indies',
            e.get('name',''),
            e.get('id',''),
            'Rostered Duty',
            e.get('unit',''),
            e.get('hours',''),
            e.get('rate',''),
        ])

    csv_bytes = out.getvalue().encode('utf-8')
    append_audit('roster', 'export', _user_email(), 'rows', '', str(len(entries)))
    resp = make_response(csv_bytes)
    resp.headers['Content-Disposition'] = 'attachment; filename=roster.csv'
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    return resp

# ---- Draft save/load (GCS if DRAFT_BUCKET set, else local instance) ----
def _instance_dir(sub: str) -> str:
    p = os.path.join(current_app.instance_path, sub)
    os.makedirs(p, exist_ok=True)
    return p

def _gcs_client():
    try:
        from google.cloud import storage
        return storage.Client()
    except Exception:
        return None

@roster_bp.route('/api/saveDraft', methods=['POST'])
@login_required
def api_save_draft():
    data = request.get_json(silent=True) or {}
    user_id = (data.get('emp_ID') or _user_email() or 'anon').replace('/', '_')
    draft   = data.get('draft')
    if draft is None:
        return jsonify(error='Missing draft'), 400

    if DRAFT_BUCKET and _gcs_client():
        try:
            client = _gcs_client()
            bucket = client.bucket(DRAFT_BUCKET)
            blob = bucket.blob(f'drafts/{user_id}.json')
            blob.upload_from_string(json.dumps(draft), content_type='application/json')
            append_audit('roster', 'save_draft', user_id, 'gcs', '', 'ok')
            return jsonify(success=True)
        except Exception as e:
            append_audit('roster', 'save_draft', user_id, 'gcs', '', f'err:{e}')

    # local fallback in instance/
    path = os.path.join(_instance_dir('roster_drafts'), f'{user_id}.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)
    append_audit('roster', 'save_draft', user_id, 'local', '', 'ok')
    return jsonify(success=True)

@roster_bp.route('/api/getDraft', methods=['GET'])
@login_required
def api_get_draft():
    user_id = (request.args.get('emp_ID') or _user_email() or 'anon').replace('/', '_')

    if DRAFT_BUCKET and _gcs_client():
        try:
            client = _gcs_client()
            bucket = client.bucket(DRAFT_BUCKET)
            blob = bucket.blob(f'drafts/{user_id}.json')
            if not blob.exists():
                return jsonify({}), 204
            data = blob.download_as_text()
            return jsonify(json.loads(data)), 200
        except Exception as e:
            append_audit('roster', 'get_draft', user_id, 'gcs', '', f'err:{e}')

    # local fallback
    path = os.path.join(_instance_dir('roster_drafts'), f'{user_id}.json')
    if not os.path.exists(path):
        return jsonify({}), 204
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    return jsonify(data), 200

# ---- Admin: upload rates & reload caches ----
@roster_bp.route('/upload/roster_rates', methods=['POST'])
@login_required
def upload_roster_rates():
    f = request.files.get('file')
    if not f:
        return jsonify({'ok': False, 'error': 'No file'}), 400
    store_write_bytes(ROSTER_RATES_FILE, f.read(), content_type='text/csv')
    # reset cache
    _RATES_CACHE.clear()
    append_audit('roster', 'upload', 'roster_rates.csv', '', '', 'uploaded')
    return jsonify({'ok': True})

@roster_bp.route('/api/reload', methods=['POST'])
@login_required
def api_reload():
    _EMP_CACHE.clear()
    _RATES_CACHE.clear()
    _HOLIDAY_SET.clear()
    # warm again
    _ = _load_employees_by_trn()
    _ = _roster_load_rates()
    _ = _load_holidays()
    append_audit('roster', 'reload', _user_email(), '', '', 'ok')
    return jsonify({'ok': True})

# ---- Optional: simple health/info ----
@roster_bp.route('/api/info', methods=['GET'])
@login_required
def api_info():
    return jsonify({
        'employees': len(_load_employees_by_trn()),
        'rates': len(_roster_load_rates()),
        'holidays': len(_load_holidays()),
        'using_main_helpers': HAVE_MAIN,
        'draft_bucket': bool(DRAFT_BUCKET),
    })
@roster_bp.route('/roster/api/fetch_info', methods=['POST'])
@login_required
def fetch_info():
    data = request.get_json(force=True)
    trn = data.get('trn', '').strip()
    date_str = data.get('date')
    unit = data.get('unit', '').strip()
    hours = float(data.get('hours', 0.0) or 0.0)

    if not trn or not date_str:
        return jsonify({'error': 'Missing TRN or date'}), 400

    try:
        dt = datetime.strptime(date_str, '%Y-%m-%d').date()
    except Exception:
        return jsonify({'error': 'Invalid date format'}), 400

    # Determine day type
    weekday = dt.weekday()
    day_type = 'Weekend' if weekday >= 5 else 'Weekday'

    # Load holidays
    try:
        holidays_csv = store_read_text(HOLIDAYS_FILE)
        holidays = set(x.strip() for x in holidays_csv.splitlines() if x.strip())
        if date_str in holidays:
            day_type = 'Holiday'
    except Exception:
        holidays = set()

    # Load employees
    _, employees = load_csv(EMP_FILE)
    employee = next((e for e in employees if e.get('TRN') == trn), None)

    if not employee:
        return jsonify({'error': 'Employee not found'}), 404

    grade = employee.get('Job Title', '').strip()
    if not grade:
        return jsonify({'error': 'Grade not found'}), 404

    # Load rate table
    _, rate_rows = load_csv(ROSTER_RATES_FILE)
    rate_key = f"{grade} - {day_type}"
    rate_entry = next((r for r in rate_rows if r.get('Grade - DayType') == rate_key), None)
    rate = float(rate_entry.get('Rate', 0.0)) if rate_entry else 0.0
    pay = round(rate * hours, 2)

    return jsonify({
        "day": day_type,
        "rate": round(rate, 2),
        "pay": pay,
        "grade": grade,
        "unit": unit
    })



