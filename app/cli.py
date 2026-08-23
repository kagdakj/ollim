import click

from app.achievements.models import Achievement
from app.extensions import db
from app.users.models import LevelDefinition

LEVELS = [
    (1, "Newcomer", 0, None),
    (5, "Explorer", 500, "프로필 색상 변경"),
    (10, "Creator", 1500, "프로필 배경 설정"),
    (20, "Contributor", 4000, "프로필 배너 이미지"),
    (30, "Influencer", 9000, "프로필 테마"),
    (40, "Veteran", 16000, "프로필 배경 음악"),
    (50, "Legend", 25000, "프로필 배경 영상"),
]

ACHIEVEMENTS = [
    ("first_upload", "First Upload", "첫 번째 파일을 업로드했습니다.", "📁", 50, "file_upload_count", 1),
    ("first_post", "First Post", "첫 게시물을 작성했습니다.", "📝", 50, "post_count", 1),
    ("creator", "Creator", "게시물을 10개 작성했습니다.", "🎨", 100, "post_count", 10),
    ("popular", "Popular", "게시물 하나가 좋아요 100개를 받았습니다.", "🔥", 300, "post_like_count", 100),
    ("social_butterfly", "Social Butterfly", "친구 10명을 만들었습니다.", "🦋", 150, "friend_count", 10),
    ("explorer", "Explorer", "커뮤니티 5곳에 가입했습니다.", "🧭", 100, "community_join_count", 5),
]


def register_cli(app):
    @app.cli.command("seed-db")
    def seed_db():
        """레벨 정의와 기본 업적 데이터를 채워넣습니다. (여러 번 실행해도 안전)"""
        for level, title, min_points, unlock in LEVELS:
            if not LevelDefinition.query.get(level):
                db.session.add(
                    LevelDefinition(level=level, title=title, min_points=min_points, unlock_description=unlock)
                )

        for code, name, desc, icon, xp, cond_type, cond_val in ACHIEVEMENTS:
            if not Achievement.query.filter_by(code=code).first():
                db.session.add(
                    Achievement(
                        code=code,
                        name=name,
                        description=desc,
                        icon=icon,
                        xp_reward=xp,
                        condition_type=cond_type,
                        condition_value=cond_val,
                    )
                )

        db.session.commit()
        click.echo("Seed complete: levels + achievements.")
