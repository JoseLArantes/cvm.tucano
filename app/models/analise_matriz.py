import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MatrixProjectionJob(Base):
    __tablename__ = "analise_matriz_jobs"
    __table_args__ = (
        Index("ix_analise_matriz_jobs_due", "calculation_version", "contract_version", "ready_at"),
        Index("ix_analise_matriz_jobs_lease", "leased_until"),
    )

    codigo_cvm: Mapped[int] = mapped_column(Integer, primary_key=True)
    escopo: Mapped[str] = mapped_column(String(20), primary_key=True)
    calculation_version: Mapped[str] = mapped_column(String(20), primary_key=True)
    contract_version: Mapped[str] = mapped_column(String(20), primary_key=True)
    generation: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("analise_materializacao_execucoes.id", ondelete="CASCADE"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    priority: Mapped[int] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    leased_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MatrixProjection(Base):
    __tablename__ = "analise_matriz_projecoes"

    codigo_cvm: Mapped[int] = mapped_column(Integer, primary_key=True)
    escopo: Mapped[str] = mapped_column(String(20), primary_key=True)
    calculation_version: Mapped[str] = mapped_column(String(20), primary_key=True)
    contract_version: Mapped[str] = mapped_column(String(20), primary_key=True)
    periodicidade: Mapped[str] = mapped_column(String(20), primary_key=True)
    generation: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("analise_materializacao_execucoes.id", ondelete="CASCADE"))
    cutoff: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    materialized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exposes_generation: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20))
    content_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text, deferred=True)
