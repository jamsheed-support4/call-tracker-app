from database import Base, engine
import models  # noqa: F401  (importing registers the tables)

print("Creating tables...")
Base.metadata.create_all(bind=engine)
print("Done. Tables created in call_tracker.")