"""팔로우 / 알림 / 추천 로직.

Follow = 인스타그램처럼 일방향, 상대 동의 없이 바로 맺어짐 (팔로워/팔로잉 카운트에 사용).
별도의 "친구(상호 수락)" 개념은 없다 — 전부 팔로우 하나로 통일.
"""

from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.social.models import Follow, Notification


def notify(user_id, type_, actor_id=None, post_id=None, comment_id=None, community_id=None):
    """user_id 가 대상이 아니거나(자기 자신), 이미 같은 성격의 읽지 않은 알림이 있으면 굳이 또 쌓지 않는다."""
    if actor_id is not None and actor_id == user_id:
        return None
    # 팔로우/취소를 반복하는 식으로 같은 알림을 얼마든지 쌓을 수 있다. 아직 안 읽은 게 있으면 그걸 그대로 둔다.
    existing = Notification.query.filter_by(
        user_id=user_id, type=type_, actor_id=actor_id, post_id=post_id, is_read=False
    ).first()
    if existing:
        return existing
    notification = Notification(
        user_id=user_id,
        type=type_,
        actor_id=actor_id,
        post_id=post_id,
        comment_id=comment_id,
        community_id=community_id,
    )
    db.session.add(notification)
    return notification


# ---------- Follow (인스타식 팔로우) ----------

def is_following(follower_id, following_id) -> bool:
    return (
        Follow.query.filter_by(follower_id=follower_id, following_id=following_id).first()
        is not None
    )


def follow(follower, target_user):
    if follower.id == target_user.id or is_following(follower.id, target_user.id):
        return False
    db.session.add(Follow(follower_id=follower.id, following_id=target_user.id))
    notify(target_user.id, "follow", actor_id=follower.id)
    try:
        db.session.commit()
    except IntegrityError:
        # 같은 팔로우가 동시에 두 번 들어오면 PK 중복으로 터진다 (위 검사와 INSERT 사이의 경쟁).
        db.session.rollback()
        return False

    from app.achievements.services import check_and_award

    check_and_award(follower)
    check_and_award(target_user)
    db.session.commit()
    return True


def unfollow(follower_id, following_id) -> bool:
    row = Follow.query.filter_by(follower_id=follower_id, following_id=following_id).first()
    if not row:
        return False
    db.session.delete(row)
    # 팔로우를 취소했으면 아직 읽지 않은 팔로우 알림도 같이 거둔다. 안 그러면 팔로우/취소를
    # 반복하는 것만으로 상대 알림함을 계속 건드릴 수 있다.
    Notification.query.filter_by(
        user_id=following_id, type="follow", actor_id=follower_id, is_read=False
    ).delete(synchronize_session=False)
    db.session.commit()
    return True


def follower_count(user_id) -> int:
    return Follow.query.filter_by(following_id=user_id).count()


def following_count(user_id) -> int:
    return Follow.query.filter_by(follower_id=user_id).count()


def following_users(user_id):
    """user_id 가 팔로우 중인 User 목록 (공유 링크를 바로 보낼 대상 선택 등에 사용)."""
    from app.users.models import User

    ids = [row.following_id for row in Follow.query.filter_by(follower_id=user_id).all()]
    if not ids:
        return []
    users_by_id = {u.id: u for u in User.query.filter(User.id.in_(ids)).all()}
    return [users_by_id[i] for i in ids if i in users_by_id]


# ---------- 추천 ----------

def recommend_users(user, limit=8):
    """단순 휴리스틱: (1) 내가 팔로우한 사람들이 팔로우하는 사람(2단계 팔로우) 우선,
    (2) 같은 커뮤니티에 속한 사람, (3) 그래도 부족하면 최근 가입자 순으로 채운다.
    이미 내가 팔로우 중이거나 나 자신인 사람은 제외."""
    from app.communities.models import CommunityMember
    from app.users.models import User

    following_ids = {
        row.following_id for row in Follow.query.filter_by(follower_id=user.id).all()
    }
    exclude_ids = following_ids | {user.id}

    candidates = {}

    # 2단계 팔로우 (내가 팔로우하는 사람들이 팔로우하는 사람들)
    second_hop = (
        db.session.query(Follow.following_id)
        .filter(Follow.follower_id.in_(following_ids))
        .all()
        if following_ids
        else []
    )
    for (candidate_id,) in second_hop:
        if candidate_id not in exclude_ids:
            candidates[candidate_id] = candidates.get(candidate_id, 0) + 3

    # 같은 커뮤니티 멤버
    my_community_ids = [
        row.community_id for row in CommunityMember.query.filter_by(user_id=user.id).all()
    ]
    if my_community_ids:
        same_community = (
            CommunityMember.query.filter(CommunityMember.community_id.in_(my_community_ids))
            .filter(CommunityMember.user_id.notin_(exclude_ids))
            .all()
        )
        for member in same_community:
            candidates[member.user_id] = candidates.get(member.user_id, 0) + 1

    ranked_ids = [uid for uid, _ in sorted(candidates.items(), key=lambda kv: -kv[1])]

    if len(ranked_ids) < limit:
        fillers = (
            User.query.filter(User.id.notin_(exclude_ids | set(ranked_ids)))
            .order_by(User.created_at.desc())
            .limit(limit - len(ranked_ids))
            .all()
        )
        ranked_ids.extend(u.id for u in fillers)

    ranked_ids = ranked_ids[:limit]
    users_by_id = {u.id: u for u in User.query.filter(User.id.in_(ranked_ids)).all()}
    return [users_by_id[uid] for uid in ranked_ids if uid in users_by_id]
