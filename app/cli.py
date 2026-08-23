import click

from app.achievements.models import Achievement
from app.extensions import db
from app.users.models import LevelDefinition, User

LEVELS = [
    (1, "Newcomer", 0, None),
    (2, "Sprout", 100, "활동 배지 시작"),
    (3, "Rookie", 250, "새 업적 도전"),
    (5, "Explorer", 500, "프로필 색상 변경"),
    (7, "Regular", 850, "커뮤니티 활동가"),
    (10, "Creator", 1500, "프로필 레이아웃 설정"),
    (15, "Storyteller", 2500, "프로필 영상 사용"),
    (20, "Contributor", 4000, "프로필 배너 설정"),
    (30, "Influencer", 6500, "프로필 테마"),
    (40, "Veteran", 10000, "고급 프로필 꾸미기"),
    (50, "Legend", 15000, "전설 등급"),
]

ACHIEVEMENTS = [
    # 파일과 창작
    ("first_upload", "첫 저장", "첫 번째 파일을 업로드했습니다.", "📁", 25, "file_upload_count", 1),
    ("file_keeper", "파일 지킴이", "파일을 10개 업로드했습니다.", "🗂️", 50, "file_upload_count", 10),
    ("archive_builder", "아카이브 구축자", "파일을 50개 업로드했습니다.", "🗄️", 100, "file_upload_count", 50),
    ("storage_master", "저장소 마스터", "파일을 200개 업로드했습니다.", "💾", 200, "file_upload_count", 200),
    ("first_post", "첫 게시물", "첫 게시물을 작성했습니다.", "📝", 50, "post_count", 1),
    ("daily_creator", "꾸준한 창작자", "게시물을 10개 작성했습니다.", "✍️", 100, "post_count", 10),
    ("prolific_creator", "왕성한 창작자", "게시물을 50개 작성했습니다.", "🎨", 200, "post_count", 50),
    ("publishing_house", "출판사", "게시물을 200개 작성했습니다.", "🏛️", 400, "post_count", 200),
    # 대화와 반응
    ("first_comment", "첫 인사", "첫 댓글을 남겼습니다.", "💬", 40, "comment_count", 1),
    ("conversation_starter", "대화의 시작", "댓글을 25개 남겼습니다.", "🗨️", 80, "comment_count", 25),
    ("conversation_host", "대화의 주인공", "댓글을 100개 남겼습니다.", "🎙️", 160, "comment_count", 100),
    ("comment_legend", "댓글 전설", "댓글을 500개 남겼습니다.", "📣", 300, "comment_count", 500),
    ("first_reply_received", "첫 답장", "내 게시물에 첫 댓글을 받았습니다.", "📨", 50, "received_comment_count", 1),
    ("conversation_magnet", "대화 자석", "내 게시물에 댓글을 50개 받았습니다.", "🧲", 150, "received_comment_count", 50),
    ("first_heart", "첫 하트", "내 게시물이 첫 좋아요를 받았습니다.", "❤️", 50, "received_like_total", 1),
    ("well_liked", "사랑받는 글", "내 게시물들이 좋아요 50개를 받았습니다.", "💗", 150, "received_like_total", 50),
    ("crowd_favorite", "대중의 선택", "내 게시물들이 좋아요 250개를 받았습니다.", "💖", 300, "received_like_total", 250),
    ("popular_post", "인기 게시물", "게시물 하나가 좋아요 10개를 받았습니다.", "🔥", 80, "post_like_count", 10),
    ("viral_post", "바이럴", "게시물 하나가 좋아요 100개를 받았습니다.", "🚀", 250, "post_like_count", 100),
    ("first_repost", "첫 공유", "게시물을 처음으로 리포스트했습니다.", "📤", 60, "repost_count", 1),
    ("signal_booster", "신호 증폭기", "게시물을 20번 리포스트했습니다.", "📡", 200, "repost_count", 20),
    # 소셜
    ("first_follow", "첫 팔로우", "처음으로 다른 사용자를 팔로우했습니다.", "🤝", 40, "following_count", 1),
    ("networker", "네트워커", "20명을 팔로우했습니다.", "🕸️", 120, "following_count", 20),
    ("social_butterfly", "소셜 나비", "100명을 팔로우했습니다.", "🦋", 250, "following_count", 100),
    ("first_follower", "첫 팬", "첫 팔로워를 얻었습니다.", "🌱", 50, "friend_count", 1),
    ("rising_star", "떠오르는 별", "팔로워 10명을 모았습니다.", "⭐", 120, "friend_count", 10),
    ("community_star", "커뮤니티 스타", "팔로워 100명을 모았습니다.", "🌟", 300, "friend_count", 100),
    # 커뮤니티
    ("first_community", "첫 둥지", "첫 커뮤니티에 가입했습니다.", "🏠", 40, "community_join_count", 1),
    ("explorer", "탐험가", "커뮤니티 5곳에 가입했습니다.", "🧭", 100, "community_join_count", 5),
    ("world_traveler", "커뮤니티 여행자", "커뮤니티 20곳에 가입했습니다.", "🗺️", 220, "community_join_count", 20),
    ("community_founder", "커뮤니티 개설자", "첫 커뮤니티를 만들었습니다.", "🏗️", 150, "community_create_count", 1),
    ("community_builder", "커뮤니티 빌더", "커뮤니티를 5개 만들었습니다.", "🏘️", 300, "community_create_count", 5),
    # 나를 표현하고 연결하기
    ("profile_ready", "나를 소개합니다", "소개글과 프로필 사진을 모두 설정했습니다.", "🪞", 75, "profile_complete", 1),
    ("first_message", "첫 메시지", "첫 메시지를 보냈습니다.", "✉️", 40, "message_count", 1),
    ("pen_pal", "펜팔", "메시지를 50개 보냈습니다.", "📬", 120, "message_count", 50),
    ("chat_master", "대화 마스터", "메시지를 300개 보냈습니다.", "⌨️", 250, "message_count", 300),
    # 누적 업적 수. 이 목록의 앞선 업적이 먼저 부여된 뒤 자동으로 다시 판정된다.
    ("badge_collector", "배지 수집가", "업적을 10개 달성했습니다.", "🎖️", 150, "achievement_count", 10),
    ("badge_hunter", "배지 사냥꾼", "업적을 25개 달성했습니다.", "🏆", 350, "achievement_count", 25),
]


def register_cli(app):
    @app.cli.command("seed-db")
    def seed_db():
        """레벨 정의와 기본 업적 데이터를 채워넣습니다. (여러 번 실행해도 안전)"""
        for level, title, min_points, unlock in LEVELS:
            row = LevelDefinition.query.get(level)
            if not row:
                row = LevelDefinition(level=level)
                db.session.add(row)
            row.title = title
            row.min_points = min_points
            row.unlock_description = unlock

        for code, name, desc, icon, xp, cond_type, cond_val in ACHIEVEMENTS:
            row = Achievement.query.filter_by(code=code).first()
            if not row:
                row = Achievement(code=code)
                db.session.add(row)
            row.name = name
            row.description = desc
            row.icon = icon
            row.xp_reward = xp
            row.condition_type = cond_type
            row.condition_value = cond_val

        # 먼저 정의/업적 행을 저장한 뒤, 새 기준을 기존 사용자에게도 즉시 적용한다.
        db.session.commit()

        from app.achievements.services import sync_level

        for user in User.query.all():
            sync_level(user)

        db.session.commit()

        from app.achievements.services import check_and_award

        for user in User.query.all():
            check_and_award(user)

        db.session.commit()
        click.echo("Seed complete: levels + achievements.")
