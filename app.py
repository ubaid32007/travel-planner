"""Travel Booking & Trip Planner - Flask application (TEAM 17)."""
import base64
import hashlib
import io
import hmac
import os
import re
import secrets
from datetime import datetime
from functools import wraps
from urllib.parse import quote, unquote

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash
from PIL import Image, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 40_000_000
MAX_UPLOAD_BYTES = 4 * 1024 * 1024  # Vercel rejects request bodies over ~4.5 MB

import database

BOOKING_STATUSES = ["Pending", "Confirmed", "Rejected", "Cancelled"]
ACTIVE_STATUSES = ("Pending", "Confirmed")  # statuses that hold seats
CATEGORIES = ["Mountains", "Adventure", "Nature", "Culture", "Beach", "Family"]
MAX_TRAVELERS = 10
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[0-9+\-\s()]{7,20}$")

THEMES = [
    ("#0f766e", "#14b8a6"), ("#9a3412", "#fb923c"), ("#166534", "#4ade80"),
    ("#6b21a8", "#c084fc"), ("#1e40af", "#60a5fa"), ("#0e7490", "#22d3ee"),
    ("#b45309", "#fbbf24"), ("#9f1239", "#fb7185"),
]


def _secret_key():
    """Session-signing key: SECRET_KEY if set; otherwise derived from the Turso token
    (a secret that only exists in the host's settings); otherwise a development default."""
    explicit = os.environ.get("SECRET_KEY")
    if explicit:
        return explicit
    token = os.environ.get("TURSO_AUTH_TOKEN")
    if token:
        return hmac.new(token.encode(), b"travel-planner-session-key", hashlib.sha256).hexdigest()
    return "dev-only-change-me"


def create_app(db_path=None):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = _secret_key()
    app.config["DB_PATH"] = db_path or database.DB_PATH
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    with database.connect(app.config["DB_PATH"]) as conn:
        database.init_db(conn)

    # ------------------------------------------------------------------ db
    def get_db():
        if "db" not in g:
            g.db = database.connect(app.config["DB_PATH"])
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    # --------------------------------------------------------------- helpers
    def seats_taken(trip_id):
        row = get_db().execute(
            "SELECT COALESCE(SUM(travelers), 0) AS n FROM bookings "
            "WHERE trip_id = ? AND status IN ('Pending', 'Confirmed')",
            (trip_id,),
        ).fetchone()
        return row["n"]

    def trip_with_seats(row):
        trip = dict(row)
        trip["seats_left"] = max(trip["capacity"] - seats_taken(trip["id"]), 0)
        c1, c2 = THEMES[trip["theme"] % len(THEMES)]
        trip["c1"], trip["c2"] = c1, c2
        return trip

    def new_reference():
        while True:
            ref = "TRP-" + secrets.token_hex(3).upper()
            if not get_db().execute(
                "SELECT 1 FROM bookings WHERE reference = ?", (ref,)
            ).fetchone():
                return ref

    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        return session["_csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def csrf_protect():
        if request.method == "POST":
            token = session.get("_csrf")
            if not token or token != request.form.get("_csrf"):
                abort(400, "Invalid or missing CSRF token. Please reload the page and try again.")

    @app.template_filter("money")
    def money(value):
        return f"PKR {value:,.0f}"

    @app.template_filter("photo")
    def photo(file, width=960):
        """Resized image URL for a Wikimedia Commons file name (standard thumbnail widths)."""
        if str(file).startswith(("https://", "/media/")):
            return str(file)  # an uploaded photo or a full image link entered by an admin is used as it is
        name = quote(str(file).replace(" ", "_"))
        return f"https://commons.wikimedia.org/wiki/Special:FilePath/{name}?width={int(width)}"

    @app.template_filter("photo_page")
    def photo_page(file):
        """The Commons page for a file, which shows its author and licence."""
        if str(file).startswith(("https://", "/media/")):
            return str(file)
        return "https://commons.wikimedia.org/wiki/File:" + quote(str(file).replace(" ", "_"))

    @app.template_filter("pretty_date")
    def pretty_date(value):
        try:
            return datetime.fromisoformat(str(value)[:19]).strftime("%d %b %Y")
        except ValueError:
            return value

    @app.template_filter("pretty_datetime")
    def pretty_datetime(value):
        try:
            return datetime.fromisoformat(str(value)[:19]).strftime("%d %b %Y, %H:%M")
        except ValueError:
            return value

    def hero_photo():
        """The home-page photo: the admin's choice, else the built-in Hunza photo."""
        row = get_db().execute("SELECT value FROM settings WHERE key = 'hero_image'").fetchone()
        if row and row["value"]:
            return {"file": row["value"], "place": "", "custom": True}
        return dict(database.PHOTOS[0], custom=False)

    @app.context_processor
    def inject_globals():
        return {
            "is_admin": bool(session.get("admin_id")),
            "BOOKING_STATUSES": BOOKING_STATUSES,
            "CATEGORIES": CATEGORIES,
            "THEMES": THEMES,
            "PHOTOS": database.PHOTOS,
            "HERO_PHOTO": hero_photo() if request.endpoint in ("index", "admin_home_photo") else database.PHOTOS[0],
        }

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("admin_id"):
                flash("Please sign in as admin to continue.", "error")
                return redirect(url_for("admin_login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    # ---------------------------------------------------------- public pages
    @app.route("/")
    def index():
        q = request.args.get("q", "").strip()
        category = request.args.get("category", "").strip()
        sort = request.args.get("sort", "date")
        max_price = request.args.get("max_price", "").strip()

        sql = "SELECT * FROM trips WHERE is_active = 1"
        params = []
        if q:
            sql += " AND (title LIKE ? OR destination LIKE ? OR description LIKE ?)"
            params += [f"%{q}%"] * 3
        if category in CATEGORIES:
            sql += " AND category = ?"
            params.append(category)
        if max_price.isdigit():
            sql += " AND price <= ?"
            params.append(int(max_price))
        order = {
            "price_asc": "price ASC",
            "price_desc": "price DESC",
            "duration": "duration_days ASC",
        }.get(sort, "start_date ASC")
        sql += f" ORDER BY {order}"

        trips = [trip_with_seats(r) for r in get_db().execute(sql, params).fetchall()]
        return render_template("index.html", trips=trips, q=q, category=category,
                               sort=sort, max_price=max_price)

    @app.route("/trips/<int:trip_id>")
    def trip_detail(trip_id):
        row = get_db().execute(
            "SELECT * FROM trips WHERE id = ? AND is_active = 1", (trip_id,)
        ).fetchone()
        if not row:
            abort(404)
        trip = trip_with_seats(row)
        days = [l.strip() for l in trip["itinerary"].splitlines() if l.strip()]
        return render_template("trip.html", trip=trip, itinerary=days)

    @app.route("/trips/<int:trip_id>/book", methods=["GET", "POST"])
    def book(trip_id):
        row = get_db().execute(
            "SELECT * FROM trips WHERE id = ? AND is_active = 1", (trip_id,)
        ).fetchone()
        if not row:
            abort(404)
        trip = trip_with_seats(row)
        form = {"travelers": request.args.get("travelers", "1")}
        passengers = [{"full_name": "", "age": "", "gender": "", "id_number": ""}]
        errors = []

        if request.method == "POST":
            f = request.form
            form = {
                "contact_name": f.get("contact_name", "").strip(),
                "email": f.get("email", "").strip(),
                "phone": f.get("phone", "").strip(),
                "travelers": f.get("travelers", "1").strip(),
                "special_requests": f.get("special_requests", "").strip(),
                "booking_type": f.get("booking_type", "Individual").strip(),
                "family_name": f.get("family_name", "").strip(),
            }
            if not form["contact_name"]:
                errors.append("Contact name is required.")
            if form["booking_type"] not in ("Individual", "Family"):
                form["booking_type"] = "Individual"
            if form["booking_type"] == "Family":
                if not form["family_name"]:
                    errors.append("Please enter the family name for a family booking.")
                elif len(form["family_name"]) > 80:
                    errors.append("Family name must be 80 characters or fewer.")
            else:
                form["family_name"] = ""
            if not EMAIL_RE.match(form["email"]):
                errors.append("Please enter a valid email address.")
            if not PHONE_RE.match(form["phone"]):
                errors.append("Please enter a valid phone number.")

            try:
                n = int(form["travelers"])
                if not 1 <= n <= MAX_TRAVELERS:
                    raise ValueError
            except ValueError:
                n = 1
                errors.append(f"Number of travelers must be between 1 and {MAX_TRAVELERS}.")

            names = f.getlist("p_name")
            ages = f.getlist("p_age")
            genders = f.getlist("p_gender")
            ids = f.getlist("p_id")
            passengers = []
            for i in range(max(len(names), 1)):
                passengers.append({
                    "full_name": (names[i] if i < len(names) else "").strip(),
                    "age": (ages[i] if i < len(ages) else "").strip(),
                    "gender": (genders[i] if i < len(genders) else "").strip(),
                    "id_number": (ids[i] if i < len(ids) else "").strip(),
                })
            if len(passengers) != n and not any("travelers" in e for e in errors):
                errors.append("Please provide details for every traveler.")

            for i, p in enumerate(passengers, start=1):
                label = f"Passenger {i}"
                if not p["full_name"]:
                    errors.append(f"{label}: full name is required.")
                if not (p["age"].isdigit() and 0 <= int(p["age"]) <= 120):
                    errors.append(f"{label}: enter a valid age.")
                if p["gender"] not in ("Male", "Female", "Other"):
                    errors.append(f"{label}: select a gender.")
                if len(p["id_number"]) < 5:
                    errors.append(f"{label}: CNIC / passport number is required.")

            if not errors and n > trip["seats_left"]:
                errors.append(
                    f"Only {trip['seats_left']} seat(s) left on this trip. Please reduce the number of travelers."
                )

            if not errors:
                db = get_db()
                ref = new_reference()
                total = trip["price"] * n
                try:
                    cur = db.execute(
                        """INSERT INTO bookings (reference, trip_id, contact_name, email,
                           phone, travelers, total_price, special_requests,
                           booking_type, family_name)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (ref, trip_id, form["contact_name"], form["email"].lower(),
                         form["phone"], n, total, form["special_requests"],
                         form["booking_type"], form["family_name"]),
                    )
                    db.executemany(
                        "INSERT INTO passengers (booking_id, full_name, age, gender, id_number) "
                        "VALUES (?,?,?,?,?)",
                        [(cur.lastrowid, p["full_name"], int(p["age"]), p["gender"], p["id_number"])
                         for p in passengers],
                    )
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
                return redirect(url_for("booking_success", reference=ref))

        return render_template("book.html", trip=trip, form=form,
                               passengers=passengers, errors=errors,
                               max_travelers=MAX_TRAVELERS)

    def load_booking(reference):
        db = get_db()
        b = db.execute(
            """SELECT b.*, t.title, t.destination, t.start_date, t.duration_days, t.image_file, t.theme
               FROM bookings b JOIN trips t ON t.id = b.trip_id
               WHERE b.reference = ?""",
            (reference.upper(),),
        ).fetchone()
        if not b:
            return None, []
        pax = db.execute(
            "SELECT * FROM passengers WHERE booking_id = ? ORDER BY id", (b["id"],)
        ).fetchall()
        b = dict(b)
        b["c1"], b["c2"] = THEMES[b["theme"] % len(THEMES)]
        return b, pax

    @app.route("/booking/<reference>/success")
    def booking_success(reference):
        b, pax = load_booking(reference)
        if not b:
            abort(404)
        return render_template("booking_success.html", b=b, pax=pax)

    @app.route("/track", methods=["GET", "POST"])
    def track():
        if request.method == "POST":
            ref = request.form.get("reference", "").strip().upper()
            email = request.form.get("email", "").strip().lower()
            b, pax = load_booking(ref) if ref else (None, [])
            if not b or b["email"] != email:
                flash("No booking matches that reference and email.", "error")
                return render_template("track.html", reference=ref, email=email)
            return render_template("booking_detail.html", b=b, pax=pax)
        return render_template("track.html", reference="", email="")

    @app.route("/booking/<reference>/cancel", methods=["POST"])
    def cancel_booking(reference):
        email = request.form.get("email", "").strip().lower()
        b, _ = load_booking(reference)
        if not b or b["email"] != email:
            abort(404)
        if b["status"] in ("Pending", "Confirmed"):
            db = get_db()
            db.execute(
                "UPDATE bookings SET status = 'Cancelled', updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?", (b["id"],))
            db.commit()
            flash("Your booking has been cancelled.", "success")
        b, pax = load_booking(reference)
        return render_template("booking_detail.html", b=b, pax=pax)

    # ----------------------------------------------------------------- admin
    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            row = get_db().execute(
                "SELECT * FROM admins WHERE username = ?", (username,)
            ).fetchone()
            if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
                session.clear()
                session["admin_id"] = row["id"]
                session["admin_name"] = row["username"]
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/admin") else url_for("admin_dashboard"))
            flash("Invalid username or password.", "error")
        return render_template("admin/login.html")

    @app.route("/admin/logout", methods=["POST"])
    def admin_logout():
        session.clear()
        flash("Signed out.", "success")
        return redirect(url_for("index"))

    @app.route("/admin")
    @admin_required
    def admin_dashboard():
        db = get_db()
        counts = {s: 0 for s in BOOKING_STATUSES}
        for r in db.execute("SELECT status, COUNT(*) n FROM bookings GROUP BY status"):
            counts[r["status"]] = r["n"]
        revenue = db.execute(
            "SELECT COALESCE(SUM(total_price), 0) FROM bookings WHERE status = 'Confirmed'"
        ).fetchone()[0]
        trips_total = db.execute("SELECT COUNT(*) FROM trips").fetchone()[0]
        recent = db.execute(
            """SELECT b.*, t.title FROM bookings b JOIN trips t ON t.id = b.trip_id
               ORDER BY b.created_at DESC, b.id DESC LIMIT 8"""
        ).fetchall()
        return render_template("admin/dashboard.html", counts=counts, revenue=revenue,
                               trips_total=trips_total, recent=recent)

    @app.route("/admin/home-photo", methods=["GET", "POST"])
    @admin_required
    def admin_home_photo():
        db = get_db()
        errors = []
        if request.method == "POST":
            action = request.form.get("action", "save")
            if action == "reset":
                db.execute("DELETE FROM settings WHERE key = 'hero_image'")
                drop_unused_photos(db)
                db.commit()
                flash("Home page photo reset to the default.", "success")
                return redirect(url_for("admin_home_photo"))
            value, b64 = request.form.get("image_file", "").strip(), None
            upload = request.files.get("photo_upload")
            if upload and upload.filename:
                b64, err = process_upload(upload)
                if err:
                    errors.append(err)
            else:
                value, err = clean_photo(value)
                if err:
                    errors.append(err)
                elif not value:
                    errors.append("Upload a photo or enter a photo link. To go back to the default, use Reset to default.")
            if not errors:
                if b64:
                    value = save_upload(db, b64)
                db.execute("INSERT INTO settings (key, value) VALUES ('hero_image', ?) "
                           "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (value,))
                drop_unused_photos(db)
                db.commit()
                flash("Home page photo updated.", "success")
                return redirect(url_for("admin_home_photo"))
        return render_template("admin/home_photo.html", errors=errors)

    @app.route("/admin/trips")
    @admin_required
    def admin_trips():
        rows = get_db().execute("SELECT * FROM trips ORDER BY id DESC").fetchall()
        return render_template("admin/trips.html", trips=[trip_with_seats(r) for r in rows])

    def clean_photo(value):
        """Accepts a Commons file name / file-page link, or any https image link. Returns (value, error)."""
        value = value.strip()
        if not value:
            return "", None
        if re.fullmatch(r"/media/\d+", value):
            return value, None
        m = re.match(r"^https?://commons\.wikimedia\.org/wiki/(?:File|Special:FilePath):(.+?)(?:\?.*)?$", value, re.I) \
            or re.match(r"^https?://commons\.wikimedia\.org/wiki/Special:FilePath/(.+?)(?:\?.*)?$", value, re.I)
        if m:
            value = unquote(m.group(1))
        if value.lower().startswith("http://"):
            return value, "The photo link must start with https://"
        if value.lower().startswith("https://"):
            if len(value) > 500 or re.search(r"[\s<>\"']", value):
                return value, "That photo link looks invalid. Paste the direct link to the image."
            return value, None
        value = re.sub(r"^(File|Image):", "", value, flags=re.I).strip()
        if not value or len(value) > 200 or re.search(r"[<>\"'/?#]", value):
            return value, "Enter a Wikimedia Commons file name or a full https:// image link."
        return value, None

    def process_upload(file):
        """Validate and shrink an uploaded picture. Returns (base64 jpeg, error)."""
        raw = file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw) > MAX_UPLOAD_BYTES:
            return None, "That photo is too large. Use one under 4 MB."
        try:
            img = Image.open(io.BytesIO(raw))
            if img.format not in ("JPEG", "PNG", "WEBP"):
                return None, "Upload a JPG, PNG or WebP photo."
            img = ImageOps.exif_transpose(img)
            img.thumbnail((1920, 1920))
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1])
                img = bg
            else:
                img = img.convert("RGB")
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
            return None, "That file could not be read as a photo. Try a JPG, PNG or WebP."
        return base64.b64encode(out.getvalue()).decode("ascii"), None

    def save_upload(db, b64):
        cur = db.execute("INSERT INTO photos (mime, data) VALUES ('image/jpeg', ?)", (b64,))
        return f"/media/{cur.lastrowid}"

    def drop_unused_photos(db):
        db.execute("DELETE FROM photos WHERE '/media/' || id NOT IN "
                   "(SELECT image_file FROM trips UNION SELECT value FROM settings)")

    @app.route("/media/<int:photo_id>")
    def media(photo_id):
        row = get_db().execute("SELECT mime, data FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if not row:
            abort(404)
        resp = app.response_class(base64.b64decode(row["data"]), mimetype=row["mime"])
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    @app.errorhandler(413)
    def too_large(_e):
        return render_template("error.html", code=413,
                               message="That upload is too large. Photos must be under 4 MB."), 413

    def read_trip_form():
        f = request.form
        data = {
            "title": f.get("title", "").strip(),
            "destination": f.get("destination", "").strip(),
            "category": f.get("category", "").strip(),
            "description": f.get("description", "").strip(),
            "itinerary": f.get("itinerary", "").strip(),
            "duration_days": f.get("duration_days", "").strip(),
            "price": f.get("price", "").strip(),
            "capacity": f.get("capacity", "").strip(),
            "start_date": f.get("start_date", "").strip(),
            "image_file": f.get("image_file", "").strip(),
            "theme": f.get("theme", "0").strip(),
            "is_active": 1 if f.get("is_active") else 0,
        }
        errors = []
        upload = request.files.get("photo_upload")
        data["_upload"] = None
        if upload and upload.filename:
            data["_upload"], upload_error = process_upload(upload)
            if upload_error:
                errors.append(upload_error)
        if f.get("remove_photo") and not data["_upload"]:
            data["image_file"] = ""
        data["image_file"], photo_error = clean_photo(data["image_file"])
        if photo_error:
            errors.append(photo_error)
        for key, label in (("title", "Title"), ("destination", "Destination"),
                           ("description", "Description")):
            if not data[key]:
                errors.append(f"{label} is required.")
        if data["category"] not in CATEGORIES:
            errors.append("Choose a valid category.")
        try:
            data["duration_days"] = int(data["duration_days"])
            assert data["duration_days"] > 0
        except (ValueError, AssertionError):
            errors.append("Duration must be a positive whole number.")
        try:
            data["price"] = float(data["price"])
            assert data["price"] >= 0
        except (ValueError, AssertionError):
            errors.append("Price must be zero or more.")
        try:
            data["capacity"] = int(data["capacity"])
            assert data["capacity"] > 0
        except (ValueError, AssertionError):
            errors.append("Capacity must be a positive whole number.")
        try:
            datetime.strptime(data["start_date"], "%Y-%m-%d")
        except ValueError:
            errors.append("Enter a valid start date.")
        try:
            data["theme"] = int(data["theme"]) % len(THEMES)
        except ValueError:
            data["theme"] = 0
        return data, errors

    @app.route("/admin/trips/new", methods=["GET", "POST"])
    @admin_required
    def admin_trip_new():
        data, errors = {"is_active": 1, "image_file": "", "theme": 0}, []
        if request.method == "POST":
            data, errors = read_trip_form()
            if not errors:
                db = get_db()
                b64 = data.pop("_upload", None)
                if b64:
                    data["image_file"] = save_upload(db, b64)
                db.execute(
                    """INSERT INTO trips (title, destination, category, description, itinerary,
                       duration_days, price, capacity, start_date, image_file, theme, is_active)
                       VALUES (:title,:destination,:category,:description,:itinerary,
                       :duration_days,:price,:capacity,:start_date,:image_file,:theme,:is_active)""",
                    data)
                drop_unused_photos(db)
                db.commit()
                flash("Trip created.", "success")
                return redirect(url_for("admin_trips"))
        return render_template("admin/trip_form.html", trip=data, errors=errors, mode="new")

    @app.route("/admin/trips/<int:trip_id>/edit", methods=["GET", "POST"])
    @admin_required
    def admin_trip_edit(trip_id):
        db = get_db()
        row = db.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not row:
            abort(404)
        data, errors = dict(row), []
        if request.method == "POST":
            data, errors = read_trip_form()
            data["id"] = trip_id
            if not errors:
                taken = seats_taken(trip_id)
                if data["capacity"] < taken:
                    errors.append(f"Capacity cannot be lower than the {taken} seats already booked.")
            if not errors:
                b64 = data.pop("_upload", None)
                if b64:
                    data["image_file"] = save_upload(db, b64)
                db.execute(
                    """UPDATE trips SET title=:title, destination=:destination, category=:category,
                       description=:description, itinerary=:itinerary, duration_days=:duration_days,
                       price=:price, capacity=:capacity, start_date=:start_date, image_file=:image_file,
                       theme=:theme, is_active=:is_active WHERE id=:id""",
                    data)
                drop_unused_photos(db)
                db.commit()
                flash("Trip updated.", "success")
                return redirect(url_for("admin_trips"))
        return render_template("admin/trip_form.html", trip=data, errors=errors, mode="edit")

    @app.route("/admin/trips/<int:trip_id>/toggle", methods=["POST"])
    @admin_required
    def admin_trip_toggle(trip_id):
        db = get_db()
        db.execute("UPDATE trips SET is_active = 1 - is_active WHERE id = ?", (trip_id,))
        db.commit()
        flash("Trip visibility updated.", "success")
        return redirect(url_for("admin_trips"))

    @app.route("/admin/trips/<int:trip_id>/delete", methods=["POST"])
    @admin_required
    def admin_trip_delete(trip_id):
        db = get_db()
        has = db.execute("SELECT COUNT(*) FROM bookings WHERE trip_id = ?", (trip_id,)).fetchone()[0]
        if has:
            flash("This trip has bookings, so it can't be deleted. Hide it instead.", "error")
        else:
            db.execute("DELETE FROM trips WHERE id = ?", (trip_id,))
            drop_unused_photos(db)
            db.commit()
            flash("Trip deleted.", "success")
        return redirect(url_for("admin_trips"))

    @app.route("/admin/bookings")
    @admin_required
    def admin_bookings():
        status = request.args.get("status", "")
        q = request.args.get("q", "").strip()
        sql = """SELECT b.*, t.title FROM bookings b JOIN trips t ON t.id = b.trip_id WHERE 1=1"""
        params = []
        if status in BOOKING_STATUSES:
            sql += " AND b.status = ?"
            params.append(status)
        if q:
            sql += " AND (b.reference LIKE ? OR b.contact_name LIKE ? OR b.email LIKE ?)"
            params += [f"%{q}%"] * 3
        sql += " ORDER BY b.created_at DESC, b.id DESC"
        rows = get_db().execute(sql, params).fetchall()
        return render_template("admin/bookings.html", bookings=rows, status=status, q=q)

    @app.route("/admin/bookings/<reference>", methods=["GET", "POST"])
    @admin_required
    def admin_booking(reference):
        b, pax = load_booking(reference)
        if not b:
            abort(404)
        if request.method == "POST":
            new_status = request.form.get("status", "")
            # Quick buttons in the list send no note field: keep the existing note.
            if "admin_note" in request.form:
                note = request.form.get("admin_note", "").strip()
            else:
                note = b["admin_note"]
            nxt = request.form.get("next", "")
            back = nxt if nxt.startswith("/admin") else url_for("admin_booking", reference=reference)
            if new_status not in BOOKING_STATUSES:
                flash("Invalid status.", "error")
            else:
                if new_status == "Confirmed" and b["status"] not in ACTIVE_STATUSES:
                    capacity = get_db().execute(
                        "SELECT capacity FROM trips WHERE id = ?", (b["trip_id"],)).fetchone()[0]
                    left = capacity - seats_taken(b["trip_id"])
                    if b["travelers"] > left:
                        flash(f"Not enough seats to re-confirm (only {left} left).", "error")
                        return redirect(back)
                db = get_db()
                db.execute(
                    "UPDATE bookings SET status = ?, admin_note = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?", (new_status, note, b["id"]))
                db.commit()
                flash(f"Booking {reference.upper()} marked as {new_status}.", "success")
            return redirect(back)
        return render_template("admin/booking_detail.html", b=b, pax=pax)

    # ---------------------------------------------------------------- errors
    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", code=404, message="We couldn't find that page."), 404

    @app.errorhandler(400)
    def bad_request(e):
        return render_template("error.html", code=400,
                               message=getattr(e, "description", "Bad request.")), 400

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", host="127.0.0.1", port=5000)
