from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
import logging
import os
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# MySQL connection to your existing backend DB
MYSQL_URL = os.getenv("MYSQL_URL")

mysql_engine = create_engine(
    MYSQL_URL,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    echo=False
)

MySQLSession = sessionmaker(bind=mysql_engine)


def get_mysql_db():
    db = MySQLSession()
    try:
        yield db
    finally:
        db.close()


def test_mysql_connection():
    try:
        with mysql_engine.connect() as conn:
            result = conn.execute(text("SELECT 1"))
            logger.info("MySQL connection successful!")
            return True
    except Exception as e:
        logger.error(f"MySQL connection failed: {e}")
        return False


if __name__ == "__main__":
    test_mysql_connection()