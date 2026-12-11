"""insider_filings: every Form 4 read, including those with no row to store (ADR-0079)

A Form 4 that reports only derivative trades yields no `insider_transactions` row, so "read"
cannot be inferred from that table: such filings were fetched again on every run (316 of 2,232
across the 12 dev companies). Filings already read are backfilled from their stored rows.

Revision ID: f2b8d4e6a9c3
Revises: e7c3a9d5b1f4
Create Date: 2026-12-11 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2b8d4e6a9c3"
down_revision: str | None = "e7c3a9d5b1f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "insider_filings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("companies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("accession_number", sa.String(32), nullable=False),
        sa.Column("filing_date", sa.Date()),
        sa.Column("transactions", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("accession_number", name="uq_insider_filings_accession_number"),
    )
    op.create_index("ix_insider_filings_company_id", "insider_filings", ["company_id"])
    op.execute(
        """
        INSERT INTO insider_filings (company_id, accession_number, filing_date, transactions)
        SELECT company_id, accession_number, MIN(filing_date), COUNT(*)
        FROM insider_transactions
        WHERE accession_number IS NOT NULL
        GROUP BY company_id, accession_number
        """
    )


def downgrade() -> None:
    op.drop_index("ix_insider_filings_company_id", "insider_filings")
    op.drop_table("insider_filings")
