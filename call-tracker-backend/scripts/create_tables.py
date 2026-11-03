from app.db.session import Base, engine
from app import models  # noqa: F401  (importing registers the tables)

print("Creating tables...")
Base.metadata.create_all(bind=engine)
print("Done. Tables created in call_tracker.")