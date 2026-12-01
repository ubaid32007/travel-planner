"""Database layer: SQLite connection helpers, schema and seed data."""
import os
import re
import sqlite3
from datetime import date, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Vercel's filesystem is read-only except /tmp, so the local fallback goes there.
# Real persistence on Vercel comes from Turso (TURSO_DATABASE_URL / TURSO_AUTH_TOKEN).
_DEFAULT_DB = "/tmp/travel.db" if os.environ.get("VERCEL") else os.path.join(BASE_DIR, "travel.db")
DB_PATH = os.environ.get("TRIPPLANNER_DB", _DEFAULT_DB)

# Destination photos, hosted by Wikimedia Commons (free-licensed). Each entry names the
# Commons file; its file page lists the author and licence and is linked from the site.
# "credit" is filled in only where the author/licence were checked on the file page.
PHOTOS = [
    {"title": "Hunza Valley Escape", "place": "Hunza Valley",
     "file": "Hunza Valley, view from Eagle's Nest.jpg", "credit": ""},
    {"title": "Skardu & Deosai Adventure", "place": "Deosai Plains",
     "file": "Deosai Plains - Bara Pani.jpg", "credit": ""},
    {"title": "Swat & Kalam Weekend", "place": "Mahodand Lake, Kalam",
     "file": "Mahodand Lake Kalam.jpg", "credit": ""},
    {"title": "Lahore Heritage Walk", "place": "Badshahi Mosque, Lahore",
     "file": "Badshahi Mosque Lahore 2014.JPG", "credit": ""},
    {"title": "Fairy Meadows & Nanga Parbat", "place": "Nanga Parbat from Fairy Meadows",
     "file": "Nanga Parbat (Fairy Meadows).jpg", "credit": ""},
    {"title": "Neelum Valley Retreat", "place": "Neelum Valley",
     "file": "Azad Kashmir - Neelum Valley.jpg", "credit": ""},
    {"title": "Karachi Coast & Cuisine", "place": "Clifton Beach, Karachi",
     "file": "Clifton Beach Karachi.JPG", "credit": ""},
    {"title": "Kaghan & Naran Family Tour", "place": "Lake Saif ul Malook",
     "file": "The Lake Saif Ul Malook.jpg", "credit": "Osama Syed, CC BY-SA 4.0"},
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    destination TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    itinerary TEXT NOT NULL DEFAULT '',
    duration_days INTEGER NOT NULL CHECK (duration_days > 0),
    price REAL NOT NULL CHECK (price >= 0),
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    start_date TEXT NOT NULL,
    emoji TEXT NOT NULL DEFAULT '🧭',
    theme INTEGER NOT NULL DEFAULT 0,
    image_file TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    trip_id INTEGER NOT NULL REFERENCES trips(id),
    contact_name TEXT NOT NULL,
    email TEXT NOT NULL,
    phone TEXT NOT NULL,
    travelers INTEGER NOT NULL CHECK (travelers > 0),
    booking_type TEXT NOT NULL DEFAULT 'Individual',
    family_name TEXT NOT NULL DEFAULT '',
    total_price REAL NOT NULL,
    special_requests TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'Pending',
    admin_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS passengers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    full_name TEXT NOT NULL,
    age INTEGER NOT NULL,
    gender TEXT NOT NULL,
    id_number TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mime TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY
);

CREATE INDEX IF NOT EXISTS idx_bookings_trip ON bookings(trip_id);
CREATE INDEX IF NOT EXISTS idx_bookings_status ON bookings(status);
CREATE INDEX IF NOT EXISTS idx_passengers_booking ON passengers(booking_id);
"""


class Row:
    """Minimal sqlite3.Row look-alike: access by column name or position, and dict(row)."""
    __slots__ = ("_names", "_values")

    def __init__(self, names, values):
        self._names = names
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return self._values[self._names.index(key)]
            except ValueError:
                raise IndexError(f"No item with that key: {key}") from None
        return self._values[key]

    def keys(self):
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def __repr__(self):
        return f"Row({dict(zip(self._names, self._values))})"


class _Cursor:
    def __init__(self, cur):
        self._cur = cur

    @property
    def lastrowid(self):
        return getattr(self._cur, "lastrowid", None)

    @property
    def rowcount(self):
        return getattr(self._cur, "rowcount", -1)

    def _names(self):
        return [d[0] for d in (self._cur.description or [])]

    def fetchone(self):
        row = self._cur.fetchone()
        return None if row is None else Row(self._names(), row)

    def fetchall(self):
        names = self._names()
        return [Row(names, r) for r in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class LibsqlConnection:
    """Wraps a libsql (Turso) connection so it behaves like the sqlite3 one used by app.py."""

    def __init__(self, raw):
        self._raw = raw

    @staticmethod
    def _bind(sql, params):
        """sqlite3 accepts a dict for :name placeholders; turn that into ? placeholders in order."""
        if isinstance(params, dict):
            names = []
            def repl(m):
                names.append(m.group(1))
                return "?"
            sql = re.sub(r"(?<![:\w]):([A-Za-z_]\w*)", repl, sql)
            return sql, tuple(params[n] for n in names)
        return sql, tuple(params)

    def execute(self, sql, params=()):
        sql, params = self._bind(sql, params)
        return _Cursor(self._raw.execute(sql, params))

    def executemany(self, sql, seq):
        return _Cursor(self._raw.executemany(sql, [tuple(p) for p in seq]))

    def executescript(self, script):
        try:
            self._raw.executescript(script)
        except Exception:
            # Some remote connections only take one statement at a time.
            for stmt in script.split(";"):
                if stmt.strip():
                    self._raw.execute(stmt)

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def _turso_settings():
    url = os.environ.get("TURSO_DATABASE_URL")
    if not url:
        return None
    return url, os.environ.get("TURSO_AUTH_TOKEN", "")


def connect(path=None):
    # An explicit custom path (e.g. tests) always means plain local SQLite.
    turso = _turso_settings() if path in (None, DB_PATH) else None
    if turso:
        import libsql  # imported lazily so local runs don't need it
        url, token = turso
        conn = LibsqlConnection(libsql.connect(url, auth_token=token))
    else:
        conn = sqlite3.connect(path or DB_PATH)
        conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
    except Exception:
        pass
    return conn


def _seed_trips(conn):
    today = date.today()

    def d(days):
        return (today + timedelta(days=days)).isoformat()

    trips = [
        ("Hunza Valley Escape", "Hunza, Gilgit-Baltistan", "Mountains",
         "Wake up to snow-capped peaks, apricot orchards and the turquoise waters of Attabad Lake. A classic northern Pakistan getaway with comfortable stays and local guides.",
         "Day 1: Islamabad to Chilas via the Karakoram Highway\nDay 2: Chilas to Karimabad, Baltit Fort visit\nDay 3: Attabad Lake, Passu Cones, Hussaini Suspension Bridge\nDay 4: Khunjerab Pass day trip\nDay 5: Rakaposhi viewpoint and return journey\nDay 6: Arrive Islamabad",
         6, 38000, 20, d(21), "🏔️", 0),
        ("Skardu & Deosai Adventure", "Skardu, Gilgit-Baltistan", "Adventure",
         "Cross the Deosai Plains, sip tea beside Shangrila Resort and stand in the cold desert of Katpana. Built for photographers and trekkers.",
         "Day 1: Fly Islamabad to Skardu\nDay 2: Shangrila Lake and Kachura Lakes\nDay 3: Deosai National Park, Sheosar Lake\nDay 4: Katpana Desert and Manthokha Waterfall\nDay 5: Fly back to Islamabad",
         5, 52000, 16, d(35), "🏕️", 1),
        ("Swat & Kalam Weekend", "Swat, Khyber Pakhtunkhwa", "Nature",
         "A short, scenic break through the Switzerland of the East: lush forests, Mahodand Lake and warm Pashtun hospitality.",
         "Day 1: Islamabad to Mingora, Fizagat Park\nDay 2: Kalam, Ushu Forest, Mahodand Lake\nDay 3: Malam Jabba and return",
         3, 21000, 25, d(14), "🌲", 2),
        ("Lahore Heritage Walk", "Lahore, Punjab", "Culture",
         "Mughal gardens, the Walled City and an unforgettable food street dinner. Perfect for history lovers and first-time visitors.",
         "Day 1: Badshahi Mosque, Lahore Fort, Walled City food tour\nDay 2: Shalimar Gardens, Wagah Border ceremony, Liberty Market",
         2, 14000, 30, d(10), "🕌", 3),
        ("Fairy Meadows & Nanga Parbat", "Diamer, Gilgit-Baltistan", "Adventure",
         "Jeep up the Raikot track, hike to a meadow below the Killer Mountain and camp under a sky full of stars.",
         "Day 1: Islamabad to Raikot Bridge\nDay 2: Jeep ride and hike to Fairy Meadows\nDay 3: Beyal Camp trek\nDay 4: Descent and drive back",
         4, 33000, 14, d(45), "⛺", 4),
        ("Neelum Valley Retreat", "Neelum, Azad Kashmir", "Nature",
         "River-side stays, emerald water and pine-covered slopes in Azad Kashmir. A relaxed route for families.",
         "Day 1: Muzaffarabad to Keran\nDay 2: Sharda and Arang Kel (chair lift)\nDay 3: Taobat and Kutton\nDay 4: Return to Islamabad",
         4, 29000, 18, d(28), "🏞️", 5),
        ("Karachi Coast & Cuisine", "Karachi, Sindh", "Beach",
         "Sea breezes at Clifton, a boat ride to Manora, and a biryani-to-bun-kebab tasting trail across the city.",
         "Day 1: Mohatta Palace, Clifton Beach, Burns Road food walk\nDay 2: Manora Island boat trip, Port Grand evening\nDay 3: Hawke's Bay and departure",
         3, 19500, 22, d(18), "🏖️", 6),
        ("Kaghan & Naran Family Tour", "Naran, Khyber Pakhtunkhwa", "Family",
         "Saif-ul-Malook, Babusar Top and cool alpine evenings, with comfortable hotels and a flexible pace for all ages.",
         "Day 1: Islamabad to Naran via Balakot\nDay 2: Lake Saif-ul-Malook and Lalazar\nDay 3: Babusar Top day trip\nDay 4: Return journey",
         4, 26500, 24, d(30), "🚐", 7),
    ]
    conn.executemany(
        """INSERT INTO trips (title, destination, category, description, itinerary,
           duration_days, price, capacity, start_date, emoji, theme)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        trips,
    )


def _claim(conn, key):
    """Try to insert a marker row. True only for the single caller that inserted it."""
    cur = conn.execute("INSERT OR IGNORE INTO meta (key) VALUES (?)", (key,))
    return cur.rowcount == 1


def _migrate(conn):
    """Add columns introduced after the first release to databases that already exist."""
    for table, name, ddl in (
        ("bookings", "booking_type", "ALTER TABLE bookings ADD COLUMN booking_type TEXT NOT NULL DEFAULT 'Individual'"),
        ("bookings", "family_name", "ALTER TABLE bookings ADD COLUMN family_name TEXT NOT NULL DEFAULT ''"),
        ("trips", "image_file", "ALTER TABLE trips ADD COLUMN image_file TEXT NOT NULL DEFAULT ''"),
    ):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if name not in cols:
            try:
                conn.execute(ddl)
            except Exception:
                # Another instance may have added it a moment ago; re-check before giving up.
                again = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                if name not in again:
                    raise


def _sync_admin_password(conn):
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        return  # not configured: leave the stored password exactly as it is
    row = conn.execute("SELECT password_hash FROM admins WHERE username = ?", ("admin",)).fetchone()
    if row is None:
        conn.execute("INSERT INTO admins (username, password_hash) VALUES (?, ?)",
                     ("admin", generate_password_hash(password)))
    elif not check_password_hash(row["password_hash"], password):
        conn.execute("UPDATE admins SET password_hash = ? WHERE username = ?",
                     (generate_password_hash(password), "admin"))


def init_db(conn=None, seed=True):
    own = conn is None
    conn = conn or connect()
    conn.executescript(SCHEMA)
    _migrate(conn)
    if seed:
        # On serverless hosts several instances can start at the same moment. Each one
        # tries to claim a marker row; the primary key lets exactly one of them win,
        # so the sample data is only ever seeded once.
        if _claim(conn, "seeded"):
            if conn.execute("SELECT COUNT(*) FROM trips").fetchone()[0] == 0:
                _seed_trips(conn)
            conn.execute(
                "INSERT OR IGNORE INTO admins (username, password_hash) VALUES (?, ?)",
                ("admin", generate_password_hash(os.environ.get("ADMIN_PASSWORD") or "admin123")),
            )
        # If ADMIN_PASSWORD is set (e.g. in Vercel's Environment Variables), the admin
        # account always uses it: changing the variable changes the password on next start.
        _sync_admin_password(conn)
        # One-time cleanup of sample trips that an earlier, racy start-up inserted twice.
        # Never touches a trip that already has bookings.
        if _claim(conn, "dedupe_v1"):
            conn.execute(
                """DELETE FROM trips
                   WHERE id NOT IN (SELECT MIN(id) FROM trips GROUP BY title, destination, start_date)
                     AND id NOT IN (SELECT trip_id FROM bookings)"""
            )
        # One-time: remove trips saved with column names as values by the old Turso binding bug.
        if _claim(conn, "badbind_v1"):
            conn.execute(
                """DELETE FROM trips WHERE title = 'title' AND destination = 'destination'
                     AND id NOT IN (SELECT trip_id FROM bookings)"""
            )
        # One-time: give the sample trips their destination photos. Only fills trips that
        # have no image yet, so a photo set later by an admin is never overwritten.
        if _claim(conn, "photos_v1"):
            for p in PHOTOS:
                conn.execute(
                    "UPDATE trips SET image_file = ? WHERE title = ? AND image_file = ''",
                    (p["file"], p["title"]),
                )
    conn.commit()
    if own:
        conn.close()


if __name__ == "__main__":
    init_db()
    print(f"Database ready at {DB_PATH}")
