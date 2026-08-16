from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


SCORE_NUMERIC = Numeric(20, 14)


class Base(DeclarativeBase):
    pass


class University(Base):
    __tablename__ = "universities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)

    programs: Mapped[list["Program"]] = relationship(back_populates="university")
    applicants: Mapped[list["Applicant"]] = relationship(back_populates="university")


class Program(Base):
    __tablename__ = "programs"
    __table_args__ = (
        UniqueConstraint(
            "university_id", "external_id", name="uq_program_university_external"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    university_id: Mapped[int] = mapped_column(
        ForeignKey("universities.id"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    budget_places: Mapped[int | None] = mapped_column(Integer)
    list_available: Mapped[bool] = mapped_column(Boolean, nullable=False)
    applications_complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    university: Mapped[University] = relationship(back_populates="programs")
    competitions: Mapped[list["Competition"]] = relationship(
        back_populates="program", cascade="all, delete-orphan"
    )
    applications: Mapped[list["Application"]] = relationship(
        back_populates="program", cascade="all, delete-orphan"
    )


class Competition(Base):
    __tablename__ = "competitions"
    __table_args__ = (
        UniqueConstraint(
            "program_id", "external_key", name="uq_competition_program_external"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"), nullable=False)
    external_key: Mapped[str] = mapped_column(Text, nullable=False)
    type_raw: Mapped[str] = mapped_column(Text, nullable=False)
    places: Mapped[int | None] = mapped_column(Integer)
    source_order: Mapped[int | None] = mapped_column(Integer)
    source_metadata: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    program: Mapped[Program] = relationship(back_populates="competitions")
    applications: Mapped[list["Application"]] = relationship(
        back_populates="competition", cascade="all, delete-orphan"
    )


class Applicant(Base):
    __tablename__ = "applicants"
    __table_args__ = (
        UniqueConstraint(
            "university_id", "external_id", name="uq_applicant_university_external"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    university_id: Mapped[int] = mapped_column(
        ForeignKey("universities.id"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    university: Mapped[University] = relationship(back_populates="applicants")
    applications: Mapped[list["Application"]] = relationship(
        back_populates="applicant"
    )


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint(
            "applicant_id", "competition_id", name="uq_application_applicant_competition"
        ),
        Index("ix_applications_applicant_id", "applicant_id"),
        Index("ix_applications_program_id", "program_id"),
        Index("ix_applications_competition_id", "competition_id"),
        Index(
            "ix_applications_competition_active", "competition_id", "is_active"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    applicant_id: Mapped[int] = mapped_column(
        ForeignKey("applicants.id"), nullable=False
    )
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"), nullable=False)
    competition_id: Mapped[int] = mapped_column(
        ForeignKey("competitions.id"), nullable=False
    )
    source_rank: Mapped[int | None] = mapped_column(Integer)
    exam_score: Mapped[Decimal | None] = mapped_column(SCORE_NUMERIC)
    individual_score: Mapped[Decimal | None] = mapped_column(SCORE_NUMERIC)
    total_score: Mapped[Decimal | None] = mapped_column(SCORE_NUMERIC)
    exam_type_raw: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[int | None] = mapped_column(Integer)
    diploma_gpa: Mapped[Decimal | None] = mapped_column(SCORE_NUMERIC)
    consent: Mapped[bool | None] = mapped_column(Boolean)
    main_highest_priority: Mapped[bool | None] = mapped_column(Boolean)
    passing_highest_priority: Mapped[bool | None] = mapped_column(Boolean)
    source_metadata: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    program: Mapped[Program] = relationship(back_populates="applications")
    competition: Mapped[Competition] = relationship(back_populates="applications")
    applicant: Mapped[Applicant] = relationship(back_populates="applications")
