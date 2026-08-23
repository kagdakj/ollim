"""community join policy/requests, community badges, share link folders

Revision ID: b1c2d3e4f5a6
Revises: 290c8e15b703
Create Date: 2026-08-23 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b1c2d3e4f5a6'
down_revision = '290c8e15b703'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('communities', schema=None) as batch_op:
        batch_op.add_column(sa.Column('join_policy', sa.String(length=20), nullable=False, server_default='open'))

    op.create_table('community_join_requests',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('community_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('message', sa.String(length=200), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['community_id'], ['communities.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('community_id', 'user_id', name='uq_community_join_request')
    )
    with op.batch_alter_table('community_join_requests', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_community_join_requests_community_id'), ['community_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_community_join_requests_user_id'), ['user_id'], unique=False)

    op.create_table('community_badges',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('community_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=50), nullable=False),
    sa.Column('emoji', sa.String(length=10), nullable=True),
    sa.Column('icon_file_id', sa.Integer(), nullable=True),
    sa.Column('color', sa.String(length=20), nullable=True),
    sa.Column('description', sa.String(length=200), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['community_id'], ['communities.id'], ),
    sa.ForeignKeyConstraint(['icon_file_id'], ['files.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('community_badges', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_community_badges_community_id'), ['community_id'], unique=False)

    op.create_table('community_member_badges',
    sa.Column('member_id', sa.Integer(), nullable=False),
    sa.Column('badge_id', sa.Integer(), nullable=False),
    sa.Column('awarded_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['badge_id'], ['community_badges.id'], ),
    sa.ForeignKeyConstraint(['member_id'], ['community_members.id'], ),
    sa.PrimaryKeyConstraint('member_id', 'badge_id')
    )

    with op.batch_alter_table('share_links', schema=None) as batch_op:
        batch_op.add_column(sa.Column('owner_id', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('folder_path', sa.String(length=500), nullable=True))
        batch_op.alter_column('file_id', existing_type=sa.Integer(), nullable=True)
        batch_op.create_index(batch_op.f('ix_share_links_owner_id'), ['owner_id'], unique=False)
        batch_op.create_foreign_key('fk_share_links_owner_id_users', 'users', ['owner_id'], ['id'])


def downgrade():
    with op.batch_alter_table('share_links', schema=None) as batch_op:
        batch_op.drop_constraint('fk_share_links_owner_id_users', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_share_links_owner_id'))
        batch_op.alter_column('file_id', existing_type=sa.Integer(), nullable=False)
        batch_op.drop_column('folder_path')
        batch_op.drop_column('owner_id')

    op.drop_table('community_member_badges')
    with op.batch_alter_table('community_badges', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_community_badges_community_id'))
    op.drop_table('community_badges')

    with op.batch_alter_table('community_join_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_community_join_requests_user_id'))
        batch_op.drop_index(batch_op.f('ix_community_join_requests_community_id'))
    op.drop_table('community_join_requests')

    with op.batch_alter_table('communities', schema=None) as batch_op:
        batch_op.drop_column('join_policy')
