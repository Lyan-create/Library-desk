import os, io, base64, hmac, secrets
from datetime import date, timedelta
from functools import wraps
import qrcode
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash
from supabase import create_client

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "change-this-secret")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",  # set COOKIE_SECURE=1 when using HTTPS
)
URL, KEY = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_ROLE_KEY")
if not URL or not KEY:
    raise RuntimeError("Add SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY to .env")
db = create_client(URL, KEY)

BORROW_DAYS = int(os.getenv("DEFAULT_BORROW_DAYS", "14"))
FINE_PER_DAY = float(os.getenv("FINE_PER_DAY", "5"))        # per book, per late day
CURRENCY = os.getenv("CURRENCY_SYMBOL", "₱")
MAX_ACTIVE = int(os.getenv("MAX_ACTIVE_BOOKS", "5"))         # pending + approved reservations + borrowed loans
REMIND_DAYS = 3
STAFF = ("Admin", "Librarian")
MEMBERS = ("Student", "Faculty")


# ---------- helpers ----------
def get_one(table, rid):
    data = db.table(table).select("*").eq("id", rid).limit(1).execute().data or []
    return data[0] if data else None

def get_many(table, columns="*", order="id", desc=False):
    return db.table(table).select(columns).order(order, desc=desc).execute().data or []

def to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default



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



def notify(uid, title, message):
    db.table("notifications").insert({
        "user_id": uid, "title": title, "message": message, "is_read": False
    }).execute()

def qr_image(text):
    image = qrcode.make(text)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()

def enrich(loan):
    """Add days_left, lateness and fine to a loan row (calculated, not stored)."""
    today = date.today()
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
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not hmac.compare_digest(sent, session.get("_csrf", "")):
            abort(400)

@app.context_processor
def inject_globals():
    return {"today": date.today().isoformat(), "borrow_days": BORROW_DAYS, "fine_per_day": FINE_PER_DAY,
            "currency": CURRENCY, "max_active": MAX_ACTIVE, "staff_roles": STAFF, "member_roles": MEMBERS,
            "max_pickup": (date.today() + timedelta(days=14)).isoformat()}

@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(500)
def http_error(e):
    msgs = {
        400: "That request could not be verified. Go back, refresh the page, and try again.",
        403: "You do not have access to this page.",
        404: "We could not find that page.",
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
<style>body{{font-family:Arial,sans-serif;background:#f4f5f7;color:#222;display:grid;place-items:center;min-height:90vh;margin:0}}main{{background:white;padding:32px;border-radius:14px;max-width:520px;box-shadow:0 8px 30px #0001}}a{{color:#315b45}}</style></head>
<body><main><h1>Error {escape(code)}</h1><p>{escape(message)}</p><p><a href=\"/\">Return to Library Desk</a></p></main></body></html>"""
        return page, code, {"Content-Type": "text/html; charset=utf-8"}


# ---------- auth ----------
@app.route("/")
def home():
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        name, school_id = f.get("full_name", "").strip(), f.get("school_id", "").strip()
        username, email = f.get("username", "").strip(), f.get("email", "").strip().lower()
        password, role = f.get("password", ""), f.get("role", "")
        if not all([name, school_id, username, email, password]) or role not in MEMBERS or "@" not in email:
            flash("Complete all fields with a valid email and role.", "danger")
        elif len(password) < 8:
            flash("Password must be at least 8 characters.", "danger")
        elif password != f.get("confirm", ""):
            flash("Passwords do not match.", "danger")
        else:
            try:
                department = f.get("department", "").strip()
                course_year = f.get("course_year", "").strip()
                if not department or not course_year:
                    raise ValueError("Department and course/year are required.")
                db.table("users").insert({
                    "full_name": name, "school_id": school_id, "username": username,
                    "email": email, "password_hash": generate_password_hash(password),
                    "role": role, "department": department, "course_year": course_year,
                    "is_active": True
                }).execute()
                flash("Account created. You can now log in.", "success")
                return redirect(url_for("login"))
            except Exception:
                flash("Registration failed. Your username, email, or school ID may already be registered.", "danger")
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        identity = request.form.get("identity", "").strip()
        found = db.table("users").select("*").eq("username", identity).limit(1).execute().data or []
        if not found:
            found = db.table("users").select("*").eq("email", identity.lower()).limit(1).execute().data or []

        user = found[0] if found else None
        if user and user.get("is_active", True) and check_password_hash(
            user["password_hash"], request.form.get("password", "")
        ):
            session.clear()
            session.update(
                user_id=user["id"],
                username=user["username"],
                full_name=user.get("full_name") or user["username"],
                role=user["role"],
                department=user.get("department") or "",
                course_year=user.get("course_year") or ""
            )
            return redirect(url_for("dashboard"))

        flash("Incorrect username/email or password, or the account is inactive.", "danger")

    return render_template("login.html")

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
        books = get_many("books", order="title")
        loans = db.table("loans").select("status,due_date").execute().data or []
        today = date.today().isoformat()
        pending_all = db.table("reservations").select("*, books(title), users(full_name,school_id)").eq("status", "Pending").order("created_at", desc=True).execute().data or []
        approved = db.table("reservations").select("id").eq("status", "Approved").execute().data or []
        equipment_items = db.table("equipment").select("id,status").execute().data or []
        eq_cols = "*, equipment(asset_tag,equipment_type,brand,model), users(full_name,school_id,role)"
        equipment_requests = db.table("equipment_reservations").select(eq_cols).eq("status", "Pending").order("pickup_date").execute().data or []
        equipment_loans = db.table("equipment_loans").select(eq_cols).eq("status", "Borrowed").order("due_date").execute().data or []
        overdue_equipment = [dict(x, late_days=(date.today() - date.fromisoformat(x["due_date"])).days) for x in equipment_loans if x["due_date"] < today]
        stats = {
            "titles": len(books),
            "available": sum(b["available_copies"] for b in books),
            "borrowed": sum(x["status"] == "Borrowed" for x in loans),
            "pending": len(pending_all),
            "ready": len(approved),
            "overdue": sum(x["status"] == "Borrowed" and x["due_date"] < today for x in loans),
            "equipment_total": len(equipment_items),
            "equipment_available": sum(x["status"] == "Available" for x in equipment_items),
            "equipment_borrowed": sum(x["status"] == "Borrowed" for x in equipment_items),
            "equipment_pending": len(equipment_requests),
            "equipment_overdue": len(overdue_equipment),
            "equipment_reserved": sum(x["status"] == "Reserved" for x in equipment_items),
            "copies_total": sum(b["total_copies"] for b in books),
        }
        return render_template("staff_dashboard.html", stats=stats, reservations=pending_all[:8],
                               equipment_requests=equipment_requests[:8], overdue_equipment=overdue_equipment[:8])

    uid = session["user_id"]
    loans = [enrich(x) for x in db.table("loans").select("*, books(title,author)").eq("user_id", uid).order("created_at", desc=True).execute().data or []]
    active = [x for x in loans if x["status"] == "Borrowed"]
    sync_reminders(uid, active)
    reservations = db.table("reservations").select("*, books(title)").eq("user_id", uid).in_("status", ["Pending", "Approved"]).order("pickup_date").execute().data or []
    notes = db.table("notifications").select("*").eq("user_id", uid).eq("is_read", False).order("created_at", desc=True).execute().data or []
    overdue = [x for x in active if x["is_overdue"]]
    due_soon = [x for x in active if not x["is_overdue"] and x["days_left"] <= REMIND_DAYS]
    return render_template("user_dashboard.html", active=active, reservations=reservations, notes=notes,
                            overdue=overdue, due_soon=due_soon, fines=sum(x["fine"] for x in overdue))

          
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
        pickup = request.form.get("pickup_date", "")
        qty = to_int(request.form.get("quantity"), 1)
        uid = session["user_id"]

        dup = db.table("reservations").select("id").eq(
            "user_id", uid
        ).eq("book_id", book_id).in_(
            "status", ["Pending", "Approved"]
        ).limit(1).execute().data

        if not (date.today().isoformat() <= pickup <=
                (date.today() + timedelta(days=14)).isoformat()):
            flash("Choose a pickup date within the next 14 days.", "danger")

        elif qty < 1 or qty > book["available_copies"]:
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

            flash("Reservation submitted. A librarian will review it.", "success")
            return redirect(url_for("dashboard"))

    return render_template("reserve.html", book=book)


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
    return render_template("history.html", loans=loans, reservations=reservations,
                           total_fines=sum(x["fine"] for x in loans))

@app.route("/notifications")
@require_login
@require_role(*MEMBERS)
def notifications():
    uid = session["user_id"]
    items = db.table("notifications").select("*").eq("user_id", uid).order("created_at", desc=True).limit(100).execute().data or []
    db.table("notifications").update({"is_read": True}).eq("user_id", uid).execute()
    return render_template("notifications.html", items=items)


# ---------- staff ----------
@app.route("/staff/books", methods=["GET", "POST"])
@require_login
@require_role(*STAFF)
def manage_books():
    if request.method == "POST":
        f = request.form
        total = to_int(f.get("total_copies"), 1)

        if total < 1 or not f.get("title", "").strip() or not f.get("author", "").strip():
            flash("Title, author, and at least 1 copy are required.", "danger")
        else:
            try:
                db.table("books").insert({
                    "isbn": f.get("isbn", "").strip() or None,
                    "title": f.get("title", "").strip(),
                    "author": f.get("author", "").strip(),
                    "category": f.get("category", "").strip(),
                    "description": f.get("description", "").strip(),
                    "total_copies": total,
                    "available_copies": total
                }).execute()
                flash("Book added.", "success")
            except Exception as e:
                print("Error adding book:", e)
                flash("Could not add the book. Check that the ISBN is not already in use.", "danger")

        return redirect(url_for("manage_books"))

    items = get_many("books", order="title")
    return render_template("manage_books.html", books=items)

@app.route("/staff/books/<int:book_id>/copies", methods=["POST"])
@require_login
@require_role(*STAFF)
def add_copies(book_id):
    b, n = get_one("books", book_id), to_int(request.form.get("copies"), 0)
    if not b or n < 1:
        flash("Enter a number of copies greater than 0.", "danger")
    else:
        db.table("books").update({"total_copies": b["total_copies"] + n,
                                  "available_copies": b["available_copies"] + n}).eq("id", book_id).execute()
        flash(f"Added {n} copies to '{b['title']}'.", "success")
    return redirect(url_for("manage_books"))

@app.route("/staff/reservations")
@require_login
@require_role(*STAFF)
def manage_reservations():
    items = db.table("reservations").select("*, books(title), users(full_name,school_id,role,department,course_year)").in_("status", ["Pending", "Approved"]).order("pickup_date").execute().data or []
    active = [enrich(x) for x in db.table("loans").select("*, books(title), users(full_name,school_id,role,department,course_year)").eq("status", "Borrowed").order("due_date").execute().data or []]
    return render_template("manage_reservations.html", items=items, active=active)

@app.route("/staff/reservation/<int:rid>/<action>", methods=["POST"])
@require_login
@require_role(*STAFF)
def reservation_action(rid, action):
    r = get_one("reservations", rid)
    if not r or r["status"] != "Pending" or action not in ("approve", "reject"):
        flash("This reservation cannot be changed.", "warning")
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
    due = date.today() + timedelta(days=BORROW_DAYS)
    loan = db.table("loans").insert({
        "user_id": r["user_id"], "book_id": r["book_id"], "reservation_id": rid,
        "quantity": r["quantity"], "borrowed_date": date.today().isoformat(),
        "due_date": due.isoformat(), "status": "Borrowed"
    }).execute().data[0]
    db.table("books").update({"available_copies": b["available_copies"] - r["quantity"]}).eq("id", b["id"]).execute()
    db.table("reservations").update({"status": "Issued"}).eq("id", rid).execute()
    notify(r["user_id"], "Book issued", f"'{b['title']}' is due on {due.isoformat()}. Please return it on time.")
    return redirect(url_for("loan_qr", loan_id=loan["id"]))

@app.route("/staff/return/<int:loan_id>", methods=["POST"])
@require_login
@require_role(*STAFF)
def return_book(loan_id):
    loan = get_one("loans", loan_id)
    if not loan or loan["status"] != "Borrowed":
        flash("Loan is not active.", "warning")
    else:
        book = get_one("books", loan["book_id"])
        db.table("loans").update({"status": "Returned", "returned_date": date.today().isoformat()}).eq("id", loan_id).execute()
        db.table("books").update({"available_copies": book["available_copies"] + loan["quantity"]}).eq("id", book["id"]).execute()
        loan = enrich({**loan, "status": "Returned", "returned_date": date.today().isoformat()})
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
        flash("Loan is not active.", "warning")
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
    active = db.table("loans").select("*, books(title), users(full_name,school_id,email)").eq("status", "Borrowed").order("due_date").execute().data or []
    items = [enrich(x) for x in active]
    return render_template("staff_reminders.html", items=[x for x in items if x["days_left"] <= REMIND_DAYS])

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
                loan["is_overdue"] = loan.get("status") == "Borrowed" and loan.get("due_date", "") < date.today().isoformat()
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

@app.route("/staff/users", methods=["GET", "POST"])
@require_login
@require_role("Admin")
def manage_users():
    if request.method == "POST":
        f = request.form
        if len(f.get("password", "")) < 8 or f.get("role") not in STAFF or not f.get("username", "").strip():
            flash("Use a username, a password of at least 8 characters, and a valid staff role.", "danger")
        else:
            try:
                db.table("users").insert({
                    "full_name": f.get("full_name", "").strip(), "username": f.get("username", "").strip(),
                    "email": f.get("email", "").strip().lower(), "school_id": "STAFF",
                    "password_hash": generate_password_hash(f["password"]),
                    "role": f["role"], "is_active": True
                }).execute()
                flash("Staff account created.", "success")
            except Exception:
                flash("Could not create the account. Username or email may already exist.", "danger")
        return redirect(url_for("manage_users"))
    return render_template("manage_users.html", users=get_many("users", "id,username,full_name,email,role,is_active"))

@app.route("/staff/users/<int:uid>/toggle", methods=["POST"])
@require_login
@require_role("Admin")
def toggle_user(uid):
    u = get_one("users", uid)
    if not u or uid == session["user_id"]:
        flash("You cannot change that account.", "warning")
    else:
        db.table("users").update({"is_active": not u.get("is_active", True)}).eq("id", uid).execute()
        flash("Account updated.", "success")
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
        pickup = request.form.get("pickup_date", "")
        due = request.form.get("requested_return_date", "")
        today = date.today().isoformat()
        max_day = (date.today() + timedelta(days=14)).isoformat()

        valid_dates = False
        try:
            valid_dates = (
                today <= pickup <= max_day
                and pickup <= due
                and date.fromisoformat(due) <= date.fromisoformat(pickup) + timedelta(days=14)
            )
        except ValueError:
            valid_dates = False

        if not valid_dates:
            flash("Choose a pickup date within 14 days and a return date within 14 days after pickup.", "danger")
        else:
            try:
                existing = (
                    db.table("equipment_reservations")
                    .select("id")
                    .eq("equipment_id", eid)
                    .in_("status", ["Pending", "Approved", "Issued"])
                    .limit(1)
                    .execute().data or []
                )

                if existing:
                    flash("This equipment already has an active reservation or loan.", "warning")
                else:
                    db.table("equipment_reservations").insert({
                        "user_id": session["user_id"],
                        "equipment_id": eid,
                        "pickup_date": pickup,
                        "requested_return_date": due,
                        "status": "Pending"
                    }).execute()
                    notify(
                        session["user_id"],
                        "Equipment request submitted",
                        f"Your request for {item['asset_tag']} is waiting for staff approval."
                    )
                    flash("Equipment reservation submitted for approval.", "success")
                    return redirect(url_for("equipment_catalog"))
            except Exception as e:
                print("Equipment request failed:", repr(e))
                flash("Could not save your request because of a database problem. Please tell the library staff.", "danger")

    return render_template("reserve_equipment.html", item=item)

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
    return render_template("equipment_history.html", reservations=reservations, loans=loans)

@app.route("/staff/equipment", methods=["GET", "POST"])
@require_login
@require_role(*STAFF)
def manage_equipment():
    if request.method == "POST":
        f = request.form
        asset = f.get("asset_tag", "").strip().upper()
        kind, brand, model = (f.get(k, "").strip() for k in ("equipment_type", "brand", "model"))
        if not all((asset, kind, brand, model)):
            flash("Asset tag, equipment type, brand, and model are required.", "danger")
        else:

            try:
                db.table("equipment").insert({
                    "asset_tag": asset,
                    "equipment_type": kind,
                    "brand": brand,
                    "model": model,
                    "serial_number": f.get("serial_number", "").strip() or None,
                    "specifications": f.get("specifications", "").strip() or None,
                    "condition": f.get("condition", "Good"),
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
    loans = db.table("equipment_loans").select("*, equipment(asset_tag,equipment_type,brand,model), users(full_name,school_id,email,role,department,course_year)").eq("status", "Borrowed").order("due_date").execute().data or []
    today = date.today().isoformat()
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
        due = r["requested_return_date"]
        loan = db.table("equipment_loans").insert({"user_id": r["user_id"], "equipment_id": item["id"],
            "reservation_id": rid, "borrowed_date": date.today().isoformat(), "due_date": due,
            "status": "Borrowed", "condition_out": item.get("condition", "Good")}).execute().data[0]
        db.table("equipment_reservations").update({"status": "Issued"}).eq("id", rid).execute()
        db.table("equipment").update({"status": "Borrowed"}).eq("id", item["id"]).execute()
        notify(r["user_id"], "Equipment issued", f"{item['asset_tag']} is checked out and due on {due}.")
        flash("Equipment issued. Record the QR code for verification.", "success")
        return redirect(url_for("equipment_loan_qr", loan_id=loan["id"]))
    return redirect(url_for("manage_equipment_requests"))

@app.route("/staff/equipment-return/<int:loan_id>", methods=["POST"])
@require_login
@require_role(*STAFF)
def return_equipment(loan_id):
    loan = get_one("equipment_loans", loan_id)
    condition = request.form.get("condition_in", "Good")
    if condition not in ("New", "Good", "Fair", "Needs Repair"):
        condition = "Needs Repair"
    if not loan or loan.get("status") != "Borrowed":
        flash("Equipment loan is not active.", "warning")
    else:
        item = get_one("equipment", loan["equipment_id"])
        notes = request.form.get("return_notes", "").strip()
        new_status = "Maintenance" if condition == "Needs Repair" else "Available"
        db.table("equipment_loans").update({"status": "Returned", "returned_date": date.today().isoformat(),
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
    return redirect(url_for("manage_equipment_requests"))


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "0") == "1")















