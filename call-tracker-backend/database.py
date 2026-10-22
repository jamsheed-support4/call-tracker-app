from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()

# The engine is the actual connection to PostgreSQL.
engine = create_engine(settings.database_url)

# A session is one "conversation" with the database for a single request.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Base is what our table classes will inherit from (next file).
Base = declarative_base()


# FastAPI calls this to hand each request a database session, then close it.
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()