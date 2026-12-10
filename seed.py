"""Usage: python seed.py   (creates the judges' test account if missing)"""
from app import create_app
from app.seed import seed_demo

app = create_app()
with app.app_context():
    email = app.config["DEMO_EMAIL"]
    created = seed_demo(email, app.config["DEMO_PASSWORD"])
    print(f"Test account {email}: {'created' if created else 'already exists'}")
