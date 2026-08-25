"""프로필/커뮤니티 배너: 사진 + 비율/위치 조절

배너가 단색 하나뿐이라 사진을 걸 수 없었다. 사진(banner_file_id)과, 사진마다 어울리는
높이가 달라서 사이트 안에서 바로 조절하는 비율(banner_ratio) / 보여줄 높이(banner_focus_y)를 넣는다.

Revision ID: d3e4f5a6b7c8
Revises: c2d3e4f5a6b7
Create Date: 2026-08-25 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd3e4f5a6b7c8'
down_revision = 'c2d3e4f5a6b7'
branch_labels = None
depends_on = None


def upgrade():
    # 이미 행이 들어 있는 테이블에 NOT NULL 컬럼을 붙이는 것이라 server_default 가 반드시 필요하다.
    # (기존 프로필들이 값 없이 남아 있으면 NOT NULL 제약에서 바로 걸린다)
    with op.batch_alter_table('profile_customizations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('banner_file_id', sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column('banner_ratio', sa.Float(), nullable=False, server_default='4.0')
        )
        batch_op.add_column(
            sa.Column('banner_focus_y', sa.Integer(), nullable=False, server_default='50')
        )
        batch_op.create_foreign_key(
            'fk_profile_customizations_banner_file', 'files', ['banner_file_id'], ['id']
        )

    with op.batch_alter_table('communities', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('banner_ratio', sa.Float(), nullable=False, server_default='4.0')
        )
        batch_op.add_column(
            sa.Column('banner_focus_y', sa.Integer(), nullable=False, server_default='50')
        )


def downgrade():
    with op.batch_alter_table('communities', schema=None) as batch_op:
        batch_op.drop_column('banner_focus_y')
        batch_op.drop_column('banner_ratio')

    with op.batch_alter_table('profile_customizations', schema=None) as batch_op:
        batch_op.drop_constraint('fk_profile_customizations_banner_file', type_='foreignkey')
        batch_op.drop_column('banner_focus_y')
        batch_op.drop_column('banner_ratio')
        batch_op.drop_column('banner_file_id')
