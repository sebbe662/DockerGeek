import os
import sqlite3
from datetime import datetime, date
from functools import wraps

from flask import (
    Flask, render_template, request, redirect, url_for,
    session, jsonify, g, flash
)
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "oxelosund-kanotklubb-secret-2024")

DATABASE = os.environ.get("DATABASE_PATH", "data/bookings.db")


def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        os.makedirs(os.path.dirname(DATABASE), exist_ok=True)
        db = g._database = sqlite3.connect(DATABASE)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
    return db


@app.teardown_appcontext
def close_db(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            is_admin INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS canoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            color TEXT NOT NULL DEFAULT '#005B9A',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canoe_id INTEGER NOT NULL REFERENCES canoes(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            booking_date TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(canoe_id, booking_date)
        );
    """)
    # Seed admin user if no users exist
    count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        db.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, 1)",
            ("admin", generate_password_hash("admin"))
        )
        db.executemany(
            "INSERT INTO canoes (name, description, color) VALUES (?, ?, ?)",
            [
                ("Kanot 1", "Röd kanot för 2 personer", "#CC0000"),
                ("Kanot 2", "Gul kanot för 2 personer", "#F5C800"),
                ("Kanot 3", "Blå kanot för 2 personer", "#005B9A"),
            ]
        )
    db.commit()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if not session.get("is_admin"):
            return jsonify({"error": "Åtkomst nekad"}), 403
        return f(*args, **kwargs)
    return decorated


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("calendar"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("calendar"))
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["is_admin"] = bool(user["is_admin"])
            return redirect(url_for("calendar"))
        error = "Fel användarnamn eller lösenord."
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/calendar")
@login_required
def calendar():
    return render_template("calendar.html")


@app.route("/admin")
@login_required
def admin():
    if not session.get("is_admin"):
        return redirect(url_for("calendar"))
    db = get_db()
    canoes = [dict(r) for r in db.execute("SELECT * FROM canoes ORDER BY name").fetchall()]
    users = [dict(r) for r in db.execute(
        "SELECT id, username, is_admin, created_at FROM users ORDER BY username"
    ).fetchall()]
    return render_template("admin.html", canoes=canoes, users=users)


# ---------------------------------------------------------------------------
# API – bookings
# ---------------------------------------------------------------------------

@app.route("/api/bookings")
@login_required
def api_bookings():
    year = request.args.get("year", date.today().year, type=int)
    month = request.args.get("month", date.today().month, type=int)
    db = get_db()
    rows = db.execute("""
        SELECT b.id, b.booking_date, b.canoe_id,
               c.name AS canoe_name, c.color AS canoe_color,
               u.username
        FROM bookings b
        JOIN canoes c ON c.id = b.canoe_id
        JOIN users u ON u.id = b.user_id
        WHERE strftime('%Y', b.booking_date) = ?
          AND strftime('%m', b.booking_date) = ?
        ORDER BY b.booking_date, c.name
    """, (str(year), f"{month:02d}")).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/bookings", methods=["POST"])
@login_required
def api_create_booking():
    data = request.get_json(force=True)
    canoe_id = data.get("canoe_id")
    booking_date = data.get("date")
    if not canoe_id or not booking_date:
        return jsonify({"error": "canoe_id och date krävs"}), 400
    try:
        datetime.strptime(booking_date, "%Y-%m-%d")
    except ValueError:
        return jsonify({"error": "Ogiltigt datumformat"}), 400
    db = get_db()
    existing = db.execute(
        "SELECT id FROM bookings WHERE canoe_id = ? AND booking_date = ?",
        (canoe_id, booking_date)
    ).fetchone()
    if existing:
        return jsonify({"error": "Kanoten är redan bokad detta datum"}), 409
    db.execute(
        "INSERT INTO bookings (canoe_id, user_id, booking_date) VALUES (?, ?, ?)",
        (canoe_id, session["user_id"], booking_date)
    )
    db.commit()
    return jsonify({"ok": True}), 201


@app.route("/api/bookings/<int:booking_id>", methods=["DELETE"])
@login_required
def api_delete_booking(booking_id):
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not booking:
        return jsonify({"error": "Bokning hittades inte"}), 404
    if booking["user_id"] != session["user_id"] and not session.get("is_admin"):
        return jsonify({"error": "Åtkomst nekad"}), 403
    db.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# API – canoes
# ---------------------------------------------------------------------------

@app.route("/api/canoes")
@login_required
def api_canoes():
    db = get_db()
    rows = db.execute("SELECT * FROM canoes ORDER BY name").fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/canoes", methods=["POST"])
@admin_required
def api_create_canoe():
    data = request.get_json(force=True)
    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip()
    color = (data.get("color") or "#005B9A").strip()
    if not name:
        return jsonify({"error": "Namn krävs"}), 400
    db = get_db()
    cur = db.execute(
        "INSERT INTO canoes (name, description, color) VALUES (?, ?, ?)",
        (name, description, color)
    )
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@app.route("/api/canoes/<int:canoe_id>", methods=["DELETE"])
@admin_required
def api_delete_canoe(canoe_id):
    db = get_db()
    if not db.execute("SELECT id FROM canoes WHERE id = ?", (canoe_id,)).fetchone():
        return jsonify({"error": "Kanot hittades inte"}), 404
    db.execute("DELETE FROM canoes WHERE id = ?", (canoe_id,))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# API – users
# ---------------------------------------------------------------------------

@app.route("/api/users", methods=["POST"])
@admin_required
def api_create_user():
    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    is_admin = bool(data.get("is_admin", False))
    if not username or not password:
        return jsonify({"error": "Användarnamn och lösenord krävs"}), 400
    db = get_db()
    try:
        cur = db.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)",
            (username, generate_password_hash(password), int(is_admin))
        )
        db.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "Användarnamnet finns redan"}), 409
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@app.route("/api/users/<int:user_id>", methods=["DELETE"])
@admin_required
def api_delete_user(user_id):
    if user_id == session["user_id"]:
        return jsonify({"error": "Du kan inte ta bort dig själv"}), 400
    db = get_db()
    if not db.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone():
        return jsonify({"error": "Användare hittades inte"}), 404
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.commit()
    return jsonify({"ok": True})


if __name__ == "__main__":
    with app.app_context():
        init_db()
    app.run(host="0.0.0.0", port=5000, debug=False)
