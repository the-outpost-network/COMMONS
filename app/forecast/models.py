"""Forecast's tables: one row per forecast run."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.base.models import Base, UTCDateTime, utcnow


class ForecastRun(Base):
    """One shortage forecast for a resource (app/forecast/forecast.py, migration 0015).

    Keeps the data basis (days and entries used, the period), the parameters the
    model picked and the result, so any forecast shown can be traced back.
    `flagged`: this run's shortage was posted to the COMMONS room.
    """

    __tablename__ = "forecast_run"
    __table_args__ = (
        CheckConstraint("status IN ('ok', 'insufficient_data')", name="ck_forecast_run_status"),
        CheckConstraint("NOT flagged OR shortage_on IS NOT NULL", name="ck_forecast_run_flag"),
        Index("ix_forecast_run_category", "category_id", text("id DESC")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("resource_category.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(20))
    points: Mapped[int] = mapped_column(Integer)  # days in the series
    entries: Mapped[int] = mapped_column(Integer)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    method: Mapped[str | None] = mapped_column(String(20))
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    inputs: Mapped[dict] = mapped_column(JSONB, default=dict)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    shortage_on: Mapped[date | None] = mapped_column(Date)
    flagged: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
