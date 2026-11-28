# TEAM 17: Travel Booking & Trip Planner

| Student Full Name | Registration Number |
|---|---|
| Ubaid Akbar | 24MDBCS551 |
| Syed Abbas Ali Shah | 24MDBCS596 |
| Muhammad Hussain | 24MDBCS636 |

**Project brief:** Users browse trips, submit booking requests and view their trip details.

## Features (minimum required + extras)

| Required feature | Where to find it |
|---|---|
| Trip catalogue | `/` — search, category filter, max-price filter, sorting, live seat counts |
| Booking form | `/trips/<id>/book` — contact details, live price summary, special requests |
| Passenger details | Same form — one block per traveler (name, age, gender, CNIC/passport), added automatically |
| Booking status | `/track` — reference + email lookup; status Pending → Confirmed / Rejected / Cancelled, admin message, customer self-cancel |
| Admin management | `/admin` — dashboard, trip CRUD (add/edit/hide/delete), booking review and status updates |

Extras: seat-capacity enforcement, CSRF protection, hashed admin password, server-side and client-side validation, masked passenger IDs on the public tracking page, responsive layout.

## Run it

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. The SQLite database (`travel.db`) is created and seeded with 8 sample trips on first run.

**Admin login:** `/admin/login` (credentials are shared with the team privately).
Set a real `SECRET_KEY` environment variable before any real deployment.

## Technology stack and justification

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3 + Flask | Small, readable framework; routing, sessions and Jinja2 templating cover everything needed without extra layers. |
| Database | SQLite (`sqlite3`) | Zero-setup, single file, fully relational (trips, bookings, passengers, admins) with foreign keys and constraints. Easy for markers to run. |
| Frontend | Server-rendered Jinja2 + vanilla CSS/JS | No build step; pages work without JavaScript. JS only enhances the booking form (dynamic passenger blocks, live total). |
| Security | Werkzeug password hashing, session cookies, CSRF tokens, parameterised SQL | Prevents the common web vulnerabilities for this scale. |

## Project structure

```
app.py            routes, validation, admin logic
database.py       schema, seed data, connection helper
templates/        public pages + templates/admin/
static/css/       style.css
static/js/        main.js, booking.js
```

## Database schema

- `trips` — title, destination, category, description, itinerary, duration, price, capacity, start date, visibility
- `bookings` — unique reference, trip, contact info, traveler count, total, status, admin note, timestamps
- `passengers` — belongs to a booking (name, age, gender, ID number)
- `admins` — username and hashed password

Seats are held by bookings in `Pending` or `Confirmed` status; rejecting or cancelling releases them.
