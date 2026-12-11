"""insider_transactions: what a Form 4 row needs (§10.15)

ADR-0079: Form 4 insider transactions are ingested from EDGAR. The table existed as a P2
placeholder and was never written, so it is empty everywhere: share counts become decimals
(`Quantity`, as elsewhere), the role widens, and the columns a row needs to be read and traced
are added, with one row per (accession, line) so a re-ingest is idempotent.

Revision ID: e7c3a9d5b1f4
Revises: d4f9b2a6c8e1
Create Date: 2026-12-10 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7c3a9d5b1f4"
down_revision: str | None = "d4f9b2a6c8e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "insider_transactions"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("line", sa.Integer(), nullable=False, server_default="0"))
    op.add_column(_TABLE, sa.Column("filing_date", sa.Date()))
    op.add_column(_TABLE, sa.Column("source_url", sa.Text()))
    op.add_column(_TABLE, sa.Column("security_title", sa.String(256)))
    op.add_column(_TABLE, sa.Column("acquired_disposed", sa.String(1)))
    op.add_column(_TABLE, sa.Column("ownership", sa.String(1)))
    op.alter_column(_TABLE, "role", type_=sa.String(256), existing_type=sa.String(128))
    for column in ("shares", "post_holdings"):
        op.alter_column(_TABLE, column, type_=sa.Numeric(28, 8), existing_type=sa.BigInteger())
    op.create_unique_constraint(
        "uq_insider_transactions_accession_number_line", _TABLE, ["accession_number", "line"]
    )
    op.create_index(
        "ix_insider_transactions_company_id_transaction_date",
        _TABLE,
        ["company_id", "transaction_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_insider_transactions_company_id_transaction_date", _TABLE)
    op.drop_constraint("uq_insider_transactions_accession_number_line", _TABLE)
    op.execute("DELETE FROM insider_transactions")  # decimals do not narrow to whole shares
    for column in ("shares", "post_holdings"):
        op.alter_column(_TABLE, column, type_=sa.BigInteger(), existing_type=sa.Numeric(28, 8))
    op.alter_column(_TABLE, "role", type_=sa.String(128), existing_type=sa.String(256))
    for column in (
        "ownership",
        "acquired_disposed",
        "security_title",
        "source_url",
        "filing_date",
        "line",
    ):
        op.drop_column(_TABLE, column)
