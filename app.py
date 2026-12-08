import os, io, base64, hmac, secrets, hashlib, re, json, urllib.request, urllib.error
import threading
from collections import defaultdict, deque
from datetime import date, timedelta, datetime, timezone
from zoneinfo import ZoneInfo
from functools import wraps
import qrcode
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash
from supabase import create_client

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY")
if not app.secret_key or len(app.secret_key) < 32 or app.secret_key.startswith("CHANGE-ME"):
    raise RuntimeError("Set FLASK_SECRET_KEY to a random secret of at least 32 characters in .env and Render Environment.")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "1" if os.getenv("RENDER") else "0") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)
URL, KEY = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_ROLE_KEY")
if not URL or not KEY:
    raise RuntimeError("Add SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY to .env")
db = create_client(URL, KEY)

# Per-worker login throttling; use shared storage for a cluster-wide limit.
LOGIN_ATTEMPT_LIMIT = 10
LOGIN_WINDOW_SECONDS = 15 * 60
_login_attempts = defaultdict(deque)
_login_attempts_lock = threading.Lock()

def login_bucket(identity, remote_addr):
    key = hashlib.sha256(f"{(identity or '').strip().lower()}|{remote_addr or ''}".encode()).hexdigest()
    now = datetime.now(timezone.utc).timestamp()
    with _login_attempts_lock:
        attempts = _login_attempts[key]
        while attempts and now - attempts[0] >= LOGIN_WINDOW_SECONDS:
            attempts.popleft()
    return key, now

BORROW_DAYS = 7  # Standard borrowing period for both books and laptops/equipment
FINE_PER_DAY = float(os.getenv("FINE_PER_DAY", "5"))        # per book, per late day
CURRENCY = os.getenv("CURRENCY_SYMBOL", "₱")
MAX_ACTIVE = int(os.getenv("MAX_ACTIVE_BOOKS", "5"))         # pending + approved reservations + borrowed loans
REMIND_DAYS = 3
NOTIFICATION_RETENTION_DAYS = max(1, int(os.getenv("NOTIFICATION_RETENTION_DAYS", "90")))
STAFF = ("Admin", "Librarian", "Support")  # legacy Support accounts use the standard library-personnel dashboard
SUPPORT_ROLE = "Support"
MEMBERS = ("Student", "Faculty")


# ---------- helpers ----------
LIBRARY_TIMEZONE = ZoneInfo("Asia/Manila")
LIBRARY_CLOSING_TIME = (16, 0)

def local_now():
    return datetime.now(LIBRARY_TIMEZONE)

def after_hours_request_info(created_at):
    """Return whether a request was submitted at/after 4 PM Manila time and when approval is allowed."""
    if not created_at:
        return {"after_hours": False, "approval_ready": True, "submitted_local": None}
    try:
        stamp = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        submitted = stamp.astimezone(LIBRARY_TIMEZONE)
    except (TypeError, ValueError):
        return {"after_hours": False, "approval_ready": True, "submitted_local": None}
    after_hours = (submitted.hour, submitted.minute, submitted.second) >= (16, 0, 0)
    approval_date = submitted.date() + timedelta(days=1) if after_hours else submitted.date()
    return {
        "after_hours": after_hours,
        "approval_ready": local_now().date() >= approval_date,
        "submitted_local": submitted.strftime("%b %d, %Y %I:%M %p"),
    }

def get_one(table, rid):
    data = db.table(table).select("*").eq("id", rid).limit(1).execute().data or []
    return data[0] if data else None

def get_many(table, columns="*", order="id", desc=False):
    return db.table(table).select(columns).order(order, desc=desc).execute().data or []

def to_int(value, default=0):
    """Legacy tolerant conversion; use strict_int for user-submitted values."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def strict_int(value, minimum=1, maximum=None):
    """Return an integer only for a plain whole-number input in the allowed range."""
    raw = str(value or "").strip()
    if not re.fullmatch(r"[0-9]+", raw):
        return None
    number = int(raw)
    if number < minimum or (maximum is not None and number > maximum):
        return None
    return number


def valid_email(value):
    """Reject whitespace, malformed local parts, and invalid domain labels."""
    value = (value or "").strip()
    if not value or len(value) > 254 or any(ch.isspace() for ch in value):
        return False
    if value.count("@") != 1:
        return False
    local, domain = value.rsplit("@", 1)
    if (not local or len(local) > 64 or local.startswith(".") or local.endswith(".")
            or ".." in local or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+", local)):
        return False
    if len(domain) > 253 or "." not in domain:
        return False
    labels = domain.split(".")
    if any(not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
           or not re.fullmatch(r"[A-Za-z0-9-]+", label) for label in labels):
        return False
    return len(labels[-1]) >= 2 and labels[-1].isalpha()


def valid_person_name(value):
    """Allow real name characters, spaces, apostrophes, hyphens and initials."""
    value = (value or "").strip()
    if not value or len(value) > 120:
        return False
    return bool(re.fullmatch(r"[^\W\d_]+\.?(?:[ '-][^\W\d_]+\.?)*", value, flags=re.UNICODE))


def valid_date(value):
    """Strict YYYY-MM-DD validation; returns a date or None."""
    try:
        parsed = date.fromisoformat(str(value or ""))
        return parsed if parsed.isoformat() == value else None
    except (TypeError, ValueError):
        return None


def clean_text(value, maximum=120):
    value = (value or "").strip()
    if not value or len(value) > maximum or any(ord(ch) < 32 for ch in value):
        return None
    return value


def academic_choices():
    choices = {
        "department": {
            "College of Instruction", "Institute of Business Management", "Institute of Engineering",
            "Institute of Entrepreneurship", "Institute of Technology",
            "Institute of Technical Teacher Education", "Bachelor in Library and Information Science",
        },
        "course": set(),
        "year_level": {"1st Year", "2nd Year", "3rd Year", "4th Year"},
    }
    try:
        rows = db.table("academic_options").select("option_type,name").eq("is_active", True).order("name").execute().data or []
        for row in rows:
            kind, name = row.get("option_type"), (row.get("name") or "").strip()
            if kind in choices and name:
                choices[kind].add(name)
    except Exception:
        # Older databases may not have the optional academic_options table yet.
        try:
            rows = db.table("users").select("department,course_year").execute().data or []
            for row in rows:
                if row.get("department"):
                    choices["department"].add(row["department"].strip())
                if row.get("course_year"):
                    course, separator, year = row["course_year"].partition(" - ")
                    if course.strip():
                        choices["course"].add(course.strip())
                    if separator and year.strip():
                        choices["year_level"].add(year.strip())
        except Exception:
            app.logger.exception("Could not load academic dropdown choices.")
    if not choices["department"] or not choices["course"]:
        try:
            rows = db.table("users").select("department,course_year").execute().data or []
            for row in rows:
                if not choices["department"] and row.get("department"):
                    choices["department"].add(row["department"].strip())
                if not choices["course"] and row.get("course_year"):
                    course, separator, year = row["course_year"].partition(" - ")
                    if course.strip():
                        choices["course"].add(course.strip())
                    if separator and year.strip() and not any("Year" in entry for entry in choices["year_level"]):
                        choices["year_level"].add(year.strip())
        except Exception:
            app.logger.exception("Could not load profile-based academic options.")
    return {kind: sorted(values, key=str.casefold) for kind, values in choices.items()}


def academic_department_group(value):
    """Normalize department names, including legacy names, for course matching."""
    normalized = re.sub(r"[^A-Z0-9]", "", (value or "").upper())
    if "ENGINEERING" in normalized:
        return "engineering"
    if any(term in normalized for term in ("TECHNICALTEACHER", "VOCATIONALTEACHER")):
        return "technical_teacher_education"
    if "LIBRARY" in normalized and ("INFORMATIONSCIENCE" in normalized or "BLISS" in normalized):
        return "library_information_science"
    if "ENTREPRENEURSHIP" in normalized:
        return "entrepreneurship"
    if any(term in normalized for term in ("BUSINESS", "MANAGEMENT")):
        return "business_management"
    if "TECHNOLOGY" in normalized or "COMPUTERSCIENCE" in normalized:
        return "technology"
    if "INSTRUCTION" in normalized or "TEACHEREDUCATION" in normalized:
        return "instruction"
    return None


def academic_department_for_course(course):
    """Associate known course codes and names with their academic department group."""
    normalized = re.sub(r"[^A-Z0-9]", "", (course or "").upper())
    if normalized.startswith(("BSCPE", "BSCE", "BSEE", "BSME", "BSCHE", "BSIE")) or "ENGINEERING" in normalized:
        return "engineering"
    if normalized.startswith(("BTVTED", "BTVTE")) or "TECHNICALTEACHER" in normalized:
        return "technical_teacher_education"
    if normalized.startswith(("BLISS", "BLIS")) or "LIBRARYANDINFORMATIONSCIENCE" in normalized:
        return "library_information_science"
    if normalized.startswith("BSENTREP") or "ENTREPRENEURSHIP" in normalized:
        return "entrepreneurship"
    if normalized.startswith(("BSBA", "BSHM", "BSTM", "BSBM", "BSA")) or any(
        term in normalized for term in ("BUSINESS", "ACCOUNTANCY", "HOSPITALITY", "TOURISMMANAGEMENT")
    ):
        return "business_management"
    if normalized.startswith(("BSIT", "BSCS", "BSIS", "ACT")) or any(term in normalized for term in ("INFORMATIONTECHNOLOGY", "COMPUTERSCIENCE")):
        return "technology"
    if normalized.startswith(("BEED", "BSED", "BTLED")) or any(
        term in normalized for term in ("ELEMENTARYEDUCATION", "SECONDARYEDUCATION", "TEACHEREDUCATION")
    ):
        return "instruction"
    return None


def academic_courses_by_department(choices):
    return {
        department: [course for course in choices["course"]
                     if academic_department_for_course(course) == academic_department_group(department)]
        for department in choices["department"]
    }



def require_login(f):
    @wraps(f)
    def login_wrapper(*args, **kwargs):
        # Check if the user is logged in
        if not session.get("user_id"):
            flash("Please log in first.", "warning")
            return redirect(url_for("login"))

        return f(*args, **kwargs)

    return login_wrapper


def require_role(*roles):
    def deco(fn):
        @wraps(fn)
        def role_wrapper(*args, **kwargs):
            if session.get("role") not in roles:
                flash("You do not have permission to open that page.", "danger")
                return redirect(url_for("dashboard"))

            return fn(*args, **kwargs)

        return role_wrapper

    return deco



def send_email(to_email, subject, body):
    """Send email through the private Google Apps Script HTTPS relay."""
    service_url = (os.getenv("EMAIL_SERVICE_URL") or "").strip()
    service_secret = (os.getenv("EMAIL_SERVICE_SECRET") or "").strip()
    recipient = (to_email or "").strip()

    if not service_url or not service_secret:
        app.logger.error("Email service is not configured. Check EMAIL_SERVICE_URL and EMAIL_SERVICE_SECRET in .env.")
        return False
    if not service_url.startswith("https://") or not service_url.endswith("/exec"):
        app.logger.error("Email service URL must be the HTTPS Google Apps Script web app URL ending in /exec.")
        return False
    if not recipient or not valid_email(recipient) or not str(subject or "").strip() or not str(body or "").strip():
        app.logger.error("Email request has an invalid recipient, subject, or message body.")
        return False

    payload = json.dumps({
        "secret": service_secret,
        "to": recipient,
        "subject": str(subject).strip()[:200],
        "body": str(body),
    }).encode("utf-8")
    req = urllib.request.Request(
        service_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        # Apps Script may redirect its ContentService response to a Google-hosted URL.
        with urllib.request.urlopen(req, timeout=30) as response:
            raw_response = response.read().decode("utf-8", errors="replace")
        try:
            result = json.loads(raw_response)
        except json.JSONDecodeError:
            app.logger.error("Google email service returned an unexpected response (not JSON).")
            return False

        if result.get("ok") is True:
            app.logger.info("Google email service accepted the message for %s.", recipient)
            return True

        # Do not log the request payload or shared secret.
        app.logger.error("Google email service rejected the message: %s", result.get("error") or "unspecified error")
        return False
    except urllib.error.HTTPError as exc:
        app.logger.error("Google email service returned HTTP status %s.", exc.code)
        return False
    except (urllib.error.URLError, TimeoutError, OSError):
        app.logger.exception("Could not connect to the Google email service over HTTPS.")
        return False
    except Exception:
        app.logger.exception("Unexpected error while sending email through Google Apps Script.")
        return False

def email_user(uid, subject, message):
    try:
        rows = db.table("users").select("email,full_name").eq("id", uid).limit(1).execute().data or []
        if rows and rows[0].get("email"):
            send_email(rows[0]["email"], subject, f"Hello {rows[0].get('full_name') or 'Library Desk user'},\n\n{message}\n\nLibrary Desk")
    except Exception:
        app.logger.exception("Could not look up recipient email")

def notify(uid, title, message, email=True):
    db.table("notifications").insert({
        "user_id": uid, "title": title, "message": message, "is_read": False
    }).execute()
    # Notification events also reach the account's registered email.
    # Pass email=False when a dedicated, detailed email is sent separately.
    if email:
        email_user(uid, title, message)

def app_link(endpoint, **values):
    """Absolute link for use inside emails.
    Set APP_BASE_URL (e.g. https://library-desk.onrender.com) so links work on other devices;
    otherwise the link uses the address the staff member is browsing from (127.0.0.1 locally)."""
    base = (os.getenv("APP_BASE_URL") or "").strip().rstrip("/")
    if base:
        return base + url_for(endpoint, **values)
    if os.getenv("RENDER") or os.getenv("FLASK_ENV") == "production":
        raise RuntimeError("APP_BASE_URL must be configured for production email links.")
    return url_for(endpoint, _external=True, **values)

def fmt_date(value):
    try:
        return date.fromisoformat(str(value)).strftime("%A, %B %d, %Y")
    except (TypeError, ValueError):
        return str(value or "N/A")

def borrower_block(user):
    lines = [
        f"  Name:           {user.get('full_name') or 'N/A'}",
        f"  School ID:      {user.get('school_id') or 'N/A'}",
        f"  Role:           {user.get('role') or 'N/A'}",
    ]
    if user.get("department"):
        lines.append(f"  Department:     {user['department']}")
    if user.get("course_year"):
        lines.append(f"  Course / Year:  {user['course_year']}")
    lines.append(f"  Email:          {user.get('email') or 'N/A'}")
    return "\n".join(lines)

def send_book_loan_email(loan, book, user):
    """Confirmation email for an issued book. Never raises; returns True/False.
    A failure is logged and must never undo the borrowing transaction."""
    try:
        to = (user or {}).get("email")
        if not to:
            app.logger.error("Book loan #%s confirmation not sent: borrower (user_id=%s) has no email address.",
                             loan.get("id"), loan.get("user_id"))
            return False
        qty = loan.get("quantity") or 1
        qr_link = app_link("loan_qr", loan_id=loan["id"])
        body = (
            f"Hello {user.get('full_name') or 'Library Desk user'},\n\n"
            "Your book has been issued. Here are the details of your borrowing:\n\n"
            "BOOK\n"
            f"  Title:          {book.get('title') or 'N/A'}\n"
            f"  Author:         {book.get('author') or 'N/A'}\n"
            f"  Copies:         {qty}\n\n"
            "BORROWER\n"
            f"{borrower_block(user)}\n\n"
            "DATES\n"
            f"  Borrowed on:    {fmt_date(loan.get('borrowed_date'))}\n"
            f"  RETURN BY:      {fmt_date(loan.get('due_date'))}\n\n"
            f"Late returns are charged {CURRENCY}{FINE_PER_DAY:.2f} per book, per day.\n\n"
            "YOUR QR CODE\n"
            "Log in to Library Desk and open this link to show your QR code at the library desk:\n"
            f"  {qr_link}\n\n"
            "Library Desk"
        )
        ok = send_email(to, f"Book borrowing confirmation: {book.get('title') or 'your book'}", body)
        if not ok:
            app.logger.error("Book loan #%s was recorded, but the confirmation email to %s could not be sent.", loan.get("id"), to)
        return ok
    except Exception:
        app.logger.exception("Book loan #%s was recorded, but building/sending the confirmation email failed.", (loan or {}).get("id"))
        return False

def send_equipment_loan_email(loan, item, user):
    """Confirmation email for an issued laptop/equipment. Never raises; returns True/False."""
    try:
        to = (user or {}).get("email")
        if not to:
            app.logger.error("Equipment loan #%s confirmation not sent: borrower (user_id=%s) has no email address.",
                             loan.get("id"), loan.get("user_id"))
            return False
        qr_link = app_link("equipment_loan_qr", loan_id=loan["id"])
        kind = item.get("equipment_type") or "Equipment"
        body = (
            f"Hello {user.get('full_name') or 'Library Desk user'},\n\n"
            f"Your {kind.lower()} has been issued. Here are the details of your borrowing:\n\n"
            f"{kind.upper()}\n"
            f"  Brand:          {item.get('brand') or 'N/A'}\n"
            f"  Model:          {item.get('model') or 'N/A'}\n"
            f"  Asset tag:      {item.get('asset_tag') or 'N/A'}\n"
            f"  Condition out:  {loan.get('condition_out') or item.get('condition') or 'N/A'}\n\n"
            "BORROWER\n"
            f"{borrower_block(user)}\n\n"
            "DATES\n"
            f"  Borrowed on:    {fmt_date(loan.get('borrowed_date'))}\n"
            f"  RETURN BY:      {fmt_date(loan.get('due_date'))}\n\n"
            "Please return the device on time and in the same condition.\n\n"
            "YOUR QR CODE\n"
            "Log in to Library Desk and open this link to show your QR code at the library desk:\n"
            f"  {qr_link}\n\n"
            "Library Desk"
        )
        subject = f"{kind} borrowing confirmation: {item.get('brand') or ''} {item.get('model') or ''} ({item.get('asset_tag') or ''})"
        ok = send_email(to, re.sub(r"\s+", " ", subject).strip(), body)
        if not ok:
            app.logger.error("Equipment loan #%s was recorded, but the confirmation email to %s could not be sent.", loan.get("id"), to)
        return ok
    except Exception:
        app.logger.exception("Equipment loan #%s was recorded, but building/sending the confirmation email failed.", (loan or {}).get("id"))
        return False

def qr_image(text):
    image = qrcode.make(text)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()

def enrich(loan):
    """Add days_left, lateness and fine to a loan row (calculated, not stored)."""
    today = local_now().date()
    due = date.fromisoformat(loan["due_date"])
    end = date.fromisoformat(loan["returned_date"]) if loan.get("returned_date") else today
    loan["days_left"] = (due - today).days
    loan["is_overdue"] = loan["status"] == "Borrowed" and due < today
    loan["late_days"] = max((end - due).days, 0)
    loan["fine"] = loan["late_days"] * FINE_PER_DAY * loan.get("quantity", 1)
    return loan

def title_of(loan):
    return (loan.get("books") or {}).get("title", "Your book")

def sync_reminders(uid, active_loans):
    """Store one in-app reminder per loan per state (due soon / overdue). Runs when the user opens the dashboard."""
    for l in active_loans:
        if l["is_overdue"]:
            title, msg = "Book overdue", f"'{title_of(l)}' was due on {l['due_date']}. Please return it as soon as possible."
        elif l["days_left"] <= REMIND_DAYS:
            title, msg = "Return reminder", f"'{title_of(l)}' is due on {l['due_date']}."
        else:
            continue
        exists = db.table("notifications").select("id").eq("user_id", uid).eq("message", msg).limit(1).execute().data
        if not exists:
            notify(uid, title, msg)


def purge_old_notifications():
    """Delete notifications older than the configured retention period."""
    cutoff = (local_now() - timedelta(days=NOTIFICATION_RETENTION_DAYS)).astimezone(timezone.utc).isoformat()
    old_rows = db.table("notifications").select("id").lt("created_at", cutoff).execute().data or []
    if old_rows:
        db.table("notifications").delete().lt("created_at", cutoff).execute()
    return len(old_rows)

def active_count(uid):
    res = db.table("reservations").select("quantity").eq("user_id", uid).in_("status", ["Pending", "Approved"]).execute().data or []
    loans = db.table("loans").select("quantity").eq("user_id", uid).eq("status", "Borrowed").execute().data or []
    return sum(x["quantity"] for x in res) + sum(x["quantity"] for x in loans)

def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]

app.jinja_env.globals["csrf_token"] = csrf_token

@app.before_request
def admin_idle_timeout():
    """Automatically sign out Admin sessions after 15 minutes without activity."""
    if session.get("user_id") and session.get("role") == "Admin":
        now = datetime.now(timezone.utc).timestamp()
        last = session.get("_last_activity")
        if last and now - float(last) > 15 * 60:
            session.clear()
            flash("You were signed out after 15 minutes of inactivity for account security.", "warning")
            if request.endpoint not in ("login", "register", "forgot_password", "reset_password", "static"):
                return redirect(url_for("login"))
        else:
            session["_last_activity"] = now


@app.before_request
def validate_current_account():
    """Re-check account status and role so stale signed cookies cannot retain access."""
    uid = session.get("user_id")
    if not uid or request.endpoint in ("login", "register", "forgot_password", "reset_password", "static", "scheduled_reminders"):
        return None
    try:
        current = db.table("users").select("id,role,is_active").eq("id", uid).limit(1).execute().data or []
        account = current[0] if current else None
        if not account or not account.get("is_active", True) or account.get("role") != session.get("role"):
            session.clear()
            flash("Your account access has changed. Please sign in again.", "warning")
            return redirect(url_for("login"))
    except Exception:
        app.logger.exception("Could not validate the current signed-in account.")
        session.clear()
        abort(503)
    return None


@app.before_request
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("_csrf")
        if not sent or not expected or not hmac.compare_digest(sent, expected):
            # The scheduled job authenticates with its own bearer secret.
            if request.endpoint != "scheduled_reminders":
                abort(400)


@app.context_processor
def inject_globals():
    return {"today": local_now().date().isoformat(), "borrow_days": BORROW_DAYS, "fine_per_day": FINE_PER_DAY,
            "currency": CURRENCY, "max_active": MAX_ACTIVE, "staff_roles": STAFF, "member_roles": MEMBERS,
            "max_pickup": (local_now().date() + timedelta(days=14)).isoformat()}

@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(503)
@app.errorhandler(500)
def http_error(e):
    msgs = {
        400: "That request could not be verified. Go back, refresh the page, and try again.",
        403: "You do not have access to this page.",
        404: "We could not find that page.",
        503: "The account service is temporarily unavailable. Please try again shortly.",
        500: "Something went wrong on our side. Please go back and try again, or tell the library staff.",
    }
    code = getattr(e, "code", 500) or 500
    message = msgs.get(code, "Something went wrong.")

    # Prefer the styled template, but keep error handling working if a deployment
    # is missing error.html or its template directory is misconfigured.
    try:
        return render_template("error.html", code=code, message=message), code
    except Exception:
        app.logger.exception("Could not render templates/error.html")
        from markupsafe import escape
        page = f"""<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>Library Desk - Error {escape(code)}</title>
<style>body{{font-family:Inter,system-ui,sans-serif;background:#f4f5f7;color:#222;display:grid;place-items:center;min-height:90vh;margin:0}}main{{background:white;padding:32px;border-radius:14px;max-width:520px;box-shadow:0 8px 30px #0001}}a{{color:#315b45}}</style></head>
<body><main><h1>Error {escape(code)}</h1><p>{escape(message)}</p><p><a href=\"/\">Return to Library Desk</a></p></main></body></html>"""
        return page, code, {"Content-Type": "text/html; charset=utf-8"}


# ---------- auth ----------
@app.route("/")
def home():
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))

@app.route("/register", methods=["GET", "POST"])
@require_login
@require_role("Admin")
def register():
    choices = academic_choices()
    courses_by_department = academic_courses_by_department(choices)
    if request.method == "POST":
        f = request.form
        first_name = f.get("first_name", "").strip()
        middle_name = f.get("middle_name", "").strip()
        surname = f.get("surname", "").strip()
        name_parts = [part for part in (first_name, middle_name, surname) if part]
        name = " ".join(name_parts)
        school_id = f.get("school_id", "").strip()
        raw_username, raw_email = f.get("username", ""), f.get("email", "")
        username, email = raw_username, raw_email.lower()
        password, role = f.get("password", ""), f.get("role", "")
        valid_name_parts = (valid_person_name(first_name) and valid_person_name(surname)
                            and (not middle_name or valid_person_name(middle_name)))
        if (not all([first_name, surname, school_id, username, email, password]) or role not in MEMBERS
                or any(ch.isspace() for ch in raw_username) or any(ch.isspace() for ch in raw_email)
                or not valid_email(email) or not valid_name_parts
                or not re.fullmatch(r"[0-9]{1,7}", school_id)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,29}", username)):
            flash("Check the required fields. Names must be valid, School ID must contain up to 7 digits only, and username/email must be valid.", "danger")
        elif (len(password) < 10 or len(password) > 128 or any(ch.isspace() for ch in password)
              or not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password)
              or not re.search(r"[0-9]", password) or not re.search(r"[^A-Za-z0-9\s]", password)):
            flash("Use 10–128 characters with no spaces. Include uppercase and lowercase letters, a number, and a special character.", "danger")
        elif password != f.get("confirm", ""):
            flash("Passwords do not match.", "danger")
        else:
            try:
                department = f.get("department", "").strip()
                course = f.get("course", "").strip()
                year_level = f.get("year_level", "").strip()
                text_field_pattern = r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ .&()/,'-]{0,99}"
                year_level_pattern = r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9 .&()/,'-]{0,99}"
                if ((department and not re.fullmatch(text_field_pattern, department))
                        or (course and not re.fullmatch(text_field_pattern, course))
                        or (year_level and not re.fullmatch(year_level_pattern, year_level))
                        or department not in choices["department"] and department
                        or course not in choices["course"] and course
                        or course and (not department or academic_department_for_course(course) != academic_department_group(department))
                        or year_level not in choices["year_level"] and year_level):
                    raise ValueError("Choose a course that belongs to the selected department, and select academic details from the available options.")
                academic_parts = [part for part in (course, year_level) if part]
                course_year = " - ".join(academic_parts) or None
                db.table("users").insert({
                    "full_name": name, "school_id": school_id, "username": username,
                    "email": email, "password_hash": generate_password_hash(password),
                    "role": role, "department": department or None, "course_year": course_year,
                    "is_active": True
                }).execute()
                flash("Account created. You can now log in.", "success")
                return redirect(url_for("login"))
            except ValueError as error:
                flash(str(error), "danger")
            except Exception:
                flash("Registration failed. Your username, email, or school ID may already be registered.", "danger")
    return render_template("register.html", academic_choices=choices, courses_by_department=courses_by_department)

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        identity = request.form.get("identity", "")
        submitted_password = request.form.get("password", "")
        identity_is_email = "@" in identity
        valid_identity = (valid_email(identity.lower()) if identity_is_email else
                          bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,29}", identity)))
        if (not identity or len(identity) > 254 or not valid_identity or any(ch.isspace() for ch in identity)
                or not submitted_password or len(submitted_password) > 128
                or any(ch.isspace() for ch in submitted_password)):
            flash("Enter a valid username/email and password.", "danger")
            return render_template("login.html")
        bucket, now = login_bucket(identity, request.remote_addr)
        with _login_attempts_lock:
            if len(_login_attempts[bucket]) >= LOGIN_ATTEMPT_LIMIT:
                flash("Too many unsuccessful sign-in attempts. Please wait 15 minutes and try again.", "danger")
                return render_template("login.html"), 429
        try:
            found = db.table("users").select("*").eq("username", identity).limit(1).execute().data or []
            if not found:
                found = db.table("users").select("*").eq("email", identity.lower()).limit(1).execute().data or []

            user = found[0] if found else None
            if user and user.get("is_active", True) and check_password_hash(
                user["password_hash"], submitted_password
            ):
                with _login_attempts_lock:
                    _login_attempts.pop(bucket, None)
                session.clear()
                session.permanent = bool(request.form.get("remember_me"))
                session.update(
                    user_id=user["id"],
                    username=user["username"],
                    full_name=user.get("full_name") or user["username"],
                    role=user["role"],
                    department=user.get("department") or "",
                    course_year=user.get("course_year") or ""
                )
                return redirect(url_for("dashboard"))
        except Exception:
            app.logger.exception("Login could not verify credentials because the account service failed.")
            flash("Sign-in is temporarily unavailable. Please try again shortly.", "danger")
            return render_template("login.html"), 503

        with _login_attempts_lock:
            _login_attempts[bucket].append(now)
        flash("Incorrect username/email or password, or the account is inactive.", "danger")

    return render_template("login.html")

@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not valid_email(email):
            flash("Enter a valid registered email address.", "danger")
            return render_template("forgot_password.html")
        try:
            # Use the same public response whether or not the account exists.
            rows = db.table("users").select("id,email,full_name").eq("email", email).limit(1).execute().data or []
            if rows:
                raw_token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
                expires = datetime.now(timezone.utc) + timedelta(minutes=30)
                db.table("password_reset_tokens").insert({
                    "user_id": rows[0]["id"], "token_hash": token_hash,
                    "expires_at": expires.isoformat(), "used_at": None
                }).execute()
                reset_link = app_link("reset_password", token=raw_token)
                sent = send_email(
                    email,
                    "Reset your Library Desk password",
                    f"Hello {rows[0].get('full_name') or 'user'},\n\n"
                    f"Use this one-time link within 30 minutes to reset your password:\n{reset_link}\n\n"
                    "If you did not request this, ignore this email."
                )
                if not sent:
                    app.logger.error("Password reset email could not be sent for a registered account.")
                    flash("We could not send the reset email. Please contact the library administrator.", "danger")
                    return render_template("forgot_password.html")
            flash("If that email is registered, a password reset link has been sent. Please check your inbox.", "success")
            return redirect(url_for("login"))
        except Exception:
            app.logger.exception("Forgot-password request failed. Check the password_reset_tokens table and Supabase configuration.")
            flash("Password recovery is temporarily unavailable. Please contact the library administrator.", "danger")
            return render_template("forgot_password.html")
    return render_template("forgot_password.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    try:
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        rows = db.table("password_reset_tokens").select("*").eq("token_hash", token_hash).is_("used_at", "null").limit(1).execute().data or []
        valid = None
        if rows:
            candidate = rows[0]
            try:
                expiry = datetime.fromisoformat(candidate["expires_at"].replace("Z", "+00:00"))
                if expiry > datetime.now(timezone.utc):
                    valid = candidate
            except (ValueError, TypeError, KeyError):
                valid = None
        if not valid:
            flash("This reset link is invalid or expired. Please request a new one.", "danger")
            return redirect(url_for("forgot_password"))
        if request.method == "POST":
            password = request.form.get("password", "")
            confirm = request.form.get("confirm", "")
            if (len(password) < 10 or len(password) > 128 or any(ch.isspace() for ch in password)
                    or not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password)
                    or not re.search(r"[0-9]", password) or not re.search(r"[^A-Za-z0-9\s]", password)):
                flash("Use 10–128 characters with no spaces, including uppercase, lowercase, a number, and a special character.", "danger")
            elif password != confirm:
                flash("The passwords do not match.", "danger")
            else:
                db.table("users").update({"password_hash": generate_password_hash(password)}).eq("id", valid["user_id"]).execute()
                db.table("password_reset_tokens").update({"used_at": datetime.now(timezone.utc).isoformat()}).eq("user_id", valid["user_id"]).is_("used_at", "null").execute()
                flash("Your password has been reset. Please log in with your new password.", "success")
                return redirect(url_for("login"))
        return render_template("reset_password.html")
    except Exception:
        app.logger.exception("Password reset failed. Check the password_reset_tokens table and users.password_hash column.")
        flash("We could not complete password reset. Please request a new link or contact the library administrator.", "danger")
        return redirect(url_for("forgot_password"))


# ---------- Help Center and Support tickets ----------
def make_ticket_number():
    return f"HD-{local_now():%y%m%d}-{secrets.token_hex(3).upper()}"

@app.route("/help", methods=["GET", "POST"])
def help_center():
    # The Help Center feature has been removed from the current user interface.
    return redirect(url_for("dashboard") if session.get("user_id") else url_for("login"))
    if session.get("role") == SUPPORT_ROLE:
        return redirect(url_for("support_dashboard"))
    prefill = {"full_name": "", "email": ""}
    if session.get("user_id"):
        try:
            u = get_one("users", session["user_id"]) or {}
            prefill = {"full_name": u.get("full_name") or "", "email": u.get("email") or ""}
        except Exception:
            pass
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        category = request.form.get("category", "").strip()
        message = request.form.get("message", "").strip()
        categories = ("Account/Login Help", "Borrowing Assistance", "Reservation or Return", "Website Problem", "Other")
        if (not valid_person_name(name) or not valid_email(email) or category not in categories
                or not message or len(message) > 4000 or any(ord(ch) < 32 and ch not in "\n\r\t" for ch in message)):
            flash("Please check your name, email, concern type, and message (maximum 4,000 characters).", "danger")
            prefill = {"full_name": name, "email": email}
        else:
            try:
                raw_token = secrets.token_urlsafe(36)
                token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
                ticket_number = make_ticket_number()
                tracking_link = app_link("track_ticket", token=raw_token)
                result = db.table("support_tickets").insert({
                    "ticket_number": ticket_number, "full_name": name, "email": email,
                    "category": category, "message": message, "status": "Waiting",
                    "access_token_hash": token_hash,
                    "access_expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
                }).execute()
                ticket = (result.data or [None])[0]
                if not ticket:
                    raise RuntimeError("Ticket insert returned no record")
                # Alert every active Support account so a new public request is not missed.
                try:
                    support_users = db.table("users").select("email,full_name").eq("role", SUPPORT_ROLE).eq("is_active", True).execute().data or []
                    support_link = app_link("support_dashboard")
                    for support_user in support_users:
                        if support_user.get("email"):
                            send_email(
                                support_user["email"],
                                f"New Library Desk support request {ticket_number}",
                                f"Hello {support_user.get('full_name') or 'Support'},\n\n"
                                f"A new request was submitted by {name} ({email}).\n"
                                f"Concern: {category}\nMessage: {message}\n\n"
                                f"Open the Support dashboard: {support_link}\n\nLibrary Desk"
                            )
                except Exception:
                    app.logger.exception("Ticket %s was saved, but Support staff notifications failed.", ticket_number)
                sent = send_email(email, f"Library Desk support ticket {ticket_number}",
                    f"Hello {name},\n\nYour concern has been received.\nQueue number: Q{(ticket.get('queue_number') or 0):03d}\nTicket number: {ticket_number}\n\n"
                    f"Use this secure link to view your ticket and Support replies (valid for 30 days):\n{tracking_link}\n\n"
                    "Keep this email private. If you did not submit this request, you can ignore it.\n\nLibrary Desk Support")
                if sent:
                    return render_template("help_submitted.html", ticket_number=ticket_number, queue_number=ticket.get("queue_number", 0), email=email, email_sent=True)
                app.logger.error("Support ticket %s was saved but its tracking email could not be sent", ticket_number)
                return render_template("help_submitted.html", ticket_number=ticket_number, queue_number=ticket.get("queue_number", 0), email=email, email_sent=False)
            except Exception:
                app.logger.exception("Could not create a public Help Center ticket")
                flash("We could not submit your request right now. Please try again later.", "danger")
                prefill = {"full_name": name, "email": email}
    return render_template("help_center.html", prefill=prefill)

@app.route("/help/track/<token>")
def track_ticket(token):
    # Legacy ticket links are no longer part of the current Library Desk interface.
    return redirect(url_for("dashboard") if session.get("user_id") else url_for("login"))
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    rows = db.table("support_tickets").select("*").eq("access_token_hash", token_hash).limit(1).execute().data or []
    ticket = rows[0] if rows else None
    if not ticket:
        flash("That tracking link is invalid. Please use the link from your support email.", "danger")
        return redirect(url_for("help_center"))
    try:
        expires = datetime.fromisoformat(ticket["access_expires_at"].replace("Z", "+00:00"))
        if expires <= datetime.now(timezone.utc):
            flash("This tracking link has expired. Please contact the library or submit a new request.", "warning")
            return redirect(url_for("help_center"))
    except (ValueError, TypeError, KeyError):
        abort(404)
    replies = db.table("support_replies").select("message,created_at,author_role").eq("ticket_id", ticket["id"]).order("created_at").execute().data or []
    if ticket.get("status") != "Completed":
        earlier = db.table("support_tickets").select("id").neq("status", "Completed").lt("created_at", ticket.get("created_at")).execute().data or []
        queue_position = len(earlier) + 1
    else:
        queue_position = None
    return render_template("ticket_tracking.html", ticket=ticket, replies=replies, queue_position=queue_position)

@app.route("/support/tickets")
@require_login
@require_role("Support")
def support_dashboard():
    return redirect(url_for("dashboard"))
    all_tickets = db.table("support_tickets").select(
        "id,ticket_number,queue_number,full_name,email,category,status,created_at"
    ).order("created_at", desc=True).execute().data or []
    active_queue = sorted(
        [t for t in all_tickets if t.get("status") != "Completed"],
        key=lambda t: t.get("created_at") or ""
    )
    positions = {t["id"]: index + 1 for index, t in enumerate(active_queue)}
    for ticket in all_tickets:
        ticket["queue_position"] = positions.get(ticket["id"])
    counts = {
        status: sum(1 for t in all_tickets if t.get("status") == status)
        for status in ("Waiting", "Now Serving", "Completed")
    }
    status_filter = request.args.get("status", "")
    if status_filter not in ("Waiting", "Now Serving", "Completed"):
        status_filter = ""
    tickets = [
        t for t in all_tickets
        if not status_filter or t.get("status") == status_filter
    ]
    tickets.sort(key=lambda t: (t.get("status") == "Completed", t.get("created_at") or ""))
    return render_template(
        "support_dashboard.html", tickets=tickets, counts=counts,
        positions=positions, status_filter=status_filter
    )

@app.route("/support/ticket/<int:ticket_id>", methods=["GET", "POST"])
@require_login
@require_role("Support")
def support_ticket_detail(ticket_id):
    return redirect(url_for("dashboard"))
    ticket = get_one("support_tickets", ticket_id)
    if not ticket:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "reply":
            message = request.form.get("message", "").strip()
            if not message or len(message) > 4000:
                flash("Enter a reply of up to 4,000 characters.", "danger")
            else:
                try:
                    db.table("support_replies").insert({
                        "ticket_id": ticket_id, "message": message, "author_role": "Support",
                        "author_name": session.get("full_name", "Library Desk Support")
                    }).execute()
                    sent = send_email(ticket["email"], f"Reply to Library Desk ticket {ticket['ticket_number']}",
                        f"Hello {ticket['full_name']},\n\nSupport has replied to your request:\n\n{message}\n\n"
                        "Open your original secure tracking link to view the full conversation.\n\nLibrary Desk Support")
                    flash("Reply saved and email sent." if sent else "Reply saved, but the email could not be sent. Check the email service settings.", "success" if sent else "warning")
                except Exception:
                    app.logger.exception("Could not save reply for support ticket %s", ticket_id)
                    flash("Could not save the reply. Please try again.", "danger")
        elif action == "status":
            status = request.form.get("status")
            if ticket.get("status") == "Completed":
                flash("This request is already completed and cannot be reopened here.", "warning")
            elif status not in ("Waiting", "Now Serving"):
                flash("Use the resolution form below to complete a request. A resolution reply is required.", "danger")
            else:
                db.table("support_tickets").update({"status": status}).eq("id", ticket_id).execute()
                sent = send_email(
                    ticket["email"],
                    f"Library Desk ticket {ticket['ticket_number']} updated",
                    f"Hello {ticket['full_name']},\n\nYour support request is now: {status}.\n"
                    "Support is working on your concern. Use your secure tracking link to view updates.\n\nLibrary Desk Support"
                )
                flash(
                    "Ticket status updated and user notified." if sent
                    else "Ticket status updated. The email could not be sent.",
                    "success" if sent else "warning"
                )
        elif action == "complete":
            resolution = request.form.get("resolution", "").strip()
            if ticket.get("status") == "Completed":
                flash("This request is already completed.", "info")
            elif ticket.get("status") != "Now Serving":
                flash("Move the request to Now Serving before completing it.", "warning")
            elif not resolution or len(resolution) > 4000:
                flash("Write a resolution message (maximum 4,000 characters) before completing this request.", "danger")
            else:
                try:
                    db.table("support_replies").insert({
                        "ticket_id": ticket_id,
                        "message": resolution,
                        "author_role": "Support",
                        "author_name": session.get("full_name", "Library Desk Support")
                    }).execute()
                    db.table("support_tickets").update({"status": "Completed"}).eq("id", ticket_id).execute()
                    sent = send_email(
                        ticket["email"],
                        f"Your Library Desk request {ticket['ticket_number']} is resolved",
                        f"Hello {ticket['full_name']},\n\nSupport has completed your request. Resolution: \n\n"
                        f"{resolution}\n\nOpen your secure tracking link from the original confirmation email to view the full conversation.\n\nLibrary Desk Support"
                    )
                    flash(
                        "Resolution saved, ticket completed, and user notified." if sent
                        else "Resolution saved and ticket completed. The notification email could not be sent.",
                        "success" if sent else "warning"
                    )
                except Exception:
                    app.logger.exception("Could not complete support ticket %s", ticket_id)
                    flash("The request could not be completed. Please try again.", "danger")
        return redirect(url_for("support_ticket_detail", ticket_id=ticket_id))
    replies = db.table("support_replies").select("*").eq("ticket_id", ticket_id).order("created_at").execute().data or []
    if ticket.get("status") != "Completed":
        earlier = db.table("support_tickets").select("id").neq("status", "Completed").lt("created_at", ticket.get("created_at")).execute().data or []
        queue_position = len(earlier) + 1
    else:
        queue_position = None
    return render_template("support_ticket_detail.html", ticket=ticket, replies=replies, queue_position=queue_position)


@app.route("/support/reminders", methods=["GET", "POST"])
@require_login
@require_role("Support")
def support_reminders():
    return redirect(url_for("dashboard"))
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        note = request.form.get("note", "").strip()
        due_date = request.form.get("due_date", "").strip() or None
        if not title or len(title) > 160 or len(note) > 2000:
            flash("Enter a reminder title (maximum 160 characters) and a note (maximum 2,000 characters).", "danger")
        else:
            db.table("support_reminders").insert({
                "title": title, "note": note, "due_date": due_date,
                "is_done": False, "created_by": session.get("user_id")
            }).execute()
            flash("Reminder added.", "success")
        return redirect(url_for("support_reminders"))
    reminders = db.table("support_reminders").select("*").order("is_done").order("due_date").order("created_at", desc=True).execute().data or []
    return render_template("support_reminders.html", reminders=reminders)

@app.route("/support/reminders/<int:reminder_id>/done", methods=["POST"])
@require_login
@require_role("Support")
def complete_support_reminder(reminder_id):
    return redirect(url_for("dashboard"))
    db.table("support_reminders").update({"is_done": True}).eq("id", reminder_id).execute()
    flash("Reminder marked as taken care of.", "success")
    return redirect(url_for("support_reminders"))


@app.route("/scheduled-reminders", methods=["POST"])
def scheduled_reminders():
    """Call daily from an external scheduler using Authorization: Bearer CRON_SECRET."""
    secret = os.getenv("CRON_SECRET", "")
    auth = request.headers.get("Authorization", "")
    if not secret or not hmac.compare_digest(auth, "Bearer " + secret):
        abort(403)
    today = local_now().date()
    sent = 0
    deleted_notifications = purge_old_notifications()
    # Book loans
    books = db.table("loans").select("id,user_id,due_date,status,books(title)").eq("status", "Borrowed").execute().data or []
    for loan in books:
        due = date.fromisoformat(loan["due_date"])
        days = (due - today).days
        if days == REMIND_DAYS:
            title, msg = "Book return reminder", f"Your book '{(loan.get('books') or {}).get('title','book')}' is due on {due.isoformat()} (in 3 days)."
        elif days < 0:
            title, msg = "Book overdue", f"Your book '{(loan.get('books') or {}).get('title','book')}' was due on {due.isoformat()}. Please return it as soon as possible."
        else:
            continue
        exists = db.table("notifications").select("id").eq("user_id",loan["user_id"]).eq("message",msg).limit(1).execute().data or []
        if not exists:
            notify(loan["user_id"], title, msg); sent += 1
    # Equipment loans
    equipment = db.table("equipment_loans").select("id,user_id,due_date,status,equipment(asset_tag,equipment_type)").eq("status", "Borrowed").execute().data or []
    for loan in equipment:
        due = date.fromisoformat(loan["due_date"]); days = (due - today).days
        item = loan.get("equipment") or {}; label = item.get("asset_tag") or item.get("equipment_type") or "equipment"
        if days == REMIND_DAYS:
            title, msg = "Equipment return reminder", f"Your {label} is due on {due.isoformat()} (in 3 days)."
        elif days < 0:
            title, msg = "Equipment overdue", f"Your {label} was due on {due.isoformat()}. Please return it as soon as possible."
        else:
            continue
        exists = db.table("notifications").select("id").eq("user_id",loan["user_id"]).eq("message",msg).limit(1).execute().data or []
        if not exists:
            notify(loan["user_id"], title, msg); sent += 1
    return {"ok": True, "notifications_sent": sent, "old_notifications_deleted": deleted_notifications,
            "notification_retention_days": NOTIFICATION_RETENTION_DAYS}

@app.route("/logout", methods=["POST"])
@require_login
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- dashboards ----------
@app.route("/dashboard")
@require_login
def dashboard():
    if session["role"] in STAFF:
        # Load a bounded activity window for dashboard history and charts.
        books = get_many("books", order="title")
        loans = db.table("loans").select("status,due_date,quantity").execute().data or []
        activity_loans = db.table("loans").select("id,book_id,user_id,borrowed_date,due_date,returned_date,status,quantity,books(title,isbn),users(full_name,school_id)").order("created_at", desc=True).limit(1000).execute().data or []
        today = local_now().date().isoformat()
        pending_rows = db.table("reservations").select("id").eq("status", "Pending").execute().data or []
        approved = db.table("reservations").select("id").eq("status", "Approved").execute().data or []
        equipment_items = db.table("equipment").select("id,status").execute().data or []
        equipment_pending = db.table("equipment_reservations").select("id").eq("status", "Pending").execute().data or []
        equipment_loans = db.table("equipment_loans").select("due_date").eq("status", "Borrowed").execute().data or []
        stats = {
            "titles": len(books),
            "available": sum(b["available_copies"] for b in books),
            "borrowed": sum((x.get("quantity") or 1) for x in loans if x["status"] == "Borrowed"),
            "pending": len(pending_rows),
            "ready": len(approved),
            "overdue": sum(x["status"] == "Borrowed" and x["due_date"] < today for x in loans),
            "equipment_total": len(equipment_items),
            "equipment_available": sum(x["status"] == "Available" for x in equipment_items),
            "equipment_borrowed": sum(x["status"] == "Borrowed" for x in equipment_items),
            "equipment_pending": len(equipment_pending),
            "equipment_overdue": sum(bool(x.get("due_date") and x["due_date"] < today) for x in equipment_loans),
            "equipment_reserved": sum(x["status"] == "Reserved" for x in equipment_items),
            "copies_total": sum(b["total_copies"] for b in books),
        }
        overdue_loans = [loan for loan in activity_loans if loan.get("status") == "Borrowed" and loan.get("due_date", "") < today]
        overdue_loans.sort(key=lambda loan: loan.get("due_date") or "")
        recent_checkouts = activity_loans[:8]
        top_counts = {}
        today_date = local_now().date()
        chart_days = [today_date - timedelta(days=offset) for offset in range(6, -1, -1)]
        borrowed_by_day = {day.isoformat(): 0 for day in chart_days}
        returned_by_day = {day.isoformat(): 0 for day in chart_days}
        for loan in activity_loans:
            title = (loan.get("books") or {}).get("title") or "Unknown title"
            top_counts[title] = top_counts.get(title, 0) + (loan.get("quantity") or 1)
            if loan.get("borrowed_date") in borrowed_by_day:
                borrowed_by_day[loan["borrowed_date"]] += loan.get("quantity") or 1
            if loan.get("returned_date") in returned_by_day:
                returned_by_day[loan["returned_date"]] += loan.get("quantity") or 1
        chart_max = max([1, *borrowed_by_day.values(), *returned_by_day.values()])
        def chart_points(values):
            return " ".join(f"{20 + index * 80},{145 - round(value / chart_max * 115)}" for index, value in enumerate(values.values()))
        chart_labels = [day.strftime("%a") for day in chart_days]
        return render_template("staff_dashboard.html", stats=stats, overdue_loans=overdue_loans[:8],
            recent_checkouts=recent_checkouts, top_books=sorted(top_counts.items(), key=lambda row: row[1], reverse=True)[:5],
            chart_labels=chart_labels, borrowed_points=chart_points(borrowed_by_day),
            returned_points=chart_points(returned_by_day))

    uid = session["user_id"]
    loans = [enrich(x) for x in db.table("loans").select("*, books(title,author)").eq("user_id", uid).order("created_at", desc=True).execute().data or []]
    active = [x for x in loans if x["status"] == "Borrowed"]
    sync_reminders(uid, active)
    reservations = db.table("reservations").select("*, books(title)").eq("user_id", uid).in_("status", ["Pending", "Approved"]).order("pickup_date").execute().data or []
    notes = db.table("notifications").select("*").eq("user_id", uid).eq("is_read", False).order("created_at", desc=True).execute().data or []
    overdue = [x for x in active if x["is_overdue"]]
    due_soon = [x for x in active if not x["is_overdue"] and x["days_left"] <= REMIND_DAYS]
    book_care_reminders = db.table("item_care_reminders").select("title,message").eq("is_active", True).in_("item_type", ["Books", "Both"]).order("created_at").execute().data or []
    equipment_care_reminders = db.table("item_care_reminders").select("title,message").eq("is_active", True).in_("item_type", ["Laptops", "Both"]).order("created_at").execute().data or []
    return render_template("user_dashboard.html", active=active, reservations=reservations, notes=notes,
                            overdue=overdue, due_soon=due_soon, fines=sum(x["fine"] for x in overdue),
                            book_care_reminders=book_care_reminders, equipment_care_reminders=equipment_care_reminders)

          
# ---------- catalogue & reservations (members) ----------
@app.route("/books")
@require_login
def books():
    q = request.args.get("q", "").strip().lower()
    cat = request.args.get("category", "").strip()
    items = get_many("books", order="title")
    categories = sorted({b["category"] for b in items if b.get("category")})
    if q:
        items = [b for b in items if q in (b["title"] or "").lower() or q in (b["author"] or "").lower() or q in (b.get("isbn") or "")]
    if cat:
        items = [b for b in items if b.get("category") == cat]
    active_reservations = {}
    if session.get("role") in MEMBERS:
        rows = db.table("reservations").select("id,book_id,status").eq("user_id", session["user_id"]).in_("status", ["Pending", "Approved"]).execute().data or []
        active_reservations = {row["book_id"]: row for row in rows}
    return render_template("books.html", books=items, q=q, category=cat, categories=categories,
                           active_reservations=active_reservations)


@app.route("/reserve/<int:book_id>", methods=["GET", "POST"])
@require_login
@require_role(*MEMBERS)
def reserve(book_id):
    book = get_one("books", book_id)

    if not book or book["available_copies"] < 1:
        flash("This book is not currently available.", "warning")
        return redirect(url_for("books"))

    if request.method == "POST":
        pickup_raw = request.form.get("pickup_date", "")
        pickup_date = valid_date(pickup_raw)
        pickup = pickup_date.isoformat() if pickup_date else ""
        qty = strict_int(request.form.get("quantity"), 1, min(book.get("available_copies", 0), 1000))
        uid = session["user_id"]

        dup = db.table("reservations").select("id").eq(
            "user_id", uid
        ).eq("book_id", book_id).in_(
            "status", ["Pending", "Approved"]
        ).limit(1).execute().data

        if not pickup_date or not (local_now().date() <= pickup_date <= local_now().date() + timedelta(days=14)):
            flash("Choose a pickup date within the next 14 days.", "danger")

        elif qty is None:
            flash("Choose a valid quantity.", "danger")

        elif dup:
            flash("You already have an open reservation for this book.", "warning")

        elif active_count(uid) + qty > MAX_ACTIVE:
            flash(f"You can have at most {MAX_ACTIVE} books reserved or borrowed at a time.", "warning")

        else:
            db.table("reservations").insert({
                "user_id": uid,
                "book_id": book_id,
                "pickup_date": pickup,
                "quantity": qty,
                "status": "Pending"
            }).execute()

            request_info = after_hours_request_info(local_now().isoformat())
            if request_info["after_hours"]:
                flash("Request submitted after the 4:00 PM closing time. It is recorded now and can be approved starting tomorrow. Please wait for approval before collecting the book.", "info")
            else:
                flash("Reservation submitted. A librarian will review it.", "success")
            return redirect(url_for("dashboard"))

    care_reminders = db.table("item_care_reminders").select("title,message").eq("is_active", True).in_("item_type", ["Books", "Both"]).order("created_at").execute().data or []
    return render_template("reserve.html", book=book, care_reminders=care_reminders)


@app.route("/reservation/<int:rid>/cancel", methods=["POST"])
@require_login
@require_role(*MEMBERS)
def cancel_reservation(rid):
    r = get_one("reservations", rid)

    if not r or r["user_id"] != session["user_id"] or r["status"] not in ("Pending", "Approved"):
        flash("This reservation cannot be cancelled.", "warning")

    else:
        db.table("reservations").update({
            "status": "Cancelled"
        }).eq("id", rid).execute()

        flash("Reservation cancelled.", "success")

    return redirect(url_for("dashboard"))


@app.route("/history")
@require_login
@require_role(*MEMBERS)
def history():
    uid = session["user_id"]
    loans = [enrich(x) for x in db.table("loans").select("*, books(title,author)").eq("user_id", uid).order("created_at", desc=True).execute().data or []]
    reservations = db.table("reservations").select("*, books(title)").eq("user_id", uid).order("created_at", desc=True).execute().data or []
    book_care_reminders = db.table("item_care_reminders").select("title,message").eq("is_active", True).in_("item_type", ["Books", "Both"]).order("created_at").execute().data or []
    return render_template("history.html", loans=loans, reservations=reservations,
                           total_fines=sum(x["fine"] for x in loans), book_care_reminders=book_care_reminders)

@app.route("/notifications")
@require_login
@require_role(*MEMBERS)
def notifications():
    uid = session["user_id"]
    deleted = purge_old_notifications()
    if deleted and request.args.get("refreshed") != "1":
        return redirect(url_for("notifications", refreshed="1"))
    items = db.table("notifications").select("*").eq("user_id", uid).order("created_at", desc=True).limit(100).execute().data or []
    return render_template("notifications.html", items=items, retention_days=NOTIFICATION_RETENTION_DAYS)


# ---------- staff ----------
@app.route("/staff/books", methods=["GET", "POST"])
@require_login
@require_role(*STAFF)
def manage_books():
    if request.method == "POST":
        f = request.form
        total = strict_int(f.get("total_copies"), 1, 10)
        title = clean_text(f.get("title"), 200)
        author = clean_text(f.get("author"), 120)
        book_number = f.get("isbn", "").strip()
        category = f.get("category", "").strip()
        description = f.get("description", "").strip()
        valid_title = bool(title and re.fullmatch(r"[\w][\w .,:;()!?&/'\-]{0,199}", title, flags=re.UNICODE))
        valid_author = valid_person_name(author)
        valid_book_number = not book_number or bool(re.fullmatch(r"[0-9-]{1,30}", book_number))
        valid_category = not category or bool(re.fullmatch(r"[\w][\w &()/.'-]{0,99}", category, flags=re.UNICODE))
        valid_description = len(description) <= 2000 and not any(ord(char) < 32 and char not in "\t\n\r" for char in description)

        if total is None or not valid_title or not valid_author or not valid_book_number or not valid_category or not valid_description:
            flash("Check the book fields: use a valid title and author, digits/hyphens for the book number, and no more than 10 copies.", "danger")
        else:
            try:
                db.table("books").insert({
                    "isbn": book_number or None,
                    "title": title,
                    "author": author,
                    "category": category or None,
                    "description": description or None,
                    "total_copies": total,
                    "available_copies": total
                }).execute()
                flash("Book added.", "success")
            except Exception as e:
                print("Error adding book:", e)
                flash("Could not add the book. Check that the book number is not already in use.", "danger")

        return redirect(url_for("manage_books"))

    items = get_many("books", order="title")
    return render_template("manage_books.html", books=items)

@app.route("/staff/books/<int:book_id>/copies", methods=["POST"])
@require_login
@require_role(*STAFF)
def add_copies(book_id):
    b, n = get_one("books", book_id), strict_int(request.form.get("copies"), 1, 10)
    if not b or n is None or b.get("total_copies", 0) + n > 10:
        flash("Enter a whole number of copies. A book can have at most 10 copies in inventory.", "danger")
    else:
        db.table("books").update({"total_copies": b["total_copies"] + n,
                                  "available_copies": b["available_copies"] + n}).eq("id", book_id).execute()
        flash(f"Added {n} copies to '{b['title']}'.", "success")
    return redirect(url_for("manage_books"))

@app.route("/staff/books/<int:book_id>/remove-copies", methods=["POST"])
@require_login
@require_role(*STAFF)
def remove_copies(book_id):
    book = get_one("books", book_id)
    amount = strict_int(request.form.get("copies"), 1, 10)
    if not book or amount is None:
        flash("Choose a valid number of copies to remove.", "danger")
        return redirect(url_for("manage_books"))
    approved = db.table("reservations").select("quantity").eq("book_id", book_id).eq("status", "Approved").execute().data or []
    held = sum(row.get("quantity") or 0 for row in approved)
    removable = max(0, book.get("available_copies", 0) - held)
    if amount > removable:
        flash(f"Only {removable} unreserved available copies can be removed. Borrowed and approved copies are protected.", "warning")
    else:
        db.table("books").update({
            "total_copies": book["total_copies"] - amount,
            "available_copies": book["available_copies"] - amount,
        }).eq("id", book_id).execute()
        flash(f"Removed {amount} copies of '{book['title']}'.", "success")
    return redirect(url_for("manage_books"))

@app.route("/staff/reservations")
@require_login
@require_role(*STAFF)
def manage_reservations():
    items = db.table("reservations").select("*, books(title), users(full_name,school_id,role,department,course_year)").in_("status", ["Pending", "Approved"]).order("pickup_date").execute().data or []
    for item in items:
        item.update(after_hours_request_info(item.get("created_at")))
    active = [enrich(x) for x in db.table("loans").select("*, books(title), users(full_name,school_id,role,department,course_year)").eq("status", "Borrowed").order("due_date").execute().data or []]
    return render_template("manage_reservations.html", items=items, active=active)

@app.route("/staff/reservation/<int:rid>/<action>", methods=["POST"])
@require_login
@require_role(*STAFF)
def reservation_action(rid, action):
    r = get_one("reservations", rid)
    if not r or r["status"] != "Pending" or action not in ("approve", "reject"):
        flash("This reservation cannot be changed.", "warning")
    elif action == "approve" and after_hours_request_info(r.get("created_at"))["after_hours"] and not after_hours_request_info(r.get("created_at"))["approval_ready"]:
        flash("This after-hours request was submitted after 4:00 PM and cannot be approved until tomorrow.", "warning")
    elif action == "approve":
        b = get_one("books", r["book_id"])
        held = db.table("reservations").select("quantity").eq("book_id", r["book_id"]).eq("status", "Approved").execute().data or []
        free = (b["available_copies"] if b else 0) - sum(x["quantity"] for x in held)
        if free < r["quantity"]:
            flash(f"Only {max(free, 0)} copies are free after other approved reservations.", "danger")
        else:
            db.table("reservations").update({"status": "Approved"}).eq("id", rid).execute()
            notify(r["user_id"], "Reservation approved", f"'{b['title']}' is ready. Please visit the library on {r['pickup_date']}.")
            flash("Reservation approved.", "success")
    else:
        db.table("reservations").update({"status": "Rejected"}).eq("id", rid).execute()
        notify(r["user_id"], "Reservation rejected", "Your reservation was not approved.")
        flash("Reservation rejected.", "success")
    return redirect(request.referrer or url_for("manage_reservations"))

@app.route("/staff/issue/<int:rid>", methods=["POST"])
@require_login
@require_role(*STAFF)
def issue_book(rid):
    r = get_one("reservations", rid)
    if not r or r["status"] != "Approved":
        flash("Only approved reservations can be issued.", "warning")
        return redirect(url_for("manage_reservations"))
    b = get_one("books", r["book_id"])
    if not b or b["available_copies"] < r["quantity"]:
        flash("Not enough copies available.", "danger")
        return redirect(url_for("manage_reservations"))
    due = local_now().date() + timedelta(days=BORROW_DAYS)
    loan = db.table("loans").insert({
        "user_id": r["user_id"], "book_id": r["book_id"], "reservation_id": rid,
        "quantity": r["quantity"], "borrowed_date": local_now().date().isoformat(),
        "due_date": due.isoformat(), "status": "Borrowed"
    }).execute().data[0]
    db.table("books").update({"available_copies": b["available_copies"] - r["quantity"]}).eq("id", b["id"]).execute()
    db.table("reservations").update({"status": "Issued"}).eq("id", rid).execute()
    # The loan is now saved. Nothing below may undo it or turn it into an error page.
    try:
        notify(r["user_id"], "Book issued", f"'{b['title']}' is due on {due.isoformat()}. Please return it on time.", email=False)
    except Exception:
        app.logger.exception("Book loan #%s saved, but the in-app notification could not be stored.", loan["id"])
    borrower = get_one("users", r["user_id"]) or {}
    if send_book_loan_email(loan, b, borrower):
        flash(f"Book issued. A confirmation email was sent to {borrower.get('email')}.", "success")
    else:
        flash("Book issued, but the confirmation email could not be sent. The error was logged.", "warning")
    return redirect(url_for("loan_qr", loan_id=loan["id"]))

@app.route("/staff/return/<int:loan_id>", methods=["POST"])
@require_login
@require_role(*STAFF)
def return_book(loan_id):
    loan = get_one("loans", loan_id)
    if not loan or loan["status"] != "Borrowed":
        flash("This borrowing record is no longer active.", "warning")
    else:
        book = get_one("books", loan["book_id"])
        db.table("loans").update({"status": "Returned", "returned_date": local_now().date().isoformat()}).eq("id", loan_id).execute()
        db.table("books").update({"available_copies": book["available_copies"] + loan["quantity"]}).eq("id", book["id"]).execute()
        loan = enrich({**loan, "status": "Returned", "returned_date": local_now().date().isoformat()})
        extra = f" Late fine: {CURRENCY}{loan['fine']:.2f}." if loan["fine"] else ""
        notify(loan["user_id"], "Book returned", f"Your return of '{book['title']}' was recorded.{extra} Thank you.")
        flash("Return recorded." + extra, "success")
    return redirect(url_for("manage_reservations"))

@app.route("/staff/remind/<int:loan_id>", methods=["POST"])
@require_login
@require_role(*STAFF)
def send_reminder(loan_id):
    rows = db.table("loans").select("*, books(title)").eq("id", loan_id).limit(1).execute().data or []
    if not rows or rows[0]["status"] != "Borrowed":
        flash("This borrowing record is no longer active.", "warning")
    else:
        loan = enrich(rows[0])
        late = (
            f"overdue by {loan['late_days']} day(s)"
            if loan["is_overdue"]
            else f"due on {loan['due_date']}"
        )
        notify(
            loan["user_id"],
            "Return reminder",
            f"Reminder from the library: '{title_of(loan)}' is {late}."
        )
        flash("Reminder sent.", "success")

    return redirect(request.referrer or url_for("staff_reminders"))

@app.route("/staff/reminders")
@require_login
@require_role(*STAFF)
def staff_reminders():
    """Show due-soon and overdue book/equipment loans without PostgREST joins."""
    today = local_now().date()
    items = []

    book_rows = db.table("loans").select("*").eq("status", "Borrowed").order("due_date").execute().data or []
    equipment_rows = db.table("equipment_loans").select("*").eq("status", "Borrowed").order("due_date").execute().data or []

    user_ids = {row.get("user_id") for row in book_rows + equipment_rows if row.get("user_id") is not None}
    book_ids = {row.get("book_id") for row in book_rows if row.get("book_id") is not None}
    equipment_ids = {row.get("equipment_id") for row in equipment_rows if row.get("equipment_id") is not None}

    users_by_id = {}
    books_by_id = {}
    equipment_by_id = {}
    if user_ids:
        users = db.table("users").select("id,full_name,school_id,email").in_("id", list(user_ids)).execute().data or []
        users_by_id = {row["id"]: row for row in users}
    if book_ids:
        books = db.table("books").select("id,title").in_("id", list(book_ids)).execute().data or []
        books_by_id = {row["id"]: row for row in books}
    if equipment_ids:
        equipment = db.table("equipment").select("id,asset_tag,equipment_type,brand,model").in_("id", list(equipment_ids)).execute().data or []
        equipment_by_id = {row["id"]: row for row in equipment}

    for row in book_rows:
        try:
            due = date.fromisoformat(str(row.get("due_date", ""))[:10])
            loan = enrich(dict(row, books=books_by_id.get(row.get("book_id"), {})))
        except (KeyError, TypeError, ValueError):
            app.logger.warning("Skipping book reminder with invalid due date (loan id=%s)", row.get("id"))
            continue
        days_left = (due - today).days
        if days_left <= REMIND_DAYS:
            loan["users"] = users_by_id.get(row.get("user_id"), {})
            loan["reminder_kind"] = "book"
            loan["item_name"] = (loan.get("books") or {}).get("title") or "Book"
            items.append(loan)

    for row in equipment_rows:
        try:
            due = date.fromisoformat(str(row.get("due_date", ""))[:10])
        except (KeyError, TypeError, ValueError):
            app.logger.warning("Skipping equipment reminder with invalid due date (loan id=%s)", row.get("id"))
            continue
        days_left = (due - today).days
        if days_left <= REMIND_DAYS:
            equipment = equipment_by_id.get(row.get("equipment_id"), {})
            label = " ".join(
                str(equipment.get(key) or "")
                for key in ("brand", "model", "asset_tag")
            ).strip()
            item = dict(row)
            item["users"] = users_by_id.get(row.get("user_id"), {})
            item["reminder_kind"] = "equipment"
            item["item_name"] = label or equipment.get("equipment_type") or "Equipment"
            item["days_left"] = days_left
            item["is_overdue"] = days_left < 0
            item["late_days"] = max(-days_left, 0)
            items.append(item)

    items.sort(key=lambda item: item.get("due_date") or "")
    return render_template("staff_reminders.html", items=items)

@app.route("/staff/care-reminders", methods=["GET", "POST"])
@require_login
@require_role(*STAFF)
def care_reminders():
    if request.method == "POST":
        item_type = request.form.get("item_type", "")
        title = clean_text(request.form.get("title"), 120)
        message = (request.form.get("message") or "").strip()
        if item_type not in ("Books", "Laptops", "Both") or not title or not message or len(message) > 1000:
            flash("Enter a title and care instructions, and choose which items they apply to.", "danger")
        else:
            db.table("item_care_reminders").insert({"item_type": item_type, "title": title, "message": message, "is_active": True}).execute()
            flash("Care reminder saved. Members will see it when requesting an item.", "success")
        return redirect(url_for("care_reminders"))
    reminders = db.table("item_care_reminders").select("*").eq("is_active", True).order("created_at", desc=True).execute().data or []
    return render_template("care_reminders.html", reminders=reminders)

@app.route("/staff/verify")
@require_login
@require_role(*STAFF)
def verify():
    token = request.args.get("token", "").strip().upper()
    loan = None
    if token:
        if token.startswith("LIBRARY-EQUIP-"):
            equip_id = to_int(token.replace("LIBRARY-EQUIP-", ""), 0)
            rows = db.table("equipment_loans").select("*, equipment(asset_tag,equipment_type,brand,model), users(full_name,school_id,role)").eq("id", equip_id).limit(1).execute().data if equip_id else []
            loan = rows[0] if rows else None
            if loan:
                loan["is_overdue"] = loan.get("status") == "Borrowed" and loan.get("due_date", "") < local_now().date().isoformat()
        else:
            loan_id = to_int(token.replace("LIBRARY-LOAN-", ""), 0) if token.startswith("LIBRARY-LOAN-") else 0
            if loan_id:
                rows = db.table("loans").select("*, books(title,author), users(full_name,school_id,role)").eq("id", loan_id).limit(1).execute().data
                loan = enrich(rows[0]) if rows else None
        if not loan:
            flash("No loan matches that code.", "warning")
    return render_template("verify.html", token=token, loan=loan)

@app.route("/loan/<int:loan_id>/qr")
@require_login
def loan_qr(loan_id):
    loan = db.table("loans").select("*, books(title,author), users(full_name,school_id)").eq("id", loan_id).limit(1).execute().data
    if not loan:
        abort(404)
    loan = enrich(loan[0])
    if session["role"] not in STAFF and loan["user_id"] != session["user_id"]:
        abort(403)
    token = f"LIBRARY-LOAN-{loan['id']}"
    return render_template("qr.html", loan=loan, qr=qr_image(token), token=token)

@app.route("/staff/users")
@require_login
@require_role("Admin")
def manage_users():
    accounts = get_many("users", "id,username,full_name,email,school_id,role,department,course_year,is_active,created_at")
    visible_accounts = [
        account for account in accounts
        if (account.get("full_name") or "").strip().casefold() != "deleted user"
        and not ((account.get("role") or "").casefold() == "support" and not account.get("is_active", True))
    ]
    return render_template("manage_users.html", users=visible_accounts)

@app.route("/staff/users/create", methods=["GET", "POST"])
@require_login
@require_role("Admin")
def create_staff_user():
    if request.method == "POST":
        f = request.form
        first, middle, surname = (f.get(key, "").strip() for key in ("first_name", "middle_name", "surname"))
        full_name = " ".join(part for part in (first, middle, surname) if part)
        username, raw_email, password = f.get("username", ""), f.get("email", ""), f.get("password", "")
        email = raw_email.lower()
        strong_password = (10 <= len(password) <= 128 and not any(ch.isspace() for ch in password)
            and re.search(r"[A-Z]", password) and re.search(r"[a-z]", password)
            and re.search(r"[0-9]", password) and re.search(r"[^A-Za-z0-9\s]", password))
        valid_name = valid_person_name(first) and valid_person_name(surname) and (not middle or valid_person_name(middle))
        if (not strong_password or f.get("role") not in ("Admin", "Librarian")
                or any(ch.isspace() for ch in username) or any(ch.isspace() for ch in raw_email)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,29}", username)
                or not valid_name or not valid_email(email)):
            flash("Check the name, email, username, role, and password. Use 10+ characters with uppercase, lowercase, a number, and a special character.", "danger")
        else:
            try:
                db.table("users").insert({"full_name": full_name, "username": username, "email": email,
                    "school_id": "STAFF-" + username, "password_hash": generate_password_hash(password),
                    "role": f["role"], "is_active": True}).execute()
                app.logger.info("Admin created staff account with role %s and username %s.", f["role"], username)
                flash(f"{f['role']} account created successfully.", "success")
                return redirect(url_for("manage_users"))
            except Exception:
                app.logger.exception("Admin could not create staff account (role=%s, username=%s).", f.get("role"), username)
                flash("Could not create the account. The username or email may already exist, or the database may be unavailable.", "danger")
    return render_template("create_staff_user.html")

@app.route("/staff/users/<int:uid>/edit", methods=["GET", "POST"])
@require_login
@require_role("Admin")
def edit_user(uid):
    user = get_one("users", uid)
    if not user:
        abort(404)

    existing_course_year = (user.get("course_year") or "").strip()
    existing_course, separator, existing_year = existing_course_year.partition(" - ")
    if not separator:
        existing_course, existing_year = existing_course_year, ""

    if request.method == "POST":
        f = request.form
        department = f.get("department", "").strip()
        course = f.get("course", "").strip()
        year_level = f.get("year_level", "").strip()
        text_field_pattern = r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ .&()/,'-]{0,99}"
        year_level_pattern = r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9 .&()/,'-]{0,99}"
        if ((department and not re.fullmatch(text_field_pattern, department))
                or (course and not re.fullmatch(text_field_pattern, course))
                or (year_level and not re.fullmatch(year_level_pattern, year_level))):
            flash("Enter valid academic details. These fields may be left blank.", "danger")
            return render_template("edit_user.html", user=user, department=department,
                                   course=course, year_level=year_level)
        try:
            db.table("users").update({
                "department": department or None,
                "course_year": " - ".join(part for part in (course, year_level) if part) or None
            }).eq("id", uid).execute()
            flash("User academic details updated successfully.", "success")
            return redirect(url_for("manage_users"))
        except Exception:
            app.logger.exception("Could not update academic details for user %s", uid)
            flash("Could not update this account. Please check the Supabase users table fields.", "danger")
            return render_template("edit_user.html", user=user, department=department,
                                   course=course, year_level=year_level)

    return render_template("edit_user.html", user=user,
                           department=user.get("department") or "",
                           course=existing_course, year_level=existing_year)

@app.route("/staff/users/<int:uid>/delete", methods=["POST"])
@require_login
@require_role("Admin")
def delete_user(uid):
    # Account deletion is self-service only. Keep this route blocked for old links/forms.
    abort(403)


@app.route("/account/delete", methods=["POST"])
@require_login
def delete_my_account():
    """Anonymize the signed-in member while retaining all linked library records.

    The users row remains as a tombstone so foreign-key references in loans,
    reservations, equipment records, and support tickets remain valid.
    """
    uid = session.get("user_id")
    password = request.form.get("password", "")
    user = get_one("users", uid)
    if not user or not password or not check_password_hash(user.get("password_hash", ""), password):
        flash("Your current password was not correct. Your account was not changed.", "danger")
        return redirect(url_for("dashboard"))
    if user.get("role") == "Admin":
        active_admins = db.table("users").select("id").eq("role", "Admin").eq("is_active", True).execute().data or []
        if user.get("is_active", True) and len(active_admins) <= 1:
            flash("The last active administrator cannot delete their own account. Add another administrator first.", "danger")
            return redirect(url_for("dashboard"))

    marker = secrets.token_hex(8)
    replacement = {
        "full_name": "Deleted User",
        "username": f"deleted-{uid}-{marker}",
        "email": f"deleted-{uid}-{marker}@deleted.invalid",
        "school_id": f"DELETED-{uid}-{marker}",
        "department": None,
        "course_year": None,
        "password_hash": generate_password_hash(secrets.token_urlsafe(48)),
        "is_active": False,
    }
    try:
        db.table("users").update(replacement).eq("id", uid).execute()
    except Exception:
        app.logger.exception("Could not anonymize account %s", uid)
        flash("We could not delete your account. No changes were confirmed; please contact the library.", "danger")
        return redirect(url_for("dashboard"))

    session.clear()
    flash("Your account has been deleted. Your library activity records have been retained.", "success")
    return redirect(url_for("login"))


@app.route("/staff/users/<int:uid>/toggle", methods=["POST"])
@require_login
@require_role("Admin")
def toggle_user(uid):
    u = get_one("users", uid)
    if not u or uid == session["user_id"]:
        flash("You cannot change your own account or an account that does not exist.", "warning")
    elif u.get("role") == "Admin":
        if session.get("role") != "Admin":
            flash("Only another administrator can manage an administrator account.", "danger")
        else:
            active_admins = db.table("users").select("id").eq("role", "Admin").eq("is_active", True).execute().data or []
            if u.get("is_active", True) and len(active_admins) <= 2:
                flash("At least two active administrator accounts must remain. Create another administrator before disabling this one.", "danger")
            else:
                db.table("users").update({"is_active": not u.get("is_active", True)}).eq("id", uid).execute()
                flash("Administrator account updated.", "success")
    else:
        db.table("users").update({"is_active": not u.get("is_active", True)}).eq("id", uid).execute()
        flash("Account updated.", "success")
    return redirect(url_for("manage_users"))


@app.route("/staff/users/bulk-deactivate", methods=["POST"])
@require_login
@require_role("Admin")
def bulk_toggle_users():
    raw_ids = request.form.getlist("user_ids")
    user_ids = list(dict.fromkeys(int(value) for value in raw_ids if value.isdigit()))
    user_ids = [uid for uid in user_ids if uid != session.get("user_id")]
    if not user_ids:
        flash("Select at least one account to deactivate.", "warning")
        return redirect(url_for("manage_users"))

    selected = db.table("users").select("id,role,is_active").in_("id", user_ids).execute().data or []
    active_selected = [user for user in selected if user.get("is_active", True)]
    selected_admins = sum(user.get("role") == "Admin" for user in active_selected)
    if selected_admins:
        active_admins = db.table("users").select("id").eq("role", "Admin").eq("is_active", True).execute().data or []
        if len(active_admins) - selected_admins < 2:
            flash("At least two active administrator accounts must remain. Select fewer admins or create another administrator first.", "danger")
            return redirect(url_for("manage_users"))

    deactivated = 0
    for user in active_selected:
        db.table("users").update({"is_active": False}).eq("id", user["id"]).execute()
        deactivated += 1
    flash(f"{deactivated} account(s) deactivated.", "success")
    return redirect(url_for("manage_users"))




# ---------- equipment / laptop borrowing ----------
@app.route("/equipment")
@require_login
def equipment_catalog():
    q = request.args.get("q", "").strip().lower()
    kind = request.args.get("type", "").strip()
    items = get_many("equipment", order="asset_tag")
    active_equipment_requests = {}
    if session.get("role") in MEMBERS:
        rows = db.table("equipment_reservations").select("id,equipment_id,status").eq("user_id", session["user_id"]).in_("status", ["Pending", "Approved"]).execute().data or []
        active_equipment_requests = {row["equipment_id"]: row for row in rows}
    types = sorted({x.get("equipment_type") for x in items if x.get("equipment_type")})
    if q:
        items = [x for x in items if q in " ".join(str(x.get(k) or "") for k in ("asset_tag", "equipment_type", "brand", "model", "serial_number")).lower()]
    if kind:
        items = [x for x in items if x.get("equipment_type") == kind]
    return render_template("equipment.html", items=items, q=q, kind=kind, types=types,
                           active_equipment_requests=active_equipment_requests)

@app.route("/equipment/reserve/<int:eid>", methods=["GET", "POST"])
@require_login
@require_role(*MEMBERS)
def reserve_equipment(eid):
    item = get_one("equipment", eid)
    if not item or item.get("status") != "Available":
        flash("This equipment is not currently available.", "warning")
        return redirect(url_for("equipment_catalog"))

    if request.method == "POST":
        pickup = valid_date(request.form.get("pickup_date", ""))
        due = valid_date(request.form.get("requested_return_date", ""))
        valid_dates = bool(
            pickup and due
            and local_now().date() <= pickup <= local_now().date() + timedelta(days=14)
            and due == pickup + timedelta(days=BORROW_DAYS)
        )
        if valid_dates:
            pickup, due = pickup.isoformat(), due.isoformat()

        if not valid_dates:
            flash(f"Choose a pickup date within 14 days. The return date is fixed at {BORROW_DAYS} days after pickup.", "danger")
        else:
            try:
                existing = (
                    db.table("equipment_reservations")
                    .select("id")
                    .eq("equipment_id", eid)
                    .in_("status", ["Pending", "Approved"])
                    .limit(1)
                    .execute().data or []
                )
                borrowed = (
                    db.table("equipment_loans").select("id")
                    .eq("equipment_id", eid).eq("status", "Borrowed")
                    .limit(1).execute().data or []
                )

                if existing or borrowed:
                    flash("This equipment already has an active reservation or loan.", "warning")
                else:
                    db.table("equipment_reservations").insert({
                        "user_id": session["user_id"],
                        "equipment_id": eid,
                        "pickup_date": pickup,
                        "requested_return_date": due,
                        "status": "Pending"
                    }).execute()
                    after_hours = (local_now().hour, local_now().minute) >= (16, 0)
                    if after_hours:
                        message = f"Your request for {item['asset_tag']} was submitted after the 4:00 PM closing time. Staff can approve it starting tomorrow. Please wait for approval before collecting the equipment."
                        flash("Request submitted after the 4:00 PM closing time. It is recorded now and can be approved starting tomorrow.", "info")
                    else:
                        message = f"Your request for {item['asset_tag']} is waiting for staff approval."
                        flash("Equipment reservation submitted for approval.", "success")
                    notify(session["user_id"], "Equipment request submitted", message)
                    return redirect(url_for("equipment_catalog"))
            except Exception as e:
                print("Equipment request failed:", repr(e))
                flash("Could not save your request because of a database problem. Please tell the library staff.", "danger")

    care_reminders = db.table("item_care_reminders").select("title,message").eq("is_active", True).in_("item_type", ["Laptops", "Both"]).order("created_at").execute().data or []
    return render_template("reserve_equipment.html", item=item, care_reminders=care_reminders)

@app.route("/equipment/request/<int:rid>/cancel", methods=["POST"])
@require_login
@require_role(*MEMBERS)
def cancel_equipment_reservation(rid):
    rows = db.table("equipment_reservations").select("*").eq("id", rid).eq("user_id", session["user_id"]).limit(1).execute().data or []
    reservation = rows[0] if rows else None
    if not reservation or reservation.get("status") not in ("Pending", "Approved"):
        flash("This equipment request can no longer be cancelled.", "warning")
    else:
        db.table("equipment_reservations").update({"status": "Cancelled"}).eq("id", rid).execute()
        if reservation.get("status") == "Approved":
            db.table("equipment").update({"status": "Available"}).eq("id", reservation["equipment_id"]).eq("status", "Reserved").execute()
        flash("Equipment request cancelled.", "success")
    return redirect(url_for("equipment_history"))


@app.route("/equipment/history")
@require_login
@require_role(*MEMBERS)
def equipment_history():
    uid = session["user_id"]
    reservations = db.table("equipment_reservations").select("*, equipment(asset_tag,equipment_type,brand,model)").eq("user_id", uid).order("created_at", desc=True).execute().data or []
    loans = db.table("equipment_loans").select("*, equipment(asset_tag,equipment_type,brand,model)").eq("user_id", uid).order("created_at", desc=True).execute().data or []
    equipment_care_reminders = db.table("item_care_reminders").select("title,message").eq("is_active", True).in_("item_type", ["Laptops", "Both"]).order("created_at").execute().data or []
    return render_template("equipment_history.html", reservations=reservations, loans=loans, equipment_care_reminders=equipment_care_reminders)

@app.route("/staff/equipment", methods=["GET", "POST"])
@require_login
@require_role(*STAFF)
def manage_equipment():
    if request.method == "POST":
        f = request.form
        asset = f.get("asset_tag", "").strip().upper()
        kind, brand, model = (f.get(k, "").strip() for k in ("equipment_type", "brand", "model"))
        condition = f.get("condition", "Good")
        serial = f.get("serial_number", "").strip().upper()
        specs = f.get("specifications", "").strip()
        valid_asset = bool(re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,49}", asset))
        valid_text = lambda value, limit: bool(value and len(value) <= limit and re.fullmatch(r"[\w][\w .,&()/'+#-]*", value, flags=re.UNICODE))
        valid_serial = not serial or bool(re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,99}", serial))
        if (not valid_asset or kind not in ("Laptop", "Tablet", "Projector", "Other")
                or not valid_text(brand, 100) or not valid_text(model, 100)
                or not valid_serial or len(specs) > 2000
                or condition not in ("New", "Good", "Fair", "Needs Repair")):
            flash("Check the equipment fields: asset tags use letters, numbers, hyphens or underscores; brand/model allow ordinary text; serial numbers use letters/numbers/hyphens; notes are limited to 2,000 characters.", "danger")
        else:

            try:
                db.table("equipment").insert({
                    "asset_tag": asset,
                    "equipment_type": kind,
                    "brand": brand,
                    "model": model,
                    "serial_number": serial or None,
                    "specifications": specs or None,
                    "condition": condition,
                    "status": "Available"
                }).execute()

                flash("Equipment added to inventory.", "success")

            except Exception as e:
                print("Error adding equipment:", e)
                flash("Could not add equipment. Check that the asset tag or serial number is unique.", "danger")

            return redirect(url_for("manage_equipment"))

    items = get_many("equipment", order="asset_tag")
    return render_template("manage_equipment.html", items=items)

@app.route("/staff/equipment/<int:eid>/update", methods=["POST"])
@require_login
@require_role(*STAFF)
def update_equipment(eid):
    item = get_one("equipment", eid)
    status = request.form.get("status")
    condition = request.form.get("condition")
    if not item or status not in ("Available", "Maintenance", "Lost") or condition not in ("New", "Good", "Fair", "Needs Repair"):
        flash("Invalid equipment update.", "danger")
    elif item.get("status") in ("Borrowed", "Reserved"):
        db.table("equipment").update({"condition": condition}).eq("id", eid).execute()
        flash("Condition updated. Reserved or borrowed status is controlled by the loan workflow.", "success")
    else:
        db.table("equipment").update({"status": status, "condition": condition}).eq("id", eid).execute()
        flash("Equipment details updated.", "success")
    return redirect(url_for("manage_equipment"))

@app.route("/staff/equipment-requests")
@require_login
@require_role(*STAFF)
def manage_equipment_requests():
    requests = db.table("equipment_reservations").select("*, equipment(asset_tag,equipment_type,brand,model), users(full_name,school_id,email,role,department,course_year)").in_("status", ["Pending", "Approved"]).order("pickup_date").execute().data or []
    for item in requests:
        item.update(after_hours_request_info(item.get("created_at")))
    loans = db.table("equipment_loans").select("*, equipment(asset_tag,equipment_type,brand,model), users(full_name,school_id,email,role,department,course_year)").eq("status", "Borrowed").order("due_date").execute().data or []
    today = local_now().date().isoformat()
    for loan in loans:
        loan["is_overdue"] = loan["due_date"] < today
    return render_template("equipment_requests.html", requests=requests, loans=loans)

@app.route("/staff/equipment-request/<int:rid>/<action>", methods=["POST"])
@require_login
@require_role(*STAFF)
def equipment_request_action(rid, action):
    r = get_one("equipment_reservations", rid)
    if not r or r.get("status") != "Pending" or action not in ("approve", "reject"):
        flash("This equipment request cannot be changed.", "warning")
    elif action == "approve" and after_hours_request_info(r.get("created_at"))["after_hours"] and not after_hours_request_info(r.get("created_at"))["approval_ready"]:
        flash("This after-hours equipment request was submitted after 4:00 PM and cannot be approved until tomorrow.", "warning")
    elif action == "approve":
        item = get_one("equipment", r["equipment_id"])
        active = db.table("equipment_reservations").select("id").eq("equipment_id", r["equipment_id"]).eq("status", "Approved").execute().data or []
        if not item or item.get("status") != "Available" or active:
            flash("This equipment is no longer available.", "warning")
        else:
            db.table("equipment_reservations").update({"status": "Approved"}).eq("id", rid).execute()
            db.table("equipment").update({"status": "Reserved"}).eq("id", r["equipment_id"]).execute()
            notify(r["user_id"], "Equipment request approved", f"Your request for {item['asset_tag']} is approved. Pickup date: {r['pickup_date']}.")
            flash("Equipment request approved.", "success")
    else:
        db.table("equipment_reservations").update({"status": "Rejected"}).eq("id", rid).execute()
        notify(r["user_id"], "Equipment request rejected", "Your equipment request was not approved.")
        flash("Equipment request rejected.", "success")
    return redirect(url_for("manage_equipment_requests"))

@app.route("/staff/equipment-issue/<int:rid>", methods=["POST"])
@require_login
@require_role(*STAFF)
def issue_equipment(rid):
    r = get_one("equipment_reservations", rid)
    item = get_one("equipment", r["equipment_id"]) if r else None
    if not r or r.get("status") != "Approved" or not item or item.get("status") != "Reserved":
        flash("Only approved equipment requests can be issued.", "warning")
    else:
        borrowed_on = local_now().date()
        due = (borrowed_on + timedelta(days=BORROW_DAYS)).isoformat()
        loan = db.table("equipment_loans").insert({"user_id": r["user_id"], "equipment_id": item["id"],
            "reservation_id": rid, "borrowed_date": borrowed_on.isoformat(), "due_date": due,
            "status": "Borrowed", "condition_out": item.get("condition", "Good")}).execute().data[0]
        db.table("equipment_reservations").update({"status": "Issued"}).eq("id", rid).execute()
        db.table("equipment").update({"status": "Borrowed"}).eq("id", item["id"]).execute()
        # The loan is now saved. Nothing below may undo it or turn it into an error page.
        try:
            notify(r["user_id"], "Equipment issued", f"{item['asset_tag']} is checked out and due on {due}.", email=False)
        except Exception:
            app.logger.exception("Equipment loan #%s saved, but the in-app notification could not be stored.", loan["id"])
        borrower = get_one("users", r["user_id"]) or {}
        if send_equipment_loan_email(loan, item, borrower):
            flash(f"Equipment issued. A confirmation email was sent to {borrower.get('email')}.", "success")
        else:
            flash("Equipment issued, but the confirmation email could not be sent. The error was logged.", "warning")
        return redirect(url_for("equipment_loan_qr", loan_id=loan["id"]))
    return redirect(url_for("manage_equipment_requests"))

@app.route("/staff/equipment-return/<int:loan_id>", methods=["POST"])
@require_login
@require_role(*STAFF)
def return_equipment(loan_id):
    loan = get_one("equipment_loans", loan_id)
    condition = request.form.get("condition_in", "Good")
    if condition not in ("New", "Good", "Fair", "Needs Repair"):
        flash("Select a valid equipment condition.", "danger")
        return redirect(url_for("manage_equipment_requests"))
    if not loan or loan.get("status") != "Borrowed":
        flash("This equipment borrowing record is no longer active.", "warning")
    else:
        item = get_one("equipment", loan["equipment_id"])
        notes = request.form.get("return_notes", "").strip()
        new_status = "Maintenance" if condition == "Needs Repair" else "Available"
        db.table("equipment_loans").update({"status": "Returned", "returned_date": local_now().date().isoformat(),
            "condition_in": condition, "return_notes": notes or None}).eq("id", loan_id).execute()
        db.table("equipment").update({"status": new_status, "condition": condition}).eq("id", loan["equipment_id"]).execute()
        notify(loan["user_id"], "Equipment returned", f"The return of {item['asset_tag'] if item else 'your equipment'} has been recorded.")
        flash("Equipment return recorded. " + ("Item marked for maintenance." if new_status == "Maintenance" else "Item is available."), "success")
    return redirect(url_for("manage_equipment_requests"))

@app.route("/equipment-loan/<int:loan_id>/qr")
@require_login
def equipment_loan_qr(loan_id):
    rows = db.table("equipment_loans").select("*, equipment(asset_tag,equipment_type,brand,model), users(full_name,school_id)").eq("id", loan_id).limit(1).execute().data or []
    if not rows:
        abort(404)
    loan = rows[0]
    if session.get("role") not in STAFF and loan["user_id"] != session["user_id"]:
        abort(403)
    token = f"LIBRARY-EQUIP-{loan['id']}"
    return render_template("equipment_qr.html", loan=loan, qr=qr_image(token), token=token)

@app.route("/staff/equipment-remind/<int:loan_id>", methods=["POST"])
@require_login
@require_role(*STAFF)
def remind_equipment(loan_id):
    rows = db.table("equipment_loans").select("*, equipment(asset_tag)").eq("id", loan_id).limit(1).execute().data or []
    if rows and rows[0].get("status") == "Borrowed":
        loan = rows[0]
        notify(loan["user_id"], "Equipment return reminder", f"Please return {loan['equipment']['asset_tag']} by {loan['due_date']}.")
        flash("Equipment reminder sent.", "success")
    else:
        flash("No active equipment loan found.", "warning")
    return redirect(request.referrer or url_for("staff_reminders"))


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "0") == "1")















