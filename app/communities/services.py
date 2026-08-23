"""커뮤니티 관련 전역 헬퍼. 지금은 "가입하면 무조건 들어가는 공식 커뮤니티" 하나뿐."""

from app.communities.models import Community, CommunityMember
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
    return community


def join_default_community(user):
    """user 를 "올림" 공식 커뮤니티에 자동으로 넣는다 (이미 속해 있으면 아무 것도 안 함).

    user 가 사이트 최고 관리자(kagdakj)라면, 그 커뮤니티의 소유자로도 승격시킨다.
    """
    community = get_or_create_default_community(fallback_owner=user)

    if getattr(user, "is_site_admin", False) and community.owner_id != user.id:
        community.owner_id = user.id

    already_member = CommunityMember.query.filter_by(community_id=community.id, user_id=user.id).first()
    if not already_member:
        db.session.add(CommunityMember(community_id=community.id, user_id=user.id))

    return community
