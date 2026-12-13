"""SQLAlchemy models for Perspecta (Step 3; Alembic migrations added in Step 4).

One `audits` row per audit request, one `persona_results` row per persona.
JSON columns hold the contracted Pydantic shapes from shared/contracts.py
(`steps`, `failure`, `axe_violations`) so the API can assemble an
AuditReport without a mapping layer.
"""

from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuditRow(Base):
    __tablename__ = "audits"

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    task: Mapped[str] = mapped_column(String(1024), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    axe_violations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    results: Mapped[list["PersonaResultRow"]] = relationship(
        back_populates="audit", cascade="all, delete-orphan", order_by="PersonaResultRow.id"
    )


class PersonaResultRow(Base):
    __tablename__ = "persona_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    audit_id: Mapped[str] = mapped_column(
        ForeignKey("audits.audit_id", ondelete="CASCADE"), index=True, nullable=False
    )
    persona: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    steps: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    failure: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    video_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    audit: Mapped[AuditRow] = relationship(back_populates="results")
