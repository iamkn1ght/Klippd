"""worker heartbeats

Revision ID: 7b1c2d4e9f01
Revises: 3e3e6adaf2fe
Create Date: 2026-12-10 16:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '7b1c2d4e9f01'
down_revision: Union[str, Sequence[str], None] = '3e3e6adaf2fe'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'worker_heartbeats',
        sa.Column('worker_name', sa.String(length=120), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('processed_jobs', sa.Integer(), nullable=False),
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('worker_name'),
    )


def downgrade() -> None:
    op.drop_table('worker_heartbeats')
