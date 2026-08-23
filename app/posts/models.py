"""게시물: Drive 의 File 을 참조해서 만드는 소셜 콘텐츠.

Post 는 File 을 복사하지 않고 PostFile(post_id, file_id, position)로 참조만 한다.
그래서 이미지 여러 장을 고른 폴더 하나를 그대로 "인스타그램 캐러셀"처럼 올릴 수 있고,
같은 File 이 내 드라이브 + 여러 게시물에 동시에 존재할 수 있다.
"""

from datetime import datetime

from app.extensions import db

VISIBILITY_CHOICES = ("public", "community", "friends", "private", "unlisted")


class Post(db.Model):
    __tablename__ = "posts"

    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    community_id = db.Column(db.Integer, db.ForeignKey("communities.id"), nullable=True, index=True)
    folder_id = db.Column(db.Integer, db.ForeignKey("community_folders.id"), nullable=True, index=True)

    # 인스타 리포스트처럼, 이 게시물이 다른 게시물을 "보내기" 한 결과물이면 원본을 가리킨다.
    # 원본은 지워지지 않고(is_deleted만 켜짐) 리포스트 쪽에서는 작은 미리보기로만 참조한다.
    repost_of_id = db.Column(db.Integer, db.ForeignKey("posts.id"), nullable=True, index=True)

    title = db.Column(db.String(150))
    content = db.Column(db.Text)
    visibility = db.Column(db.String(20), default="public")

    view_count = db.Column(db.Integer, default=0)
    like_count = db.Column(db.Integer, default=0)
    comment_count = db.Column(db.Integer, default=0)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    is_deleted = db.Column(db.Boolean, default=False, index=True)

    author = db.relationship("User")
    community = db.relationship("Community")
    attachments = db.relationship(
        "PostFile",
        backref="post",
        order_by="PostFile.position",
        cascade="all, delete-orphan",
    )
    repost_of = db.relationship("Post", remote_side=[id], backref="reposts")

    @property
    def cover(self):
        return self.attachments[0].file if self.attachments else None


class PostFile(db.Model):
    """게시물이 참조하는 Drive 파일 한 장(개). position 으로 캐러셀 순서를 정한다."""

    __tablename__ = "post_files"

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey("posts.id"), nullable=False, index=True)
    file_id = db.Column(db.Integer, db.ForeignKey("files.id"), nullable=False, index=True)
    position = db.Column(db.Integer, default=0)
    caption = db.Column(db.String(255))

    file = db.relationship("File")


class Comment(db.Model):
    __tablename__ = "comments"

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey("posts.id"), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey("comments.id"), nullable=True)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_deleted = db.Column(db.Boolean, default=False)

    author = db.relationship("User")
    replies = db.relationship("Comment", backref=db.backref("parent", remote_side=[id]))


class Like(db.Model):
    __tablename__ = "likes"

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey("posts.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("post_id", "user_id", name="uq_post_user_like"),)


class PostView(db.Model):
    """조회수 어뷰징 방지를 위해 (post_id, user_id) 조합으로 1회만 카운트."""

    __tablename__ = "post_views"

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey("posts.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    viewed_at = db.Column(db.DateTime, default=datetime.utcnow)
