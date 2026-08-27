"""커뮤니티 관련 전역 헬퍼. 지금은 "가입하면 무조건 들어가는 공식 커뮤니티" 하나뿐."""

import json

from app.communities.models import Community, CommunityMember, CommunityRole
from app.extensions import db

DEFAULT_COMMUNITY_SLUG = "ollim"
DEFAULT_COMMUNITY_NAME = "올림"
DEFAULT_COMMUNITY_DESCRIPTION = "Ollim에 가입한 모든 사람이 자동으로 속하는 공식 커뮤니티예요."


def get_or_create_default_community(fallback_owner):
    """모든 유저가 가입 시 자동으로 속하게 되는 "올림" 공식 커뮤니티를 가져오거나 처음이면 만든다.

    flask db upgrade/seed-db 를 따로 돌리지 않아도 최초 가입자가 생기는 순간 자동으로 만들어지도록,
    get-or-create 로 구현한다. 이 커뮤니티가 아직 없을 때 fallback_owner(대개 방금 가입한 유저)를
    임시 소유자로 두고, 이후 사이트 최고 관리자(kagdakj)가 가입하면 소유권을 그쪽으로 옮긴다.
    """
    community = Community.query.filter_by(slug=DEFAULT_COMMUNITY_SLUG).first()
    if not community:
        community = Community(
            name=DEFAULT_COMMUNITY_NAME,
            slug=DEFAULT_COMMUNITY_SLUG,
            description=DEFAULT_COMMUNITY_DESCRIPTION,
            join_policy="open",
            owner_id=fallback_owner.id,
        )
        db.session.add(community)
        db.session.flush()

    if not community.roles:
        # 등급이 하나도 없으면 join 할 때 "Member" 등급을 못 찾아 모든 멤버가 role_id=None 으로
        # 들어가고, member_has_permission 이 그걸 "권한 없음"으로 취급해 버린다.
        # 마이그레이션 없이도 고쳐지도록, 이미 만들어진 커뮤니티에도 여기서 채워 넣는다.
        from app.communities.routes import DEFAULT_ROLES  # routes <-> services 순환 import 방지

        for role_name, perms, color, position in DEFAULT_ROLES:
            db.session.add(
                CommunityRole(
                    community_id=community.id,
                    name=role_name,
                    permissions=json.dumps(perms),
                    color=color,
                    position=position,
                )
            )
        db.session.flush()
    return community


def join_default_community(user):
    """user 를 "올림" 공식 커뮤니티에 Member 등급으로 넣는다 (이미 멤버면 등급만 확인한다).

    user 가 사이트 최고 관리자(kagdakj)라면, 그 커뮤니티의 소유자로도 승격시킨다.
    """
    community = get_or_create_default_community(fallback_owner=user)

    if getattr(user, "is_site_admin", False) and community.owner_id != user.id:
        community.owner_id = user.id

    member_role = CommunityRole.query.filter_by(community_id=community.id, name="Member").first()
    already_member = CommunityMember.query.filter_by(community_id=community.id, user_id=user.id).first()
    if not already_member:
        db.session.add(
            CommunityMember(
                community_id=community.id,
                user_id=user.id,
                role_id=member_role.id if member_role else None,
            )
        )
    elif already_member.role_id is None and member_role:
        # 등급 없이 들어와 있던 기존 멤버는 권한도 등급 칩도 없다. 로그인할 때 되살린다.
        already_member.role_id = member_role.id

    return community
