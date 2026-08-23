"""posts.repost_of_id (인스타 리포스트/다른 커뮤니티로 보내기)

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-08-23 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c2d3e4f5a6b7'
down_revision = 'b1c2d3e4f5a6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('repost_of_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_posts_repost_of_id'), ['repost_of_id'], unique=False)
        batch_op.create_foreign_key('fk_posts_repost_of_id_posts', 'posts', ['repost_of_id'], ['id'])


def downgrade():
    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.drop_constraint('fk_posts_repost_of_id_posts', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_posts_repost_of_id'))
        batch_op.drop_column('repost_of_id')
