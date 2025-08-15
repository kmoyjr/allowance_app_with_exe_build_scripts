# app.py
import os, csv, re, json, io, hashlib
from flask import Flask, render_template, request, jsonify, redirect, url_for, Response, send_file, session
from io import StringIO, BytesIO
from zoneinfo import ZoneInfo
from flask_login import LoginManager, login_user, logout_user, login_required, current_user, UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from werkzeug.middleware.proxy_fix import ProxyFix  # NEW
from datetime import datetime, date, timedelta       # NEW

try:
    from openpyxl import load_workbook
except Exception:
    load_workbook = None

# ---------- Secret Manager ----------
try:
    from google.cloud import secretmanager
except Exception:
    secretmanager = None

_SM_CACHE = {}
def _sm_project_id():
    return (os.getenv("GOOGLE_CLOUD_PROJECT")
            or os.getenv("GCP_PROJECT")
            or os.getenv("PROJECT_ID"))

def _sm_get(secret_id: str, version: str = "latest") -> str | None:
    if secret_id in _SM_CACHE:
        return _SM_CACHE[secret_id]
    pid = _sm_project_id()
    if not (secretmanager and pid):
        return None
    try:
        client = secretmanager.SecretManagerServiceClient()
        name = f"projects/{pid}/secrets/{secret_id}/versions/{version}"
        resp = client.access_secret_version(name=name)
        val = resp.payload.data.decode("utf-8")
        _SM_CACHE[secret_id] = val
        return val
    except Exception:
        return None

def load_app_secrets() -> dict:
    cfg = {}
    blob = _sm_get("APP_CONFIG")
    if blob:
        try:
            cfg = json.loads(blob)
        except Exception:
            cfg = {}
    def val(key, default=""):
        return (cfg.get(key) or _sm_get(key) or os.getenv(key, default))
    return {
        "SECRET_KEY": val("SECRET_KEY", "dev-secret-key-change-me"),
        "SMTP_HOST":  val("SMTP_HOST",  ""),
        "SMTP_PORT":  val("SMTP_PORT",  "587"),
        "SMTP_USER":  val("SMTP_USER",  ""),
        "SMTP_PASS":  val("SMTP_PASS",  ""),
        "FROM_EMAIL": val("FROM_EMAIL", "noreply@yourdomain.com"),
        "GCS_BUCKET": val("GCS_BUCKET", ""),
    }

app = Flask(__name__, instance_relative_config=True)
os.makedirs(app.instance_path, exist_ok=True)

# NEW: trust GAE/Cloud Run proxy so Flask sees correct scheme/IP
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

from roster import roster_bp
app.register_blueprint(roster_bp)

# secrets
_secrets = load_app_secrets()
app.secret_key = _secrets["SECRET_KEY"]
os.environ.setdefault("GCS_BUCKET", _secrets["GCS_BUCKET"] or "")
os.environ.setdefault("SMTP_HOST",  _secrets["SMTP_HOST"])
os.environ.setdefault("SMTP_PORT",  _secrets["SMTP_PORT"])
os.environ.setdefault("SMTP_USER",  _secrets["SMTP_USER"])
os.environ.setdefault("SMTP_PASS",  _secrets["SMTP_PASS"])
os.environ.setdefault("FROM_EMAIL", _secrets["FROM_EMAIL"])

# OPTIONAL: default the roster draft bucket to your existing bucket (can override via app.yaml)
os.environ.setdefault("DRAFT_BUCKET", "pensionvotes")  # NEW

# NEW: session/cookie stability across instances
app.config.update(
    SECRET_KEY=_secrets["SECRET_KEY"],          # single stable key for all instances
    SESSION_COOKIE_NAME='payroll_session',      # stable cookie name
    SESSION_COOKIE_SECURE=True,                 # HTTPS only
    SESSION_COOKIE_SAMESITE='Lax',              # safe default
    SESSION_COOKIE_PATH='/',                    # whole site
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    REMEMBER_COOKIE_DURATION=timedelta(days=7),
    PREFERRED_URL_SCHEME='https',
)
cookie_domain = os.getenv('SESSION_COOKIE_DOMAIN', '').strip()
if cookie_domain:
    app.config['SESSION_COOKIE_DOMAIN'] = cookie_domain

# Keep sessions alive during long edits
@app.before_request
def _make_session_permanent():
    session.permanent = True

# ---------- Optional GCS storage ----------
GCS_BUCKET = os.getenv('GCS_BUCKET')
GCS_PREFIX_DATA = 'data'
GCS_PREFIX_WS   = 'workspaces'

def _gcs_bucket():
    if not GCS_BUCKET:
        return None
    try:
        from google.cloud import storage
        client = storage.Client()
        return client.bucket(GCS_BUCKET)
    except Exception as e:
        app.logger.warning("GCS unavailable: %s", e)
        return None

def store_read_text(name: str, default_local=True) -> str:
    b = _gcs_bucket()
    if b:
        blob = b.blob(f"{GCS_PREFIX_DATA}/{name}")
        if blob.exists():
            return blob.download_as_text(encoding='utf-8-sig')
    if default_local:
        local_path = os.path.join(app.root_path, name)
        if os.path.exists(local_path):
            with open(local_path, 'r', encoding='utf-8-sig') as f:
                return f.read()
    return ''

def store_write_bytes(name: str, data: bytes, content_type='text/csv'):
    b = _gcs_bucket()
    if b:
        blob = b.blob(f"{GCS_PREFIX_DATA}/{name}")
        blob.upload_from_string(data, content_type=content_type)
    else:
        path = os.path.join(app.root_path, name)
        with open(path, 'wb') as f:
            f.write(data)

def store_read_json(name: str, default: dict):
    try:
        text = store_read_text(name, default_local=True)
        return json.loads(text) if text.strip() else default
    except Exception:
        return default

def store_write_json(name: str, doc: dict):
    data = json.dumps(doc, ensure_ascii=False, indent=2).encode('utf-8')
    store_write_bytes(name, data, content_type='application/json')

def ws_read(ws_id: str):
    b = _gcs_bucket()
    key = f"{GCS_PREFIX_WS}/{ws_id}.json"
    if b:
        blob = b.blob(key)
        if blob.exists():
            return json.loads(blob.download_as_text(encoding='utf-8'))
    p = os.path.join(app.instance_path, 'workspaces', f"{ws_id}.json")
    if os.path.exists(p):
        with open(p, 'r', encoding='utf-8') as f:
            return json.load(f)
    return None

def _norm(s: str) -> str:
    """Uppercase and remove non-alphanumerics (MO 1 -> MO1, ANY. -> ANY)."""
    return re.sub(r'[^A-Z0-9]+', '', (s or '').upper())

def ws_write(ws_id: str, doc: dict):
    b = _gcs_bucket()
    key = f"{GCS_PREFIX_WS}/{ws_id}.json"
    if b:
        blob = b.blob(key)
        blob.upload_from_string(json.dumps(doc, ensure_ascii=False, indent=2), content_type='application/json')
    else:
        ws_dir = os.path.join(app.instance_path, 'workspaces')
        os.makedirs(ws_dir, exist_ok=True)
        p = os.path.join(ws_dir, f"{ws_id}.json")
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)


# ---------- Sharded Audit to GCS (avoid per-object 429) ----------
# Writes small gzipped NDJSON shards under: gs://<bucket>/{GCS_AUDIT_PREFIX}/YYYYMMDD/HH/YYYYMMDDTHHMM-<uuid>.jsonl.gz
# Reading functions aggregate shards for admin views.
import gzip, uuid, threading, time
from queue import Queue, Empty

GCS_AUDIT_PREFIX = os.getenv('GCS_AUDIT_PREFIX', 'audit_logs')
_GCS_AUDIT_LOGGER = None

def _audit_gcs_enabled():
    return bool(_gcs_bucket()) and bool(GCS_BUCKET)

class _ShardedAuditLogger:
    def __init__(self, bucket_name, prefix='audit_logs', flush_interval=1.0, max_batch=200, max_bytes=256*1024):
        from google.cloud import storage
        self.client = storage.Client()
        self.bucket = self.client.bucket(bucket_name)
        self.prefix = prefix.rstrip('/')
        self.flush_interval = flush_interval
        self.max_batch = max_batch
        self.max_bytes = max_bytes
        self.q = Queue()
        self.stop_evt = threading.Event()
        self.t = threading.Thread(target=self._worker, daemon=True)
        self.t.start()

    def log(self, rec: dict):
        # rec should already have the audit columns
        self.q.put(rec or {})

    def _worker(self):
        batch, size, last_flush = [], 0, time.time()
        while not self.stop_evt.is_set():
            timeout = max(0.0, self.flush_interval - (time.time() - last_flush))
            try:
                rec = self.q.get(timeout=timeout)
                batch.append(rec)
                size += len(json.dumps(rec, separators=(',', ':'))) + 1
                if len(batch) >= self.max_batch or size >= self.max_bytes:
                    self._flush(batch); batch, size, last_flush = [], 0, time.time()
            except Empty:
                if batch:
                    self._flush(batch); batch, size, last_flush = [], 0, time.time()

    def _flush(self, batch):
        # group by current date/hour so we create at most one object per flush
        now = datetime.now(ZoneInfo('America/Jamaica')).astimezone(ZoneInfo('UTC'))
        ymd = now.strftime('%Y%m%d')
        hour = now.strftime('%H')
        minute = now.strftime('%M')
        name = f"{self.prefix}/{ymd}/{hour}/{ymd}T{hour}{minute}-{uuid.uuid4().hex}.jsonl.gz"
        lines = [json.dumps(rec, ensure_ascii=False, separators=(',', ':')) for rec in batch]
        data = ("\n".join(lines)).encode('utf-8')
        gz = gzip.compress(data)
        blob = self.bucket.blob(name)
        # simple retry on 429/503
        delay = 0.2
        for _ in range(5):
            try:
                blob.upload_from_string(gz, content_type='application/x-ndjson', content_encoding='gzip')
                break
            except Exception as e:
                code = getattr(e, 'code', None) or getattr(e, 'status_code', None)
                if code in (429, 503):
                    time.sleep(delay + (delay * 0.25))
                    delay = min(delay * 2, 2.0)
                    continue
                raise

def _get_audit_logger():
    global _GCS_AUDIT_LOGGER
    if _GCS_AUDIT_LOGGER is None and _audit_gcs_enabled():
        _GCS_AUDIT_LOGGER = _ShardedAuditLogger(GCS_BUCKET, prefix=GCS_AUDIT_PREFIX)
    return _GCS_AUDIT_LOGGER

def _iter_audit_shards(dfrom: str='', dto: str='', default_days=14):
    """Yield audit rows from GCS shards as dicts. If no date range provided, default to last N days."""
    b = _gcs_bucket()
    if not b:
        return
    # determine date range
    tz = ZoneInfo('America/Jamaica')
    if dfrom:
        start_date = date.fromisoformat(dfrom)
    else:
        start_date = (datetime.now(tz).date() - timedelta(days=default_days-1))
    end_date = date.fromisoformat(dto) if (dto or '').strip() else datetime.now(tz).date()
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    cur = start_date
    while cur <= end_date:
        ymd = cur.strftime('%Y%m%d')
        # list per-hour prefixes to avoid scanning entire bucket
        for h in range(24):
            hour = f"{h:02d}"
            prefix = f"{GCS_AUDIT_PREFIX}/{ymd}/{hour}/"
            try:
                for blob in b.list_blobs(prefix=prefix):
                    if not (blob.name.endswith('.jsonl') or blob.name.endswith('.jsonl.gz')):
                        continue
                    try:
                        raw = blob.download_as_bytes()
                        if blob.name.endswith('.gz'):
                            raw = gzip.decompress(raw)
                        text = raw.decode('utf-8')
                        for line in text.splitlines():
                            if not line.strip(): continue
                            rec = json.loads(line)
                            # Ensure all expected keys exist
                            out = {
                                'timestamp': rec.get('timestamp',''),
                                'user':      rec.get('user',''),
                                'ip':        rec.get('ip',''),
                                'section':   rec.get('section',''),
                                'action':    rec.get('action',''),
                                'key':       rec.get('key',''),
                                'field':     rec.get('field',''),
                                'old':       rec.get('old',''),
                                'new':       rec.get('new',''),
                            }
                            yield out
                    except Exception:
                        continue
            except Exception:
                # listing failed for prefix; skip
                pass
        cur = cur + timedelta(days=1)

def get_audit_rows(dfrom: str='', dto: str=''):
    """Load audit rows either from GCS shards (if enabled) or from legacy CSV."""
    if _audit_gcs_enabled():
        rows = list(_iter_audit_shards(dfrom, dto))
        return ['timestamp','user','ip','section','action','key','field','old','new'], rows
    else:
        headers, rows = load_csv(AUDIT_FILE)
        headers = headers or ['timestamp','user','ip','section','action','key','field','old','new']
        return headers, rows or []
# ---------- Files ----------
EMP_FILE      = 'employees.csv'
RATE_FILE     = 'rates.csv'
ALLOW_FILE    = 'allowance.csv'
PAYCYCLE_FILE = 'paycycle.csv'
PAYROLL_FILE  = 'payroll.csv'
CONFIG_FILE   = 'config.json'
AUDIT_FILE    = 'audit_log.csv'
DEFAULT_CONFIG = { "autosave_minutes": 1 }
USERPREFS_FILE = 'user_prefs.json'

def load_csv(name: str):
    text = store_read_text(name)
    if not text.strip():
        return [], []
    reader = csv.DictReader(io.StringIO(text))
    return reader.fieldnames or [], list(reader)

def save_csv(name: str, fieldnames, rows):
    out = StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    store_write_bytes(name, out.getvalue().encode('utf-8'), content_type='text/csv')

SESSMAP_FILE  = 'sessmap.csv'
SESSRATE_FILE = 'sessrate.csv'
HOLIDAYS_FILE = 'holidays.csv'

def load_session_map():
    _, rows = load_csv(SESSMAP_FILE)
    out = {}
    for r in rows:
        code = (r.get('AllowanceType') or '').strip().upper()
        grp  = _norm(r.get('Group') or '')
        # common typo fix
        if grp == 'CASULTY':
            grp = 'CASUALTY'
        rest_raw = _norm(r.get('DayRestrict') or 'ANY')  # ANY. -> ANY
        rest = rest_raw if rest_raw in ('ANY','SATURDAY','SUNDAY') else 'ANY'
        if code and grp:
            out[code] = {'group': grp, 'restrict': rest}
    return out

def load_session_rates():
    _, rows = load_csv(SESSRATE_FILE)
    out = {}
    def f(x):
        x = (x or '').strip()
        return float(x) if x else 0.0
    for r in rows:
        klass = _norm(r.get('Classification') or '')   # MO 1 -> MO1
        grp   = _norm(r.get('Group') or '')            # CASUALTY/WARD normalized
        if not klass or not grp:
            continue
        out.setdefault(klass, {})[grp] = {
            'WEEKDAY':  f(r.get('WeekdayRate')),
            'SATURDAY': f(r.get('SaturdayRate')),
            'SUNDAY':   f(r.get('SundayRate')),
            'HOLIDAY':  f(r.get('HolidayRate')),
        }
    return out

def load_holidays() -> set[str]:
    _, rows = load_csv(HOLIDAYS_FILE)
    return { (r.get('Date') or '').strip() for r in rows if (r.get('Date') or '').strip() }

def get_employee_classification(emp_id: str) -> str:
    """MO1/MO2/MO3 from Job Post No (HPC/MO 1..3); SHO from Job Title; else UNKNOWN."""
    _, emps = load_csv(EMP_FILE)
    e = next((r for r in emps if (r.get('Employee ID') or '') == emp_id), {})
    jp = (e.get('Job Post No') or '').strip().upper()
    jt = (e.get('Job Title') or '').strip().upper()
    if jp.startswith('HPC/MO 1'): return 'MO1'
    if jp.startswith('HPC/MO 2'): return 'MO2'
    if jp.startswith('HPC/MO 3'): return 'MO3'
    if 'SENIOR HOUSE OFFICER' in jt: return 'SHO'
    return 'UNKNOWN'

def day_type(date_str: str, holidays: set[str]) -> str:
    """WEEKDAY/SATURDAY/SUNDAY/HOLIDAY based on YYYY-MM-DD."""
    if not date_str: return 'WEEKDAY'
    if date_str in holidays: return 'HOLIDAY'
    try:
        y,m,d = map(int, date_str.split('-'))
        wd = datetime(y,m,d).weekday() # 0..6
        if wd == 5: return 'SATURDAY'
        if wd == 6: return 'SUNDAY'
        return 'WEEKDAY'
    except Exception:
        return 'WEEKDAY'

# ---- Nurse On-Call helpers ----
def get_nurse_grade(emp_id: str) -> int | None:
    """Extract RN grade number from Job Post No (e.g., 'HPC/RN 2' -> 2)."""
    _, emps = load_csv(EMP_FILE)
    e = next((r for r in emps if (r.get('Employee ID') or '') == emp_id), {})
    jp = (e.get('Job Post No') or '').upper()
    m = re.search(r'HPC\s*/\s*RN\s*([0-9]+)', jp)
    return int(m.group(1)) if m else None

def nurse_oncall_rate(emp_id: str) -> float | None:
    """FT003: RN 1-3 => 10000.00; RN 4+ => 15000.00; else None."""
    g = get_nurse_grade(emp_id)
    if g is None: 
        return None
    return 10000.0 if g <= 3 else 15000.0

# ---------- Auth via payroll.csv ----------
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.session_protection = 'basic'  # NEW: avoid over-eager invalidations

def load_payroll():
    _, rows = load_csv(PAYROLL_FILE)
    out = []
    for r in rows:
        out.append({
            'email': (r.get('Email') or '').strip().lower(),
            'emp_id': r.get('Employee ID') or '',
            'name': r.get('Name') or '',
            'pw_hash': r.get('PasswordHash') or ''
        })
    return out

class PayrollUser(UserMixin):
    def __init__(self, email, emp_id, name):
        self.id = email
        self.email = email
        self.emp_id = emp_id
        self.name = name

def save_payroll(rows: list[dict]):
    fields = ['Email','Employee ID','Name','PasswordHash']
    normed = []
    for r in rows:
        normed.append({
            'Email': r.get('email') or r.get('Email') or '',
            'Employee ID': r.get('emp_id') or r.get('Employee ID') or '',
            'Name': r.get('name') or r.get('Name') or '',
            'PasswordHash': r.get('pw_hash') or r.get('PasswordHash') or ''
        })
    save_csv(PAYROLL_FILE, fields, rows=normed)

@login_manager.user_loader
def load_user(user_id):
    users = load_payroll()
    u = next((x for x in users if x['email'] == (user_id or '').lower()), None)
    if not u: return None
    return PayrollUser(u['email'], u['emp_id'], u['name'])

# ---------- Email (Gmail SMTP) ----------
def send_mail(to_email: str, subject: str, body: str, html: str | None = None):
    host = os.getenv("SMTP_HOST", "")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "")
    pwd  = os.getenv("SMTP_PASS", "")
    from_email = os.getenv("FROM_EMAIL", user or "noreply@localhost")

    msg = EmailMessage()
    msg["From"] = from_email
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")

    import ssl
    with smtplib.SMTP(host, port, timeout=20) as s:
        s.ehlo(); s.starttls(context=ssl.create_default_context()); s.ehlo()
        s.login(user, pwd)
        s.send_message(msg)

# ---------- Audit ----------

def append_audit(section, action, key, field, old, new):
    # Build audit record
    rec = {
        'timestamp': datetime.now(ZoneInfo('America/Jamaica')).isoformat(timespec='seconds'),
        'user': getattr(current_user, 'email', '') or '',
        'ip': request.remote_addr or '',
        'section': section,
        'action': action,
        'key': key,
        'field': field,
        'old': old if old is not None else '',
        'new': new if new is not None else '',
    }
    # Prefer sharded GCS write to avoid per-object 429
    logger = _get_audit_logger()
    if logger:
        logger.log(rec)
        return
    # Legacy local CSV fallback
    headers, rows = load_csv(AUDIT_FILE)
    if not headers:
        headers = ['timestamp','user','ip','section','action','key','field','old','new']
    rows.append(rec)
    save_csv(AUDIT_FILE, headers, rows)

def _parse_ts(s: str):
    if not s: return None
    try:
        return datetime.fromisoformat(s.strip().replace('Z', '+00:00'))
    except Exception:
        return None

def _apply_audit_filters(rows, q='', user='', section='', action='', dfrom='', dto=''):
    tz = ZoneInfo('America/Jamaica')
    q = (q or '').strip().lower()
    user = (user or '').strip().lower()
    section = (section or '').strip().lower()
    action  = (action or '').strip().lower()
    df = date.fromisoformat(dfrom) if (dfrom or '').strip() else None
    dt = date.fromisoformat(dto)   if (dto   or '').strip() else None

    out = []
    for r in rows:
        if user    and (r.get('user','').lower()    != user):    continue
        if section and (r.get('section','').lower() != section): continue
        if action  and (r.get('action','').lower()  != action):  continue

        ts = _parse_ts(r.get('timestamp',''))
        if ts:
            ld = ts.astimezone(tz).date()
            if df and ld < df: continue
            if dt and ld > dt: continue

        if q:
            hay = ' '.join([
                r.get('timestamp',''), r.get('user',''), r.get('ip',''),
                r.get('section',''), r.get('action',''), r.get('key',''),
                r.get('field',''), r.get('old',''), r.get('new','')
            ]).lower()
            if q not in hay:
                continue

        out.append(r)
    return out

# ---------- Helpers ----------
def normalize_code(s: str) -> str:
    s = (s or '').strip().upper()
    if s.startswith('FT148'): return 'FT148'
    if s.startswith('FT149'): return 'FT149'
    m = re.match(r'[A-Z0-9]+', s)
    return m.group(0) if m else s

def normalize_rows(rows):
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except Exception:
            return []
    if isinstance(rows, list):
        out = []
        for item in rows:
            if isinstance(item, dict):
                out.append(item)
            elif isinstance(item, str):
                try:
                    out.append(json.loads(item))
                except Exception:
                    continue
        return out
    return []

def row_fingerprint(r: dict) -> str:
    key_fields = {
        'emp_id': r.get('emp_id',''),
        'allowance_type': normalize_code(r.get('allowance_type','')),
        'hours': str(r.get('hours','')),
        'occurrences': str(r.get('occurrences','')),
        'amount': str(r.get('amount','')),
        'non_calc_amount': str(r.get('non_calc_amount','')),
        'acting_salary': str(r.get('acting_salary','')),
        'ot_dates': json.dumps(r.get('ot_dates', []), sort_keys=True) if isinstance(r.get('ot_dates'), list) else str(r.get('ot_dates','')),
    }
    s = json.dumps(key_fields, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(s.encode('utf-8')).hexdigest()

def _read_user_prefs():
    return store_read_json(USERPREFS_FILE, {})

def _write_user_prefs(prefs):
    store_write_json(USERPREFS_FILE, prefs)

# ---------- UI ----------
@app.route('/')
@login_required
def index():
    default_ws = request.args.get('ws') or f"{current_user.email.split('@')[0]}-{datetime.utcnow().strftime('ws%Y%m%d%H%M%S')}"
    return render_template('index.html', default_ws=default_ws, user=current_user)

@app.route('/summary/<ws_id>')
@login_required
def summary(ws_id):
    doc = ws_read(ws_id) or {'rows':[], 'meta':{}}
    rows = normalize_rows(doc.get('rows', []))

    # allowance description
    _, amap = load_csv(ALLOW_FILE)
    code_to_desc = {
        (r.get('Allowance Type') or '').strip().upper(): r.get('Description','')
        for r in amap
    }

    # units (and paygroups if you want later)
    _, emps = load_csv(EMP_FILE)
    id_to_unit = { (e.get('Employee ID') or ''): (e.get('Unit') or '') for e in emps }

    def fnum(x):
        try:
            return float(x)
        except Exception:
            return 0.0

    totals = {}
    for r in rows:
        emp_id = r.get('emp_id','')
        code   = (r.get('allowance_type') or '').strip().upper()
        desc   = code_to_desc.get(code, '')
        unit   = id_to_unit.get(emp_id, '')

        key = (emp_id, r.get('name',''), code, desc, unit)

        amt  = fnum(r.get('amount')) + fnum(r.get('non_calc_amount'))
        rate = fnum(r.get('rate'))

        if key not in totals:
            totals[key] = {
                'emp_id': key[0],
                'name': key[1],
                'allowance_type': key[2],
                'allowance_desc': key[3],
                'unit': key[4],
                'total_amount': 0.0,
                'last_rate': 0.0
            }

        totals[key]['total_amount'] += amt
        if rate > 0:
            totals[key]['last_rate'] = rate

    summary_rows = list(totals.values())
    grand = sum(s['total_amount'] for s in summary_rows)

    _, pcy = load_csv(PAYCYCLE_FILE)
    paycycles = [r.get('Paycycle','') for r in pcy]
    meta = doc.get('meta', {})
    work_ms = float(meta.get('work_total_ms') or 0)

    return render_template(
        'summary.html',
        ws_id=ws_id,
        rows=rows,
        summary=summary_rows,
        grand_total=grand,
        paycycles=paycycles,
        user=current_user,
        work_time_ms=int(work_ms)
    )

@app.route('/summary/<ws_id>/csv')
@login_required
def summary_csv(ws_id):
    doc = ws_read(ws_id) or {'rows': []}
    rows = normalize_rows(doc.get('rows', []))

    _, emps = load_csv(EMP_FILE)
    id_to_unit = {e.get('Employee ID',''): (e.get('Unit') or '').strip() for e in emps}

    _, amap = load_csv(ALLOW_FILE)
    code_to_desc = {(r.get('Allowance Type') or '').strip().upper(): r.get('Description','') for r in amap}

    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(['Employee ID','Name','Allowance Type','Allowance Description','Hours','Occurrences','Rate','Amount','Non-Calculated','TRN','Base Rate','Acting Salary','Notes','Unit'])
    for r in rows:
        emp_id = r.get('emp_id','')
        code = (r.get('allowance_type') or '').strip().upper()
        desc = code_to_desc.get(code, '')
        writer.writerow([
            emp_id, r.get('name',''), code, desc,
            r.get('hours',''), r.get('occurrences',''),
            r.get('rate',''), r.get('amount',''), r.get('non_calc_amount',''),
            r.get('trn',''), r.get('base_rate',''), r.get('acting_salary',''),
            r.get('notes',''), id_to_unit.get(emp_id, '')
        ])
    mem = BytesIO(output.getvalue().encode('utf-8'))
    return send_file(mem, mimetype='text/csv', as_attachment=True, download_name=f"summary_{ws_id}.csv")

# ---------- APIs ----------
@app.route('/api/employees')
@login_required
def api_employees():
    _, emps = load_csv(EMP_FILE)
    return jsonify([
        {
            'id': e.get('Employee ID', ''),
            'name': e.get('Name', ''),
            'trn': e.get('TRN', ''),
            'unit': (e.get('Unit') or '').strip(),
            'paygroup': (e.get('Paygroup') or '').strip()
        } for e in emps
    ])

@app.route('/api/employee/<emp_id>')
@login_required
def api_employee(emp_id):
    _, emps = load_csv(EMP_FILE)
    emp = next((e for e in emps if (e.get('Employee ID') or '') == emp_id), None)
    if not emp:
        return jsonify({
            'trn': '', 'name': '', 'base_rate': None,
            'classification': 'UNKNOWN', 'unit': '', 'paygroup': ''
        }), 200

    _, rates = load_csv(RATE_FILE)
    r = next((row for row in rates if (row.get('Employee ID') or '') == emp_id), None)
    base_rate = None
    if r:
        v = r.get('Rate 10') or r.get('Rate 11')
        base_rate = float(v) if (v or '').strip() != '' else None

    return jsonify({
        'trn': emp.get('TRN', ''),
        'name': emp.get('Name', ''),
        'base_rate': base_rate,
        'classification': get_employee_classification(emp_id),
        'unit': (emp.get('Unit') or '').strip(),
        'paygroup': (emp.get('Paygroup') or '').strip()
    })

@app.route('/api/allowance_types')
@login_required
def api_allowance_types():
    _, rows = load_csv(ALLOW_FILE)
    out = []
    for r in rows:
        mode = (r.get('Mode') or '').strip().lower() or None
        mult = r.get('Multiplier')
        day  = r.get('DayRate')
        out.append({
            'type':        (r.get('Allowance Type') or '').strip(),
            'description': r.get('Description',''),
            'mode':        mode,
            'multiplier':  float(mult) if mult else None,
            'day_rate':    float(day) if day else None,
            'code':        r.get('ExportCode',''),
            'per_hour_formula': (r.get('PerHourFormula') or 'mult_x_base').strip().lower()
        })
    return jsonify(out)

@app.route('/api/session-codes')
@login_required
def api_session_codes():
    m = load_session_map()
    return jsonify(sorted(list(m.keys())))

@app.route('/api/paycycles')
@login_required
def api_paycycles():
    _, rows = load_csv(PAYCYCLE_FILE)
    return jsonify([{
        'paycycle': r.get('Paycycle',''),
        'start_date': r.get('Start Date',''),
        'end_date': r.get('End Date',''),
        'paycycle_type': r.get('Paycycle Type',''),
        'year': r.get('Year',''),
        'periodicity': r.get('Periodicity',''),
        'month': r.get('Month','')
    } for r in rows])

@app.route('/api/config', methods=['GET'])
@login_required
def api_config():
    cfg = store_read_json(CONFIG_FILE, DEFAULT_CONFIG.copy())
    return jsonify(cfg)

@app.route('/api/user/prefs', methods=['GET','POST'])
@login_required
def user_prefs():
    prefs = _read_user_prefs()
    me = (current_user.email or '').lower()
    if request.method == 'POST':
        body = request.json or {}
        prefs.setdefault(me, {}).update({
            'last_ws': body.get('last_ws') or prefs.get(me,{}).get('last_ws',''),
            'last_seen_at': datetime.utcnow().isoformat(timespec='seconds')
        })
        _write_user_prefs(prefs)
        return jsonify({'ok': True})
    return jsonify(prefs.get(me, {}))

@app.route('/calculate', methods=['POST'])
@login_required
def calculate():
    data        = request.json or {}
    emp_id      = data.get('emp_id')
    atype_raw   = data.get('allowance_type') or ''
    atype       = normalize_code(atype_raw)

    # normalize inputs
    hours       = float(data.get('hours') or 0)
    occurrences = int(float(data.get('occurrences') or 0))
    acting_sal  = float(data.get('acting_salary') or 0)

    # ---- normalize ot_dates right away ----
    ot_dates_val = data.get('ot_dates')
    if isinstance(ot_dates_val, list):
        ot_dates = [str(x) for x in ot_dates_val]
    elif isinstance(ot_dates_val, str) and ot_dates_val.strip():
        try:
            ot_dates = json.loads(ot_dates_val) if ot_dates_val.strip().startswith('[') \
                       else [s.strip() for s in re.split(r'[|,]', ot_dates_val) if s.strip()]
        except Exception:
            ot_dates = []
    else:
        ot_dates = []

    # ---------- SESSIONAL FIRST ----------
    sessmap  = load_session_map()
    sessinfo = sessmap.get(atype)
    if sessinfo:
        def _norm(s: str) -> str:
            return re.sub(r'[^A-Z0-9]+', '', (s or '').upper())

        klass = _norm(get_employee_classification(emp_id))
        all_rates = load_session_rates()
        class_rates = all_rates.get(klass, {})

        grp      = _norm(sessinfo.get('group') or '')
        restrict = (sessinfo.get('restrict') or 'ANY').upper()
        grp_rates = class_rates.get(grp, {})

        if not grp_rates:
            return jsonify({'rate': None, 'amount': None})

        holidays = load_holidays()

        def allowed(dt):
            if restrict == 'SATURDAY': return dt == 'SATURDAY'
            if restrict == 'SUNDAY':   return dt == 'SUNDAY'
            return True

        hrs = max(0.0, float(hours or 0))
        if hrs <= 0 or not ot_dates:
            hint = grp_rates.get('WEEKDAY') or grp_rates.get('SATURDAY') \
                   or grp_rates.get('SUNDAY') or grp_rates.get('HOLIDAY') or 0.0
            return jsonify({'rate': round(hint,2) if hint else None, 'amount': None})

        total = 0.0
        for ds in ot_dates:
            dt = day_type(ds, holidays)
            if not allowed(dt):
                continue
            r = grp_rates.get(dt, 0.0)
            total += hrs * r

        if total == 0.0:
            return jsonify({'rate': None, 'amount': None})

        display_rate = grp_rates.get('WEEKDAY') or grp_rates.get('SATURDAY') \
                       or grp_rates.get('SUNDAY') or grp_rates.get('HOLIDAY') or 0.0
        return jsonify({'rate': round(display_rate,2), 'amount': round(total,2)})

    # ---------- NON-SESSION (original logic) ----------
    _, rate_rows = load_csv(RATE_FILE)
    r = next((row for row in rate_rows if (row.get('Employee ID') or '') == emp_id), None)
    base_rate = None
    if r:
        v = r.get('Rate 10') or r.get('Rate 11')
        base_rate = float(v) if (v or '').strip() != '' else None

    # find allowance definition
    _, maps = load_csv(ALLOW_FILE)
    m = next((row for row in maps if normalize_code(row.get('Allowance Type')) == atype), None)
    if not m:
        return jsonify({'rate': None, 'amount': None})

    mode = (m.get('Mode') or '').strip().lower()
    mult = float(m['Multiplier']) if m.get('Multiplier') else None
    dayr = float(m['DayRate']) if m.get('DayRate') else None

    # ---- FT003 On-Call (Nurses): occurrences × flat rate by RN grade ----
    if atype == 'FT003':
        rate = nurse_oncall_rate(emp_id)
        if not rate:
            return jsonify({'rate': None, 'amount': None})

        occ_final = occurrences if occurrences > 0 else len(ot_dates or [])
        if occ_final <= 0:
            return jsonify({'rate': round(rate, 2), 'amount': None})

        amount = round(rate * occ_final, 2)
        return jsonify({'rate': round(rate, 2), 'amount': amount})

    # Special: Acting Overtime (FT148 / FT149)
    if atype in ('FT148','FT149'):
        if not mult or acting_sal <= 0 or not r:
            return jsonify({'rate': None, 'amount': None})
        has_10 = (r.get('Rate 10') or '').strip() != ''
        has_11 = (r.get('Rate 11') or '').strip() != ''
        if has_10:
            calc_rate = (acting_sal / 80.0) * mult
        elif has_11:
            calc_rate = (acting_sal / 173.2) * mult
        else:
            return jsonify({'rate': None, 'amount': None})
        amount = round(calc_rate * hours, 2) if hours > 0 else None
        return jsonify({'rate': round(calc_rate, 2), 'amount': amount})

    # Per-hour rules
    phf = (m.get('PerHourFormula') or 'mult_x_base').strip().lower()
    if mode == 'per_hour':
        if phf in ('mult_only', 'hours*multiplier'):
            if not mult:
                return jsonify({'rate': None, 'amount': None})
            rate = float(mult)
            amount = round(hours * rate, 2) if hours > 0 else None
            return jsonify({'rate': round(rate, 2), 'amount': amount})
        if base_rate is None or not mult:
            return jsonify({'rate': None, 'amount': None})
        rate = float(base_rate) * float(mult)
        amount = round(hours * rate, 2) if hours > 0 else None
        return jsonify({'rate': round(rate, 2), 'amount': amount})

    # Per-day rules
    if mode == 'per_day':
        if not dayr:
            return jsonify({'rate': None, 'amount': None})
        rate = float(dayr)
        amount = round(rate * occurrences, 2) if occurrences > 0 else None
        return jsonify({'rate': round(rate, 2), 'amount': amount})

    # Fallback: single-amount style
    if base_rate is None or not mult:
        return jsonify({'rate': None, 'amount': None})
    rate = float(base_rate) * float(mult)
    amount = round(rate, 2)
    return jsonify({'rate': round(rate, 2), 'amount': amount})

def compute_row_amount(data: dict) -> dict:
    """
    Pure calculator used by /calculate and /api/workspaces/<ws_id>/recompute.

    Expects keys:
      emp_id, allowance_type, hours, occurrences, acting_salary, ot_dates (list|str)
    Returns:
      {'rate': float|None, 'amount': float|None}
    """
    def _to_float(x, default=0.0):
        try:
            if x is None: return default
            s = str(x).strip().replace(',', '')
            return float(s) if s else default
        except Exception:
            return default

    def _to_int(x, default=0):
        try:
            if x is None: return default
            s = str(x).strip()
            return int(float(s)) if s else default
        except Exception:
            return default

    def _parse_ot_dates(v):
        if isinstance(v, list):
            return [str(x) for x in v]
        if isinstance(v, str) and v.strip():
            try:
                return json.loads(v) if v.strip().startswith('[') \
                       else [s.strip() for s in re.split(r'[|,]', v) if s.strip()]
            except Exception:
                return []
        return []

    emp_id      = data.get('emp_id')
    atype       = normalize_code(data.get('allowance_type') or '')
    hours       = _to_float(data.get('hours'), 0.0)
    occurrences = _to_int(data.get('occurrences'), 0)
    acting_sal  = _to_float(data.get('acting_salary'), 0.0)
    ot_dates    = _parse_ot_dates(data.get('ot_dates'))

    sessmap  = load_session_map()
    sessinfo = sessmap.get(atype)
    if sessinfo:
        def _norm_local(s: str) -> str:
            return re.sub(r'[^A-Z0-9]+', '', (s or '').upper())

        klass = _norm_local(get_employee_classification(emp_id))
        all_rates   = load_session_rates()
        class_rates = all_rates.get(klass, {})
        grp      = _norm_local(sessinfo.get('group') or '')
        restrict = (sessinfo.get('restrict') or 'ANY').upper()
        grp_rates = class_rates.get(grp, {})

        if not grp_rates:
            return {'rate': None, 'amount': None}

        holidays = load_holidays()

        def allowed(dt):
            if restrict == 'SATURDAY': return dt == 'SATURDAY'
            if restrict == 'SUNDAY':   return dt == 'SUNDAY'
            return True

        display_rate = grp_rates.get('WEEKDAY') or grp_rates.get('SATURDAY') \
                       or grp_rates.get('SUNDAY') or grp_rates.get('HOLIDAY') or 0.0

        hrs = max(0.0, hours)
        if hrs <= 0 or not ot_dates:
            return {'rate': round(display_rate,2) if display_rate else None, 'amount': None}

        total = 0.0
        for ds in ot_dates:
            dt = day_type(ds, holidays)
            if not allowed(dt):
                continue
            r = grp_rates.get(dt, 0.0)
            total += hrs * r

        if total == 0.0:
            return {'rate': None, 'amount': None}

        return {'rate': round(display_rate,2), 'amount': round(total,2)}

    _, rate_rows = load_csv(RATE_FILE)
    rr = next((row for row in rate_rows if (row.get('Employee ID') or '') == emp_id), None)
    base_rate = None
    if rr:
        v = rr.get('Rate 10') or rr.get('Rate 11')
        base_rate = float(v) if (v or '').strip() != '' else None

    _, maps = load_csv(ALLOW_FILE)
    m = next((row for row in maps if normalize_code(row.get('Allowance Type')) == atype), None)
    if not m:
        return {'rate': None, 'amount': None}

    mode = (m.get('Mode') or '').strip().lower()
    mult = float(m['Multiplier']) if m.get('Multiplier') else None
    dayr = float(m['DayRate']) if m.get('DayRate') else None

    if atype == 'FT003':
        rate = nurse_oncall_rate(emp_id)
        if not rate:
            return {'rate': None, 'amount': None}
        occ_final = occurrences if occurrences > 0 else len(ot_dates or [])
        if occ_final <= 0:
            return {'rate': round(rate, 2), 'amount': None}
        amount = round(rate * occ_final, 2)
        return {'rate': round(rate, 2), 'amount': amount}

    if atype in ('FT148','FT149'):
        if not mult or acting_sal <= 0 or not rr:
            return {'rate': None, 'amount': None}
        has_10 = (rr.get('Rate 10') or '').strip() != ''
        has_11 = (rr.get('Rate 11') or '').strip() != ''
        if has_10:
            calc_rate = (acting_sal / 80.0) * mult
        elif has_11:
            calc_rate = (acting_sal / 173.2) * mult
        else:
            return {'rate': None, 'amount': None}
        amount = round(calc_rate * hours, 2) if hours > 0 else None
        return {'rate': round(calc_rate, 2), 'amount': amount}

    phf = (m.get('PerHourFormula') or 'mult_x_base').strip().lower()
    if mode == 'per_hour':
        if phf in ('mult_only', 'hours*multiplier'):
            if not mult:
                return {'rate': None, 'amount': None}
            rate = float(mult)
            amount = round(hours * rate, 2) if hours > 0 else None
            return {'rate': round(rate, 2), 'amount': amount}
        if base_rate is None or not mult:
            return {'rate': None, 'amount': None}
        rate = float(base_rate) * float(mult)
        amount = round(hours * rate, 2) if hours > 0 else None
        return {'rate': round(rate, 2), 'amount': amount}

    if mode == 'per_day':
        if not dayr:
            return {'rate': None, 'amount': None}
        rate = float(dayr)
        amount = round(rate * occurrences, 2) if occurrences > 0 else None
        return {'rate': round(rate, 2), 'amount': amount}

    if base_rate is None or not mult:
        return {'rate': None, 'amount': None}
    rate = float(base_rate) * float(mult)
    amount = round(rate, 2)
    return {'rate': round(rate, 2), 'amount': amount}

@app.route('/api/workspaces/<ws_id>/recompute', methods=['POST'])
@login_required
def ws_recompute(ws_id):
    doc  = ws_read(ws_id) or {'rows':[], 'meta':{}}
    rows = normalize_rows(doc.get('rows', []))

    changed = 0

    for idx, r in enumerate(rows):
        atype = normalize_code(r.get('allowance_type',''))
        has_inputs = any([
            str(r.get('hours','')).strip(),
            str(r.get('occurrences','')).strip(),
            str(r.get('acting_salary','')).strip(),
            r.get('ot_dates')
        ])
        if not atype or not has_inputs:
            continue

        payload = {
            'emp_id':        r.get('emp_id'),
            'allowance_type': atype,
            'hours':         r.get('hours') or 0,
            'occurrences':   r.get('occurrences') or 0,
            'acting_salary': r.get('acting_salary') or 0,
            'ot_dates':      r.get('ot_dates') or []
        }

        out = compute_row_amount(payload)
        old_rate = r.get('rate'); old_amt = r.get('amount')
        r['rate']   = out.get('rate')
        r['amount'] = out.get('amount')

        if str(old_rate)!=str(r['rate']) or str(old_amt)!=str(r['amount']):
            changed += 1
            append_audit('workspace','recompute_row', ws_id, f'row_{idx}',
                         json.dumps({'rate': old_rate, 'amount': old_amt}, ensure_ascii=False),
                         json.dumps({'rate': r['rate'], 'amount': r['amount']}, ensure_ascii=False))

    meta = doc.get('meta', {})
    meta['last_recomputed_at'] = datetime.now(ZoneInfo('America/Jamaica')).isoformat(timespec='seconds')
    meta['last_recomputed_by'] = getattr(current_user, 'email', '') or ''

    ws_write(ws_id, {'rows': rows, 'meta': meta})
    append_audit('workspace','recompute', ws_id, 'rows_changed', '', str(changed))
    return jsonify({'ok': True, 'changed': changed, 'total': len(rows)})

# ---------- Workspaces ----------
@app.route('/api/workspaces/<ws_id>', methods=['GET'])
@login_required
def ws_get(ws_id):
    doc = ws_read(ws_id) or {'rows':[], 'meta':{}}
    doc['rows'] = normalize_rows(doc.get('rows', []))
    return jsonify(doc)

@app.route('/api/workspaces/<ws_id>/save', methods=['POST'])
@login_required
def ws_save(ws_id):
    prefs = _read_user_prefs()
    me = (current_user.email or '').lower()
    prefs.setdefault(me, {})['last_ws'] = ws_id
    prefs[me]['last_seen_at'] = datetime.utcnow().isoformat(timespec='seconds')
    _write_user_prefs(prefs)

    payload = request.json or {}
    new_rows = normalize_rows(payload.get('rows', []))
    new_meta = payload.get('meta', {}) or {}

    prev = ws_read(ws_id) or {'rows': [], 'meta': {}}
    old_rows = normalize_rows(prev.get('rows', []))
    meta     = prev.get('meta', {})

    meta.update({k:v for k,v in new_meta.items()})
    meta['server_saved_at'] = datetime.now(ZoneInfo('America/Jamaica')).isoformat(timespec='seconds')
    meta['server_saved_by'] = getattr(current_user, 'email', '') or ''

    def row_key(r):
        return json.dumps({
            'emp_id':       r.get('emp_id',''),
            'allowance_type': normalize_code(r.get('allowance_type','')),
            'notes':        r.get('notes',''),
            'ot_dates':     r.get('ot_dates', [])
        }, sort_keys=True, ensure_ascii=False)

    old_map = { row_key(r): r for r in old_rows }
    new_map = { row_key(r): r for r in new_rows }

    for k, r in new_map.items():
        if k not in old_map:
            append_audit('workspace','add', ws_id, 'row', '', json.dumps(r, ensure_ascii=False))

    for k, r_new in new_map.items():
        r_old = old_map.get(k)
        if not r_old:
            continue
        watched = ['hours','occurrences','rate','amount','non_calc_amount','acting_salary','base_rate','name','trn']
        diffs = {}
        for f in watched:
            if str(r_old.get(f,'')) != str(r_new.get(f,'')):
                diffs[f] = {'old': r_old.get(f,''), 'new': r_new.get(f,'')}
        if diffs:
            append_audit('workspace','update', ws_id, 'row_fields', 
                         json.dumps({f:v['old'] for f,v in diffs.items()}, ensure_ascii=False),
                         json.dumps({f:v['new'] for f,v in diffs.items()}, ensure_ascii=False))

    for k in old_map.keys() - new_map.keys():
        append_audit('workspace','remove', ws_id, 'row', json.dumps(old_map[k], ensure_ascii=False), '')

    ws_write(ws_id, {'rows': new_rows, 'meta': meta})
    return jsonify({'status':'ok', 'saved': len(new_rows)})

# ---------- Export (MYHR+) ----------
def build_notes(row, mode, ot_dates):
    parts = []
    if row.get('rate'): parts.append(f"rate={row['rate']}")
    if mode == 'per_hour' and row.get('hours'): parts.append(f"hours={row['hours']}")
    if mode == 'per_day' and row.get('occurrences'): parts.append(f"occurrences={row['occurrences']}")
    # FT003 explicitly includes occurrences
    if (mode == 'per_day' or (row.get('allowance_type','').strip().upper() == 'FT003')) and row.get('occurrences'):
        parts.append(f"occurrences={row['occurrences']}")
    if ot_dates:
        parts.append('dates=' + '|'.join(ot_dates))
    return '; '.join(parts)

@app.route('/export/<ws_id>.csv')
@login_required
def export_csv(ws_id):
    doc = ws_read(ws_id) or {'rows':[], 'meta':{}}
    rows = normalize_rows(doc.get('rows', []))
    meta = doc.get('meta', {})
    chosen = request.args.get('paycycle') or meta.get('paycycle') or ''
    _, payrows = load_csv(PAYCYCLE_FILE)
    pay = next((p for p in payrows if (p.get('Paycycle','') == chosen)), None)
    if not pay:
        return "Select a Paycycle first (on Entry page) or pass ?paycycle=...", 400

    _, emps = load_csv(EMP_FILE)
    id_to_trn  = {e.get('Employee ID',''): e.get('TRN','') for e in emps}
    id_to_unit = {e.get('Employee ID',''): (e.get('Unit') or '').strip() for e in emps}

    _, amap = load_csv(ALLOW_FILE)
    code_to_export = {(r.get('Allowance Type') or '').strip().upper(): (r.get('ExportCode') or '').strip() for r in amap}
    code_to_mode   = {(r.get('Allowance Type') or '').strip().upper(): (r.get('Mode') or '').strip().lower() for r in amap}

    out = StringIO()
    w = csv.writer(out)
    w.writerow(['TRN','Emolument Code','Allowance/Deduction','Start Date','End Date','Paycycle type','Amount','Percentage','Notes','GL Code','Paycycle','MDA','Unit'])
    for r in rows:
        code = (r.get('allowance_type') or '').strip().upper()
        emp_id = r.get('emp_id','')
        trn  = r.get('trn') or id_to_trn.get(emp_id, '')
        export_code = code_to_export.get(code, code)
        mode = code_to_mode.get(code, '')
        amount_val = r.get('amount') or r.get('non_calc_amount') or ''
        ot_dates = []
        val = r.get('ot_dates')
        if isinstance(val, list):
            ot_dates = val
        elif isinstance(val, str) and val.strip():
            try:
                ot_dates = json.loads(val) if val.strip().startswith('[') else [d.strip() for d in re.split(r'[|,]', val) if d.strip()]
            except Exception:
                ot_dates = []
        notes = build_notes(r, mode, ot_dates)
        w.writerow([
            trn, export_code, '+',
            pay.get('Start Date',''), pay.get('End Date',''),
            pay.get('Paycycle Type',''),
            amount_val, '', notes, '',
            pay.get('Paycycle',''),
            'University Hospital of the West Indies',
            id_to_unit.get(emp_id, '')
        ])
    mem = BytesIO(out.getvalue().encode('utf-8'))
    ts = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
    return send_file(mem, mimetype='text/csv', as_attachment=True, download_name=f"export_{ts}.csv")

# ---------- Admin ----------
@app.route('/admin')
@login_required
def admin_home():
    return render_template('admin.html', user=current_user)

@app.route('/admin/config', methods=['GET', 'POST'])
@login_required
def admin_config():
    cfg = store_read_json(CONFIG_FILE, DEFAULT_CONFIG.copy())

    if request.method == 'POST':
        minutes = request.form.get('autosave_minutes', '').strip()
        try:
            minutes = int(minutes)
        except Exception:
            minutes = cfg.get('autosave_minutes', 10)

        cfg['autosave_minutes'] = max(1, min(120, minutes))
        store_write_json(CONFIG_FILE, cfg)
        append_audit('settings', 'update', 'autosave_minutes', 'value',
                     '', str(cfg['autosave_minutes']))
        return redirect(url_for('admin_config'))

    return render_template('admin_config.html', cfg=cfg, user=current_user)

# Employees
@app.route('/admin/employees')
@login_required
def admin_employees():
    q   = (request.args.get('q') or '').strip().lower()
    sel_unit = (request.args.get('unit') or '').strip()
    sel_pg   = (request.args.get('paygroup') or '').strip()

    fields, rows = load_csv(EMP_FILE)

    units = sorted({(r.get('Unit') or '').strip() for r in rows if (r.get('Unit') or '').strip()})
    paygroups = sorted({(r.get('Paygroup') or '').strip() for r in rows if (r.get('Paygroup') or '').strip()})

    if q:
        rows = [r for r in rows if q in (r.get('Employee ID','').lower())
                             or q in (r.get('Name','').lower())
                             or q in (r.get('TRN','').lower())]
    if sel_unit:
        rows = [r for r in rows if (r.get('Unit') or '').strip() == sel_unit]
    if sel_pg:
        rows = [r for r in rows if (r.get('Paygroup') or '').strip() == sel_pg]

    page = int(request.args.get('page', 1)); per_page = 50
    total = len(rows)
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    start, end = (page-1)*per_page, (page-1)*per_page + per_page

    return render_template(
        'admin_employees.html',
        employees=rows[start:end], page=page, pages=pages, total=total, q=q,
        units=units, paygroups=paygroups, sel_unit=sel_unit, sel_pg=sel_pg,
        user=current_user
    )

@app.route('/admin/employees/update', methods=['POST'])
@login_required
def admin_employees_update():
    data = request.get_json() or {}
    emp_id = (data.get('employee_id') or '').strip()
    field  = data.get('field')
    value  = (data.get('value') or '').strip()
    if field not in ('TRN', 'Name', 'Unit', 'Paygroup'):
        return jsonify({'ok': False, 'error': 'Invalid field'}), 400

    fields, rows = load_csv(EMP_FILE)
    if not fields:
        fields = ['Employee ID','TRN','Name','Unit','Paygroup']
    for h in ('Unit','Paygroup'):
        if h not in fields: fields.append(h)

    row = next((r for r in rows if (r.get('Employee ID') or '') == emp_id), None)
    if not row:
        return jsonify({'ok': False, 'error': 'Employee not found'}), 404
    old = row.get(field, '')
    row[field] = value
    save_csv(EMP_FILE, fields, rows)
    append_audit('employees', 'update', emp_id, field, old, row[field])
    return jsonify({'ok': True, 'new': row[field]})

@app.route('/admin/employees/add', methods=['POST'])
@login_required
def admin_employees_add():
    data = request.get_json() or {}
    emp_id = (data.get('employee_id') or '').strip()
    trn    = (data.get('trn') or '').strip()
    name   = (data.get('name') or '').strip()
    if not emp_id or not name:
        return jsonify({'ok': False, 'error': 'Employee ID and Name are required'}), 400
    fields, rows = load_csv(EMP_FILE)
    if not fields:
        fields = ['Employee ID','TRN','Name']
    if any((r.get('Employee ID') or '') == emp_id for r in rows):
        return jsonify({'ok': False, 'error': 'Employee ID already exists'}), 409
    new_row = {'Employee ID': emp_id, 'TRN': trn, 'Name': name}
    rows.append(new_row)
    save_csv(EMP_FILE, fields, rows)
    append_audit('employees', 'add', emp_id, 'row', '', json.dumps(new_row, ensure_ascii=False))
    return jsonify({'ok': True, 'row': new_row})

# Rates
@app.route('/admin/rates')
@login_required
def admin_rates():
    q = (request.args.get('q') or '').strip().lower()
    _, rates = load_csv(RATE_FILE)
    if q:
        def match(r):
            return q in (r.get('Employee ID','').lower()) or q in (r.get('Rate 10','').lower()) or q in (r.get('Rate 11','').lower())
        rates = [r for r in rates if match(r)]
    return render_template('admin_rates.html', rates=rates, q=q, user=current_user)

@app.route('/admin/rates/update', methods=['POST'])
@login_required
def admin_rates_update():
    data = request.get_json() or {}
    emp_id = (data.get('employee_id') or '').strip()
    field  = data.get('field')
    value  = (data.get('value') or '').strip()
    if field not in ('Rate 10', 'Rate 11'):
        return jsonify({'ok': False, 'error': 'Invalid field'}), 400
    fields, rows = load_csv(RATE_FILE)
    if not fields:
        fields = ['Employee ID','Rate 10','Rate 11']
    row = next((r for r in rows if (r.get('Employee ID') or '') == emp_id), None)
    if not row:
        return jsonify({'ok': False, 'error': 'Employee not found'}), 404
    old = row.get(field, '')
    if value == '':
        row[field] = ''
    else:
        try:
            row[field] = f"{float(value):.2f}"
        except ValueError:
            return jsonify({'ok': False, 'error': 'Enter a number or leave blank'}), 400
    save_csv(RATE_FILE, fields, rows)
    append_audit('rates', 'update', emp_id, field, old, row[field])
    return jsonify({'ok': True, 'new': row[field]})

@app.route('/admin/rates/add', methods=['POST'])
@login_required
def admin_rates_add():
    data = request.get_json() or {}
    emp_id = (data.get('employee_id') or '').strip()
    r10    = (data.get('rate10') or '').strip()
    r11    = (data.get('rate11') or '').strip()
    if not emp_id:
        return jsonify({'ok': False, 'error': 'Employee ID is required'}), 400
    fields, rows = load_csv(RATE_FILE)
    if not fields:
        fields = ['Employee ID','Rate 10','Rate 11']
    if any((r.get('Employee ID') or '') == emp_id for r in rows):
        return jsonify({'ok': False, 'error': 'Rates for this Employee ID already exist'}), 409
    def fmt(x):
        if str(x).strip()=='':
            return ''
        try: return f"{float(x):.2f}"
        except: return ''
    new_row = {'Employee ID': emp_id, 'Rate 10': fmt(r10), 'Rate 11': fmt(r11)}
    rows.append(new_row)
    save_csv(RATE_FILE, fields, rows)
    append_audit('rates', 'add', emp_id, 'row', '', json.dumps(new_row, ensure_ascii=False))
    return jsonify({'ok': True, 'row': new_row})

# Allowances
@app.route('/admin/allowances')
@login_required
def admin_allowances():
    q = (request.args.get('q') or '').strip().lower()
    _, allowances = load_csv(ALLOW_FILE)
    if q:
        def match(a):
            return q in (a.get('Allowance Type','').lower()) or q in (a.get('Description','').lower()) or q in (a.get('ExportCode','').lower())
        allowances = [a for a in allowances if match(a)]
    return render_template('admin_allowances.html', allowances=allowances, q=q, user=current_user)

@app.route('/admin/allowances/update', methods=['POST'])
@login_required
def admin_allowances_update():
    data = request.get_json() or {}
    code = (data.get('allowance_type') or '').strip()
    field  = data.get('field')
    value  = (data.get('value') or '').strip()
    allowed = ('Description','Mode','Multiplier','DayRate','ExportCode','PerHourFormula')
    if field not in allowed:
        return jsonify({'ok': False, 'error': 'Field not editable'}), 400
    fields, rows = load_csv(ALLOW_FILE)
    if not fields:
        fields = ['Allowance Type','Description','Mode','Multiplier','DayRate','ExportCode','PerHourFormula']
    row = next((r for r in rows if (r.get('Allowance Type') or '').strip() == code), None)
    if not row:
        return jsonify({'ok': False, 'error': 'Allowance not found'}), 404
    old = row.get(field, '')
    if field in ('Multiplier','DayRate'):
        if value == '':
            row[field] = ''
        else:
            try:
                row[field] = f"{float(value):.2f}"
            except ValueError:
                return jsonify({'ok': False, 'error': 'Enter a number or leave blank'}), 400
    else:
        row[field] = value
    if 'PerHourFormula' not in fields:
        fields.append('PerHourFormula')
    save_csv(ALLOW_FILE, fields, rows)
    append_audit('allowances', 'update', code, field, old, row[field])
    return jsonify({'ok': True, 'new': row[field]})

@app.route('/admin/allowances/add', methods=['POST'])
@login_required
def admin_allowances_add():
    data = request.get_json() or {}
    atype = (data.get('type') or '').strip()
    desc  = (data.get('description') or '').strip()
    mode  = (data.get('mode') or '').strip().lower()
    mult  = (data.get('multiplier') or '').strip()
    day   = (data.get('day_rate') or '').strip()
    code  = (data.get('export_code') or '').strip()
    phf   = (data.get('per_hour_formula') or 'mult_x_base').strip().lower()
    if not atype:
        return jsonify({'ok': False, 'error': 'Allowance Type is required'}), 400
    fields, rows = load_csv(ALLOW_FILE)
    if not fields:
        fields = ['Allowance Type','Description','Mode','Multiplier','DayRate','ExportCode','PerHourFormula']
    if any((r.get('Allowance Type') or '').strip().upper() == atype.upper() for r in rows):
        return jsonify({'ok': False, 'error': 'Allowance Type already exists'}), 409
    def num(s):
        s = str(s).strip()
        if s=='': return ''
        try: return f"{float(s):.2f}"
        except: return ''
    new_row = {
        'Allowance Type': atype,
        'Description': desc,
        'Mode': mode,
        'Multiplier': num(mult),
        'DayRate': num(day),
        'ExportCode': code,
        'PerHourFormula': phf
    }
    rows.append(new_row)
    save_csv(ALLOW_FILE, fields, rows)
    append_audit('allowances', 'add', atype, 'row', '', json.dumps(new_row, ensure_ascii=False))
    return jsonify({'ok': True, 'row': new_row})

# Paycycles
@app.route('/admin/paycycles')
@login_required
def admin_paycycles():
    _, p = load_csv(PAYCYCLE_FILE)
    return render_template('admin_paycycles.html', paycycles=p, user=current_user)

# Audit UI + CSV
@app.route('/admin/audit')
@login_required

def admin_audit():
    headers, rows = get_audit_rows(request.args.get('dfrom',''), request.args.get('dto',''))
    headers = headers or ['timestamp','user','ip','section','action','key','field','old','new']

    q       = request.args.get('q', '')
    user    = request.args.get('user', '')
    section = request.args.get('section', '')
    action  = request.args.get('action', '')
    dfrom   = request.args.get('dfrom', '')
    dto     = request.args.get('dto', '')

    users    = sorted({ (r.get('user') or '').strip()    for r in rows if (r.get('user') or '').strip() })
    sections = sorted({ (r.get('section') or '').strip() for r in rows if (r.get('section') or '').strip() })
    actions  = sorted({ (r.get('action') or '').strip()  for r in rows if (r.get('action') or '').strip() })

    filtered = _apply_audit_filters(rows, q, user, section, action, dfrom, dto)

    page = max(1, int(request.args.get('page', 1)))
    per_page = max(10, int(request.args.get('per_page', 50)))
    total = len(filtered)
    start = (page - 1) * per_page
    end   = start + per_page
    page_rows = filtered[start:end]
    pages = max(1, (total + per_page - 1) // per_page)

    return render_template(
        'admin_audit.html',
        headers=headers, rows=page_rows,
        total=total, page=page, pages=pages, per_page=per_page,
        users=users, sections=sections, actions=actions,
        q=q, user_val=user, section_val=section, action_val=action,
        dfrom=dfrom, dto=dto, user=current_user
    )

@app.route('/admin/audit.csv')
@login_required
def admin_audit_csv():
    headers, rows = load_csv(AUDIT_FILE)
    headers = headers or ['timestamp','user','ip','section','action','key','field','old','new']

    q       = request.args.get('q', '')
    user    = request.args.get('user', '')
    section = request.args.get('section', '')
    action  = request.args.get('action', '')
    dfrom   = request.args.get('dfrom') or request.args.get('from', '')
    dto     = request.args.get('dto')   or request.args.get('to', '')

    filtered = _apply_audit_filters(rows, q, user, section, action, dfrom, dto)

    out = StringIO()
    w = csv.DictWriter(out, fieldnames=headers)
    w.writeheader()
    for r in filtered:
        w.writerow({h: r.get(h,'') for h in headers})
    return send_file(
        io.BytesIO(out.getvalue().encode('utf-8')),
        mimetype='text/csv',
        as_attachment=True,
        download_name='audit_filtered.csv'
    )

# ---------- Restore from Audit ----------
@app.route('/admin/restore', methods=['GET','POST'])
@login_required
def admin_restore():
    headers, rows = load_csv(AUDIT_FILE)
    rows = rows or []
    ws_adds = [r for r in rows if (r.get('section') == 'workspace' and r.get('action') == 'add')]
    users    = sorted({ (r.get('user') or '').strip() for r in ws_adds if (r.get('user') or '').strip() })
    ws_keys  = sorted({ (r.get('key')  or '').strip() for r in ws_adds if (r.get('key')  or '').strip() })

    if request.method == 'GET':
        return render_template('admin_restore.html', users=users, ws_keys=ws_keys, user=current_user)

    ws_key    = (request.form.get('ws_key') or '').strip()
    user_flt  = (request.form.get('user') or '').strip().lower()
    dfrom     = (request.form.get('dfrom') or '').strip()
    dto       = (request.form.get('dto') or '').strip()
    new_ws_id = (request.form.get('ws_id') or f"restored_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}").strip()

    tz = ZoneInfo('America/Jamaica')
    df = date.fromisoformat(dfrom) if dfrom else None
    dtv = date.fromisoformat(dto)  if dto else None

    restored = []
    seen = set()

    def _parse_ts_local(s: str):
        if not s: return None
        try:
            return datetime.fromisoformat(s.strip().replace('Z', '+00:00'))
        except Exception:
            return None

    for r in ws_adds:
        if ws_key and (r.get('key','').strip() != ws_key):
            continue
        if user_flt and (r.get('user','').strip().lower() != user_flt):
            continue

        ts = _parse_ts_local(r.get('timestamp',''))
        if ts:
            ld = ts.astimezone(tz).date()
            if df and ld < df: continue
            if dtv and ld > dtv: continue

        try:
            obj = json.loads(r.get('new') or '{}')
            if not isinstance(obj, dict):
                continue
        except Exception:
            continue

        obj['allowance_type'] = normalize_code(obj.get('allowance_type',''))
        v = obj.get('ot_dates')
        if isinstance(v, list):
            obj['ot_dates'] = [str(x) for x in v]
        elif isinstance(v, str) and v.strip():
            try:
                obj['ot_dates'] = json.loads(v) if v.strip().startswith('[') else [s.strip() for s in re.split(r'[|,]', v) if s.strip()]
            except Exception:
                obj['ot_dates'] = []
        else:
            obj['ot_dates'] = []

        fp = row_fingerprint(obj)
        if fp in seen:
            continue
        seen.add(fp)
        restored.append(obj)

    ws_write(new_ws_id, {'rows': restored, 'meta': {
        'restored_from': 'audit',
        'source_ws': ws_key or '(mixed)',
        'restored_by': getattr(current_user, 'email', ''),
        'restored_count': len(restored),
        'restored_at': datetime.now(ZoneInfo('America/Jamaica')).isoformat(timespec='seconds')
    }})

    append_audit('restore','from_audit', new_ws_id, 'rows', '', str(len(restored)))
    return redirect(url_for('index', ws=new_ws_id))

# Upload endpoints (audited)
def upload_employees():
    f = request.files['file']; store_write_bytes(EMP_FILE, f.read()); append_audit('employees','upload', 'employees.csv', '', '', 'uploaded'); return redirect(url_for('admin_employees'))
app.add_url_rule('/upload/employees', view_func=login_required(upload_employees), methods=['POST'])
def upload_rates():
    f = request.files['file']; store_write_bytes(RATE_FILE, f.read()); append_audit('rates','upload', 'rates.csv', '', '', 'uploaded'); return redirect(url_for('admin_rates'))
app.add_url_rule('/upload/rates', view_func=login_required(upload_rates), methods=['POST'])
def upload_allowances():
    f = request.files['file']; store_write_bytes(ALLOW_FILE, f.read()); append_audit('allowances','upload', 'allowance.csv', '', '', 'uploaded'); return redirect(url_for('admin_allowances'))
app.add_url_rule('/upload/allowances', view_func=login_required(upload_allowances), methods=['POST'])
def upload_paycycles():
    f = request.files['file']; store_write_bytes(PAYCYCLE_FILE, f.read()); append_audit('paycycles','upload', 'paycycle.csv', '', '', 'uploaded'); return redirect(url_for('admin_paycycles'))
app.add_url_rule('/upload/paycycles', view_func=login_required(upload_paycycles), methods=['POST'])

def upload_sessmap():
    f = request.files['file']; store_write_bytes(SESSMAP_FILE, f.read())
    append_audit('sessmap','upload','sessmap.csv','','','uploaded')
    return redirect(url_for('admin_home'))
app.add_url_rule('/upload/sessmap', view_func=login_required(upload_sessmap), methods=['POST'])

def upload_sessrate():
    f = request.files['file']; store_write_bytes(SESSRATE_FILE, f.read())
    append_audit('sessrate','upload','sessrate.csv','','','uploaded')
    return redirect(url_for('admin_home'))
app.add_url_rule('/upload/sessrate', view_func=login_required(upload_sessrate), methods=['POST'])

# Import (export.csv)
@app.route('/admin/import', methods=['GET','POST'])
@login_required
def admin_import():
    if request.method == 'GET':
        return render_template('admin_import.html', rows=None, err=None, user=current_user)
    f = request.files.get('file')
    if not f: return render_template('admin_import.html', rows=None, err="No file", user=current_user)
    try:
        text = f.read().decode('utf-8-sig')
        reader = csv.DictReader(io.StringIO(text))
        uploaded = list(reader)
    except Exception as e:
        return render_template('admin_import.html', rows=None, err=f"Parse error: {e}", user=current_user)
    ws_rows = map_export_to_workspace(uploaded)
    return render_template('admin_import_preview.html', rows=ws_rows, raw=ws_rows, user=current_user)

@app.route('/admin/import/commit', methods=['POST'])
@login_required
def admin_import_commit():
    ws_id = (request.form.get('ws_id') or f"import_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}").strip()
    rows_json = request.form.get('rows_json') or '[]'
    try:
        rows = json.loads(rows_json)
    except Exception:
        rows = []
    ws_write(ws_id, {'rows': rows, 'meta': {}})
    append_audit('import','commit', ws_id, 'rows', '', str(len(rows)))
    return redirect(url_for('index', ws=ws_id))

# Import (simple CSV/XLSX: Emp ID, Type, Amount)
@app.route('/admin/import-simple', methods=['GET','POST'])
@login_required
def admin_import_simple():
    if request.method == 'GET':
        return render_template('admin_import_simple.html', rows=None, err=None, user=current_user)
    f = request.files.get('file')
    if not f:
        return render_template('admin_import_simple.html', rows=None, err="No file", user=current_user)
    filename = (f.filename or '').lower()
    try:
        if filename.endswith(('.xlsx', '.xls')):
            if not load_workbook:
                return render_template('admin_import_simple.html', rows=None, err="Excel support not installed on server.", user=current_user)
            data = parse_simple_excel(f)
        else:
            data = parse_simple_csv(f)
    except Exception as e:
        return render_template('admin_import_simple.html', rows=None, err=f"Parse error: {e}", user=current_user)
    _, emps = load_csv(EMP_FILE)
    id_to_emp = {e['Employee ID']: e for e in emps}
    rows = []
    for r in data:
        emp_id = (r.get('Employee ID') or r.get('emp_id') or '').strip()
        atype  = (r.get('Allowance Type') or r.get('allowance_type') or '').strip()
        amt    = r.get('Amount') or r.get('Non-Calculated') or r.get('non_calc_amount') or ''
        amt    = float(amt) if str(amt).strip() != '' else ''
        emp    = id_to_emp.get(emp_id, {})
        rows.append({
            'emp_id': emp_id,
            'trn': emp.get('TRN',''),
            'name': emp.get('Name',''),
            'base_rate': '',
            'allowance_type': normalize_code(atype),
            'hours': '',
            'occurrences': '',
            'rate': '',
            'amount': '',
            'non_calc_amount': amt,
            'acting_salary': '',
            'notes': 'simple-import'
        })
    return render_template('admin_import_simple_preview.html', rows=rows, raw=rows, user=current_user)

@app.route('/admin/import-simple/commit', methods=['POST'])
@login_required
def admin_import_simple_commit():
    ws_id = (request.form.get('ws_id') or f"simple_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}").strip()
    rows_json = request.form.get('rows_json') or '[]'
    try:
        rows = json.loads(rows_json)
    except Exception:
        rows = []
    ws_write(ws_id, {'rows': rows, 'meta': {}})
    append_audit('import-simple','commit', ws_id, 'rows', '', str(len(rows)))
    return redirect(url_for('index', ws=ws_id))

def parse_simple_csv(file_storage):
    text = file_storage.read().decode('utf-8-sig')
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    def keymap(h):
        h = (h or '').strip().lower()
        if h in ('employee id','emp id','employee_id'): return 'Employee ID'
        if h in ('allowance type','allowance','type','allowance_type'): return 'Allowance Type'
        if h in ('amount','non-calculated','non calculated','non_calc_amount'): return 'Amount'
        return h
    for raw in reader:
        r = { keymap(k): v for k,v in raw.items() }
        rows.append(r)
    return rows

def parse_simple_excel(file_storage):
    data = file_storage.read()
    wb = load_workbook(filename=BytesIO(data), read_only=True, data_only=True)
    ws = wb.active
    headers = []
    for cell in ws[1]:
        headers.append(cell.value if cell.value is not None else '')
    def keymap(h):
        h = str(h or '').strip().lower()
        if h in ('employee id','emp id','employee_id'): return 'Employee ID'
        if h in ('allowance type','allowance','type','allowance_type'): return 'Allowance Type'
        if h in ('amount','non-calculated','non calculated','non_calc_amount'): return 'Amount'
        return h
    headers = [keymap(h) for h in headers]
    rows = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        obj = {}
        for i, val in enumerate(row):
            key = headers[i] if i < len(headers) else f'col{i}'
            obj[key] = val if val is not None else ''
        rows.append(obj)
    return rows

def map_export_to_workspace(uploaded_rows):
    _, emps = load_csv(EMP_FILE)
    trn_to_emp = {e['TRN']: {'id': e['Employee ID'], 'name': e['Name']} for e in emps}
    _, amap = load_csv(ALLOW_FILE)
    export_to_code = {(r.get('ExportCode') or '').strip(): (r.get('Allowance Type') or '').strip() for r in amap}
    rows = []
    for r in uploaded_rows:
        trn = (r.get('TRN') or '').strip()
        emp = trn_to_emp.get(trn, {})
        code = export_to_code.get((r.get('Emolument Code') or '').strip(), '')
        atype = (code or '').strip()
        amount = (r.get('Amount') or '').strip()
        notes = (r.get('Notes') or '').strip()
        rate_m = re.search(r'(?i)rate\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)', notes or '')
        hours_m = re.search(r'(?i)hours\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)', notes or '')
        occ_m   = re.search(r'(?i)occurrences?\s*[:=]\s*([0-9]+)', notes or '')
        dates_m = re.search(r'(?i)dates\s*[:=]\s*([0-9,|\-\s/]+)', notes or '')
        ot_dates = []
        if dates_m:
            ot_dates = [d.strip() for d in re.split(r'[|,]', dates_m.group(1)) if d.strip()]
        row = {
            'emp_id': emp.get('id',''),
            'trn': trn,
            'name': emp.get('name',''),
            'base_rate': '',
            'allowance_type': atype,
            'hours': hours_m.group(1) if hours_m else '',
            'occurrences': occ_m.group(1) if occ_m else '',
            'rate': rate_m.group(1) if rate_m else '',
            'amount': amount,
            'non_calc_amount': '',
            'acting_salary': '',
            'notes': notes,
            'ot_dates': ot_dates
        }
        rows.append(row)
    return rows

# ---------- Auth routes ----------
RESET_SALT = "password-reset"
def _serializer():
    key = app.secret_key if isinstance(app.secret_key, str) else os.getenv("SECRET_KEY", "dev-secret-key-change-me")
    return URLSafeTimedSerializer(key, salt=RESET_SALT)

def make_reset_token(email: str) -> str:
    return _serializer().dumps({"email": email})

def read_reset_token(token: str, max_age_seconds: int = 3600) -> str | None:
    try:
        data = _serializer().loads(token, max_age=max_age_seconds)
        return (data or {}).get("email")
    except (BadSignature, SignatureExpired):
        return None

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''
        users = load_payroll()
        u = next((x for x in users if x['email'] == email), None)
        if not u or not u['pw_hash'] or not check_password_hash(u['pw_hash'], password):
            return render_template('login.html', error="Invalid credentials")
        login_user(PayrollUser(u['email'], u['emp_id'], u['name']))
        return redirect(request.args.get('next') or url_for('index'))
    return render_template('login.html')

@app.route('/forgot', methods=['GET','POST'])
def forgot_password():
    message = None
    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        users = load_payroll()
        user = next((u for u in users if (u['email'] or '').lower() == email), None)
        try:
            if user:
                token = make_reset_token(email)
                link  = url_for('reset_password', token=token, _external=True)
                html  = f"""
                    <p>Hello {user.get('name') or ''},</p>
                    <p>You requested a password reset for the Allowance App.</p>
                    <p><a href="{link}">Click here to reset your password</a> (valid for 1 hour).</p>
                    <p>If you didn’t request this, you can ignore this email.</p>
                """
                send_mail(email, "Reset your Allowance App password", f"Reset link: {link}", html=html)
                append_audit('auth','password_reset_request', email, 'email', '', 'sent')
            else:
                append_audit('auth','password_reset_request', email, 'email', '', 'no_match')
        except Exception as e:
            app.logger.warning("SMTP error on password reset: %s", e)
            append_audit('auth','password_reset_request', email, 'email', '', 'smtp_error')
        message = "If that email exists in our system, a reset link has been sent."
    return render_template('forgot_password.html', message=message)

@app.route('/reset/<token>', methods=['GET','POST'])
def reset_password(token):
    email = read_reset_token(token, max_age_seconds=3600)
    if not email:
        return render_template('reset_password.html', invalid=True)
    message = None
    if request.method == 'POST':
        pwd  = request.form.get('password') or ''
        pwd2 = request.form.get('password2') or ''
        if len(pwd) < 8:
            message = "Password must be at least 8 characters."
        elif pwd != pwd2:
            message = "Passwords do not match."
        else:
            users = load_payroll()
            u = next((x for x in users if (x['email'] or '').lower() == email.lower()), None)
            if not u:
                append_audit('auth','password_reset_fail', email, 'account', '', 'missing')
                return render_template('reset_password.html', invalid=True)
            new_hash = generate_password_hash(pwd)
            u['pw_hash'] = new_hash
            save_payroll(users)
            append_audit('auth','password_reset_ok', email, 'PasswordHash', '(hidden)', '(hidden)')
            return redirect(url_for('login', reset='ok'))
    return render_template('reset_password.html', invalid=False, email=email, message=message)

@app.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/.well-known/appspecific/com.chrome.devtools.json')
def chrome_devtools_probe():
    return Response(status=204)

if __name__ == '__main__':
    app.run(debug=True, use_reloader=False)


# === PWA Offline Batch Sync Endpoint ===
from flask import request, jsonify

def get_gcs_logger():
    try:
        from google.cloud import storage
    except Exception as e:
        return None, e
    bucket_name = os.environ.get('GCS_BUCKET')
    if not bucket_name:
        return None, RuntimeError('GCS_BUCKET not set')
    client = storage.Client()
    bucket = client.bucket(bucket_name)
    return bucket, None

def _write_gcs_shard(bucket, prefix, records):
    import gzip, uuid, json
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    ymd = now.strftime("%Y%m%d")
    hour = now.strftime("%H")
    name = f"{prefix}/{ymd}/{hour}/{ymd}T{now.strftime('%H%M')}-{uuid.uuid4().hex}.jsonl.gz"
    body = ("\\n".join(json.dumps(r, separators=(',',':')) for r in records)).encode('utf-8')
    gz = gzip.compress(body)
    blob = bucket.blob(name)
    blob.upload_from_string(gz, content_type='application/x-ndjson', content_encoding='gzip')
    return name


@app.post('/api/batch_sync')
def api_batch_sync():
    payload = request.get_json(silent=True) or {}
    workspace = payload.get('workspace') or 'default'
    items = payload.get('items') or []
    if not isinstance(items, list) or not items:
        return jsonify({"ok": False, "error": "No items", "persisted": False}), 400

    pref = os.environ.get('GCS_AUDIT_PREFIX', 'audit_logs')

    # Try GCS
    persisted = False
    gcs_name = None
    bucket, err = get_gcs_logger()
    records = []
    for it in items:
        rec = {"workspace": workspace, "ts": it.get('ts'), "type": it.get('type') or 'save', "data": it.get('data')}
        records.append(rec)

    try:
        if bucket:
            # Write to GCS shard
            gcs_name = _write_gcs_shard(bucket, pref, records)
            persisted = True
    except Exception as e:
        # Fall through to local
        pass

    # Local fallback if GCS not configured or failed
    if not persisted:
        try:
            now = datetime.now(timezone.utc)
            ymd = now.strftime("%Y%m%d")
            hour = now.strftime("%H")
            minute = now.strftime("%M")
            base_dir = Path(os.environ.get("LOCAL_SHARDS_DIR", "./offline_shards"))
            shard_dir = base_dir / pref / ymd / hour
            shard_dir.mkdir(parents=True, exist_ok=True)
            name = f"{ymd}T{hour}{minute}-{uuid.uuid4().hex}.jsonl.gz"
            body = ("\n".join(json.dumps(r, separators=(',',':')) for r in records)).encode('utf-8')
            gz = gzip.compress(body)
            with open(shard_dir / name, "wb") as f:
                f.write(gz)
            persisted = True
            gcs_name = str(shard_dir / name)
        except Exception as e:
            return jsonify({ "ok": False, "error": f"Persist failed: {e.__class__.__name__}", "persisted": False }), 503

    return jsonify({ "ok": True, "synced": len(items), "gcs": gcs_name, "persisted": persisted })
