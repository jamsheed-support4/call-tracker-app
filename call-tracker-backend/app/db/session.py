from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from app.core.config import settings


# The engine is the actual connection to PostgreSQL.
engine = create_engine(settings.database_url)

# A session is one "conversation" with the database for a single request.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Base is what our table classes will inherit from (next file).
Base = declarative_base()
