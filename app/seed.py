"""Create the judges' test account with sample lists (safe to run repeatedly)."""
from werkzeug.security import generate_password_hash

from .db import IntegrityError, get_db

SAMPLE = {
    "Groceries": [
        ("Milk", True),
        ("Bread", True),
        ("Tomatoes and onions", False),
        ("Rice (5 kg)", False),
    ],
    "Work": [
        ("Send weekly update", True),
        ("Review pull request", False),
        ("Book meeting room for Friday", False),
    ],
    "Weekend": [
        ("Call grandma", False),
        ("Wash the car", False),
    ],
}


def seed_demo(email, password):
    """Returns True if the account was created, False if it already existed."""
    email = email.strip().lower()
    db = get_db()
    if db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        return False
    try:
        user_id = db.execute(
            "INSERT INTO users (email, password_hash) VALUES (?, ?) RETURNING id",
            (email, generate_password_hash(password)),
        ).fetchone()["id"]
    except IntegrityError:
        # Another server worker created it first (they all seed at start-up).
        db.rollback()
        return False
    for list_name, items in SAMPLE.items():
        list_id = db.execute(
            "INSERT INTO lists (user_id, name) VALUES (?, ?) RETURNING id",
            (user_id, list_name),
        ).fetchone()["id"]
        for text, done in items:
            db.execute(
                "INSERT INTO items (list_id, text, done, done_at) "
                "VALUES (?, ?, ?, CASE WHEN ? = 1 THEN CURRENT_TIMESTAMP END)",
                (list_id, text, int(done), int(done)),
            )
    db.commit()
    return True
