"""포인트 적립 / 레벨업 / 업적 판정 로직.

Achievement.condition_type 별로 "지금 이 유저가 몇 개나 했는지" 계산하는 방법을 여기에
매핑해둔다. 게시물 작성, 파일 업로드, 좋아요 받음, 친구 맺음, 커뮤니티 가입 등
유저가 뭔가 할 때마다 check_and_award(user) 를 호출해서 그 자리에서 판정한다.
"""

from app.achievements.models import Achievement, PointLog, UserAchievement
from app.extensions import db


def _count_post_count(user):
    from app.posts.models import Post

    return Post.query.filter_by(author_id=user.id, is_deleted=False).count()


def _count_file_upload_count(user):
    from app.drive.models import File

    return File.query.filter_by(owner_id=user.id, is_deleted=False).count()


def _count_post_like_count(user):
    """작성한 게시물 중 좋아요를 가장 많이 받은 게시물의 좋아요 수 (하나라도 기준치를 넘으면 달성)."""
    from app.posts.models import Post

    best = (
        Post.query.filter_by(author_id=user.id, is_deleted=False)
        .order_by(Post.like_count.desc())
        .first()
    )
    return best.like_count if best else 0


def _count_received_like_total(user):
    from sqlalchemy import func

    from app.posts.models import Post

    return (
        db.session.query(func.coalesce(func.sum(Post.like_count), 0))
        .filter_by(author_id=user.id, is_deleted=False)
        .scalar()
        or 0
    )


def _count_comment_count(user):
    from app.posts.models import Comment

    return Comment.query.filter_by(author_id=user.id, is_deleted=False).count()


def _count_received_comment_count(user):
    from app.posts.models import Comment, Post

    return (
        Comment.query.join(Post, Comment.post_id == Post.id)
        .filter(Post.author_id == user.id, Post.is_deleted.is_(False), Comment.is_deleted.is_(False))
        .count()
    )


def _count_repost_count(user):
    from app.posts.models import Post

    return Post.query.filter(
        Post.author_id == user.id, Post.repost_of_id.isnot(None), Post.is_deleted.is_(False)
    ).count()


def _count_following_count(user):
    from app.social.models import Follow

    return Follow.query.filter_by(follower_id=user.id).count()


def _count_friend_count(user):
    """이름은 friend_count 로 남아있지만(과거 시드 데이터 호환), 실제로는 팔로워 수를 센다 —
    "친구(상호 수락)" 개념은 없애고 팔로우 하나로 통일했다."""
    from app.social.models import Follow

    return Follow.query.filter_by(following_id=user.id).count()


def _count_community_join_count(user):
    from app.communities.models import CommunityMember

    return CommunityMember.query.filter_by(user_id=user.id).count()


def _count_community_create_count(user):
    from app.communities.models import Community

    return Community.query.filter_by(owner_id=user.id).count()


def _count_message_count(user):
    from app.chat.models import Message

    return Message.query.filter_by(sender_id=user.id).count()


def _count_profile_complete(user):
    return int(bool(user.bio and user.avatar_file_id))


def _count_achievement_count(user):
    return UserAchievement.query.filter_by(user_id=user.id).count()


_METRIC_FUNCS = {
    "post_count": _count_post_count,
    "file_upload_count": _count_file_upload_count,
    "post_like_count": _count_post_like_count,
    "received_like_total": _count_received_like_total,
    "comment_count": _count_comment_count,
    "received_comment_count": _count_received_comment_count,
    "repost_count": _count_repost_count,
    "following_count": _count_following_count,
    "friend_count": _count_friend_count,
    "community_join_count": _count_community_join_count,
    "community_create_count": _count_community_create_count,
    "message_count": _count_message_count,
    "profile_complete": _count_profile_complete,
    "achievement_count": _count_achievement_count,
}


def award_points(user, amount, reason=""):
    """포인트를 더해주고 로그를 남긴 뒤, 레벨업 조건을 만족하면 레벨도 올려준다."""
    if not amount:
        return
    user.points = (user.points or 0) + amount
    db.session.add(PointLog(user_id=user.id, amount=amount, reason=reason))

    sync_level(user)


def sync_level(user):
    """Set a user's level from their total XP without ever lowering it."""

    from app.users.models import LevelDefinition

    best_level = (
        LevelDefinition.query.filter(LevelDefinition.min_points <= user.points)
        .order_by(LevelDefinition.level.desc())
        .first()
    )
    if best_level and best_level.level > (user.level or 1):
        user.level = best_level.level


def progress_for(user, achievement):
    """이 유저가 이 업적을 얼마나 진행했는지 (현재값, 목표값)."""
    metric_func = _METRIC_FUNCS.get(achievement.condition_type)
    current_value = metric_func(user) if metric_func else 0
    target = achievement.condition_value or 0
    return current_value, target


def check_and_award(user):
    """이 유저가 새로 달성한 업적이 있는지 전부 확인하고, 있으면 지급 + 알림까지 남긴다.

    반환값: 새로 달성한 Achievement 리스트 (템플릿에서 "새 업적 달성!" 토스트 등에 쓸 수 있음).
    """
    already = {ua.achievement_id for ua in UserAchievement.query.filter_by(user_id=user.id).all()}
    newly_awarded = []

    for achievement in Achievement.query.all():
        if achievement.id in already:
            continue
        # condition_value 가 0/NULL(컬럼 기본값) 이면 "무조건 달성"이 되어 전원에게 XP 가 나간다.
        if not achievement.condition_value:
            continue
        metric_func = _METRIC_FUNCS.get(achievement.condition_type)
        if not metric_func:
            continue
        current_value = metric_func(user)
        if current_value >= achievement.condition_value:
            db.session.add(UserAchievement(user_id=user.id, achievement_id=achievement.id))
            award_points(user, achievement.xp_reward or 0, reason=f"achievement:{achievement.code}")
            newly_awarded.append(achievement)

    if newly_awarded:
        # 한 번에 여러 개를 달성해도 알림은 하나만. 반복문 안에서 부르면 알림이 우수수 쌓인다.
        from app.social.services import notify

        notify(user.id, "achievement")
        db.session.commit()

    return newly_awarded
