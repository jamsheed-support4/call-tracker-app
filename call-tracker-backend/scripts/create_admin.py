import sys
from app.db.session import SessionLocal
from app import models
from app.core.security import hash_password

def main():
    print("=== Create Admin User ===")
    name = input("Name: ").strip()
    email = input("Email: ").strip().lower()
    password = input("Password: ").strip()

    if not (name and email and password):
        print("All fields are required.")
        sys.exit(1)

    db = SessionLocal()
    try:
        existing = db.query(models.User).filter(models.User.email == email).first()
        if existing:
            print(f"A user with email {email} already exists.")
            sys.exit(1)

        admin = models.User(
            name=name,
            email=email,
            password_hash=hash_password(password),
            role="admin",
            is_active=True,
        )
        db.add(admin)
        db.commit()
        print(f"\n✅ Admin created: {name} <{email}>")
    finally:
        db.close()

if __name__ == "__main__":
    main()