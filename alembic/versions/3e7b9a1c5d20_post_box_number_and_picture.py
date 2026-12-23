"""a short box number and an optional picture for each post

Revision ID: 3e7b9a1c5d20
Revises: 8c1d4f7a2b90
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '3e7b9a1c5d20'
down_revision: Union[str, None] = '8c1d4f7a2b90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE post_box_number_seq START 1001")
    # Existing posts each get their own number from the sequence.
    op.add_column('posts', sa.Column(
        'box_number', sa.Integer(), server_default=sa.text("nextval('post_box_number_seq')"), nullable=False))
    op.create_unique_constraint('uq_posts_box_number', 'posts', ['box_number'])
    op.add_column('posts', sa.Column('picture', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('posts', 'picture')
    op.drop_constraint('uq_posts_box_number', 'posts', type_='unique')
    op.drop_column('posts', 'box_number')
    op.execute("DROP SEQUENCE post_box_number_seq")
