"""Database schema and engine (SQLite by default, any SQLAlchemy URL supported)."""

from datetime import datetime, timezone

from sqlalchemy import (
    Column, DateTime, Integer, MetaData, String, Table, Text, create_engine, event,
)
from sqlalchemy.engine import Engine

metadata = MetaData()


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


jobs = Table(
    "jobs", metadata,
    Column("id", String(36), primary_key=True),
    Column("owner_id", String(64), nullable=False, index=True),
    Column("customer_id", String(64)),
    Column("status", String(16), nullable=False, index=True),
    Column("stage", String(32), nullable=False),
    Column("reference_height_cm", Integer, nullable=False),
    Column("video_path", Text),
    Column("result_json", Text),
    Column("error", Text),
    Column("charged", Integer, nullable=False, default=0),
    Column("created_at", DateTime, nullable=False, default=utcnow),
    Column("updated_at", DateTime, nullable=False, default=utcnow, onupdate=utcnow),
)

purchases = Table(
    "purchases", metadata,
    Column("transaction_id", String(64), primary_key=True),
    Column("customer_id", String(64), nullable=False, index=True),
    Column("subscription_id", String(64)),
    Column("status", String(32), nullable=False),
    Column("scans_granted", Integer, nullable=False, default=0),
    Column("created_at", DateTime, nullable=False, default=utcnow),
)

subscriptions = Table(
    "subscriptions", metadata,
    Column("subscription_id", String(64), primary_key=True),
    Column("customer_id", String(64), nullable=False, index=True),
    Column("status", String(32), nullable=False),
    Column("paddle_updated_at", String(40)),
    Column("updated_at", DateTime, nullable=False, default=utcnow, onupdate=utcnow),
)

credits = Table(
    "credits", metadata,
    Column("customer_id", String(64), primary_key=True),
    Column("balance", Integer, nullable=False, default=0),
)

webhook_events = Table(
    "webhook_events", metadata,
    Column("event_id", String(64), primary_key=True),
    Column("event_type", String(64), nullable=False),
    Column("received_at", DateTime, nullable=False, default=utcnow),
)

# --- Auth (phone OTP) ---
users = Table(
    "users", metadata,
    Column("id", String(32), primary_key=True),
    Column("phone", String(20), nullable=False, unique=True, index=True),
    Column("name", String(120), default=""),
    Column("email", String(200), default=""),
    Column("created_at", DateTime, nullable=False, default=utcnow),
    Column("last_login_at", DateTime),
)

otp_codes = Table(
    "otp_codes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("phone", String(20), nullable=False, index=True),
    Column("code_hash", String(64), nullable=False),
    Column("salt", String(32), nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("expires_at", DateTime, nullable=False),
    Column("created_at", DateTime, nullable=False, default=utcnow),
)

# Time-boxed plan access (UPI / cash / admin mark-paid, monthly or yearly)
access_grants = Table(
    "access_grants", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", String(32), index=True),
    Column("customer_id", String(64), index=True),
    Column("phone", String(20), index=True),
    Column("txn_id", String(64), unique=True),
    Column("tier", String(32), default=""),
    Column("interval", String(16), default="month"),  # month | year
    Column("status", String(16), nullable=False, default="active"),
    Column("paid_until", DateTime, nullable=False),
    Column("created_at", DateTime, nullable=False, default=utcnow),
)


def make_engine(url: str) -> Engine:
    connect_args = {"check_same_thread": False, "timeout": 30} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True, future=True)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()
    metadata.create_all(engine)
    return engine
