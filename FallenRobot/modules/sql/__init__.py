from sqlalchemy import create_engine, event
from sqlalchemy.exc import DisconnectionError, OperationalError, PendingRollbackError
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session, scoped_session, sessionmaker

from FallenRobot import DB_URI, LOGGER


class ResilientSession(Session):
    """
    Lớp Session tự phục hồi cho Neon PostgreSQL:
    - Tự động rollback & đóng giao dịch hỏng trước khi thực thi truy vấn mới.
    - Tự động thử lại 1 lần khi Neon ngắt kết nối SSL nhàn rỗi giữa chừng.
    """

    def _reset_if_invalid(self):
        if not self.is_active:
            try:
                self.rollback()
            except Exception:
                pass
            try:
                self.close()
            except Exception:
                pass

    def execute(
        self,
        statement,
        params=None,
        execution_options=None,
        bind_arguments=None,
        **kw,
    ):
        self._reset_if_invalid()
        try:
            return super().execute(
                statement,
                params=params,
                execution_options=execution_options,
                bind_arguments=bind_arguments,
                **kw,
            )
        except (OperationalError, DisconnectionError, PendingRollbackError):
            try:
                self.rollback()
            except Exception:
                pass
            try:
                self.close()
            except Exception:
                pass
            return super().execute(
                statement,
                params=params,
                execution_options=execution_options,
                bind_arguments=bind_arguments,
                **kw,
            )

    def commit(self):
        try:
            super().commit()
        except (OperationalError, DisconnectionError, PendingRollbackError):
            try:
                self.rollback()
            except Exception:
                pass
            try:
                self.close()
            except Exception:
                pass
            raise


def start() -> scoped_session:
    engine = create_engine(
        DB_URI,
        client_encoding="utf8",
        pool_pre_ping=True,
        pool_recycle=120,
        pool_size=5,
        max_overflow=10,
        connect_args={
            "keepalives": 1,
            "keepalives_idle": 20,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        },
    )

    @event.listens_for(engine, "handle_error")
    def handle_dbapi_error(context):
        # Đánh dấu kết nối bị ngắt (SSL closed / EOF) để pool loại bỏ ngay lập tức
        if context.is_disconnect:
            context.invalidate_pool_on_disconnect = True

    LOGGER.info("[PostgreSQL] Connecting to database......")
    BASE.metadata.bind = engine
    BASE.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine,
        class_=ResilientSession,
        autoflush=False,
        expire_on_commit=False,
    )
    return scoped_session(session_factory)


BASE = declarative_base()
try:
    SESSION: scoped_session = start()
except Exception as e:
    LOGGER.exception(f"[PostgreSQL] Failed to connect due to {e}")
    exit()

LOGGER.info("[PostgreSQL] Connection successful, session started.")
