"""token versions, media uploader, one block per pair

Revision ID: 8c1d4f7a2b90
Revises: 55a96bcef3f7
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '8c1d4f7a2b90'
down_revision: Union[str, None] = '55a96bcef3f7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('token_version', sa.Integer(), server_default='0', nullable=False))
    op.add_column('admin_users', sa.Column('token_version', sa.Integer(), server_default='0', nullable=False))
    op.add_column('media', sa.Column('uploader_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_media_uploader_id_users', 'media', 'users', ['uploader_id'], ['id'])
    op.create_index(op.f('ix_media_uploader_id'), 'media', ['uploader_id'])
    op.create_unique_constraint('uq_blocks_pair', 'blocks', ['blocker_id', 'blocked_id'])


def downgrade() -> None:
    op.drop_constraint('uq_blocks_pair', 'blocks', type_='unique')
    op.drop_index(op.f('ix_media_uploader_id'), table_name='media')
    op.drop_constraint('fk_media_uploader_id_users', 'media', type_='foreignkey')
    op.drop_column('media', 'uploader_id')
    op.drop_column('admin_users', 'token_version')
    op.drop_column('users', 'token_version')
