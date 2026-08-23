from app.posts.models import Like


def liked_post_ids(user, posts):
    """user 가 좋아요를 누른 post id 집합. 피드에서 하트 채움 여부를 표시하기 위함."""
    if not user or not user.is_authenticated or not posts:
        return set()
    post_ids = [p.id for p in posts]
    rows = Like.query.filter(Like.user_id == user.id, Like.post_id.in_(post_ids)).all()
    return {row.post_id for row in rows}
