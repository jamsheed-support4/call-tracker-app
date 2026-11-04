import sys
from app.db.session import SessionLocal
from app import models
from app.core.security import hash_password
from app.services.auth_service import PASSWORD_TOO_LONG, password_too_long
from app.services.user_email import email_taken, normalize_email

def main():
    print("=== Create Admin User ===")
    name = input("Name: ").strip()
    email = normalize_email(input("Email: ").strip())
    password = input("Password: ").strip()

    if not (name and email and password):
        print("All fields are required.")
        sys.exit(1)
    if password_too_long(password):
        print(PASSWORD_TOO_LONG)
        sys.exit(1)

    db = SessionLocal()
    try:
        if email_taken(db, email):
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