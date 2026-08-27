import os

from flask import Flask, jsonify, render_template, request

from app.extensions import csrf, db, login_manager, migrate
from app.middleware import PrefixMiddleware
from config import Config, sqlite_database_path


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)

    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(
        PrefixMiddleware(app.wsgi_app, app.config["URL_PREFIX"]),
        x_for=1,
        x_proto=1,
        x_host=1,
        x_prefix=1,
    )

    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["STORAGE_ROOT"], exist_ok=True)
    database_path = sqlite_database_path(app.config["SQLALCHEMY_DATABASE_URI"])
    if database_path:
        database_path.parent.mkdir(parents=True, exist_ok=True)

    # --- 확장 초기화 ---
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    # 사이트 전체 CSRF 보호. 이게 없으면 다른 사이트에 심어둔 폼 하나로 로그인한 사용자의
    # 폴더를 지우거나 계정 이메일을 바꿀 수 있다. 토큰은 base.html 의 스크립트가
    # 모든 POST 폼과 fetch 요청에 자동으로 붙인다.
    csrf.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "로그인이 필요합니다."
    login_manager.login_message_category = "info"

    # --- 모든 모델을 한 번씩 임포트해서 SQLAlchemy 메타데이터/마이그레이션에 등록 ---
    from app.achievements import models as achievements_models  # noqa: F401
    from app.chat import models as chat_models  # noqa: F401
    from app.communities import models as communities_models  # noqa: F401
    from app.drive import models as drive_models  # noqa: F401
    from app.posts import models as posts_models  # noqa: F401
    from app.social import models as social_models  # noqa: F401
    from app.users.models import User

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    # --- 블루프린트 등록 ---
    from app.achievements.routes import achievements_bp
    from app.auth.routes import auth_bp
    from app.chat.routes import chat_bp
    from app.communities.routes import communities_bp
    from app.drive.routes import drive_bp, share_bp
    from app.main.routes import main_bp
    from app.posts.routes import posts_bp
    from app.social.routes import social_bp
    from app.users.routes import users_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(users_bp, url_prefix="/u")
    app.register_blueprint(drive_bp, url_prefix="/drive")
    app.register_blueprint(share_bp, url_prefix="/s")
    app.register_blueprint(communities_bp, url_prefix="/c")
    app.register_blueprint(posts_bp, url_prefix="/posts")
    app.register_blueprint(social_bp, url_prefix="/social")
    app.register_blueprint(achievements_bp, url_prefix="/achievements")
    app.register_blueprint(chat_bp, url_prefix="/messages")

    # --- 템플릿 필터 ---
    from app.utils.embeds import extract_embeds
    from app.utils.markdown import render_markdown

    app.jinja_env.filters["markdown"] = render_markdown
    # 본문에 붙여넣은 유튜브/니코동 링크를 사이트 안에서 재생하는 플레이어로 바꿔주는 필터.
    app.jinja_env.filters["video_embeds"] = extract_embeds

    # --- 에러 핸들러 ---
    def _wants_json():
        """업로드처럼 fetch/XHR 로 부른 요청인지. 오류 HTML 을 돌려주면 화면이 깨진다."""
        return (
            request.headers.get("X-Requested-With")
            or request.accept_mimetypes.best == "application/json"
        )

    @app.errorhandler(404)
    def not_found(_e):
        if _wants_json():
            return jsonify(ok=False, error="찾을 수 없습니다."), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def too_large(_e):
        """업로드 용량 초과. 예전엔 핸들러가 없어서 브라우저 기본 오류 화면이 떴다."""
        limit_mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        if _wants_json():
            return jsonify(ok=False, error=f"파일이 너무 큽니다 (최대 {limit_mb}MB)."), 413
        return render_template("errors/413.html", limit_mb=limit_mb), 413

    @app.errorhandler(500)
    def server_error(_e):
        # 500 은 대개 DB 작업 도중에 터진다. 세션을 되돌려두지 않으면 같은 워커가 처리하는
        # 다음 요청까지 PendingRollbackError 로 연달아 깨진다.
        db.session.rollback()
        if _wants_json():
            return jsonify(ok=False, error="서버 오류가 발생했습니다."), 500
        return render_template("errors/500.html"), 500

    # --- 템플릿 전역 값 ---
    @app.context_processor
    def inject_globals():
        from flask_login import current_user

        from app.communities.models import member_has_permission

        def can_delete_post(post):
            if not current_user.is_authenticated:
                return False
            if post.author_id == current_user.id:
                return True
            if post.community_id:
                return member_has_permission(current_user.id, post.community_id, "post.delete")
            return False

        def unread_notification_count():
            if not current_user.is_authenticated:
                return 0
            from app.social.models import Notification

            return Notification.query.filter_by(user_id=current_user.id, is_read=False).count()

        def chat_unread_count():
            if not current_user.is_authenticated:
                return 0
            from app.chat import services as chat_services

            return chat_services.total_unread_count(current_user.id)

        def my_repost_communities():
            """게시물 "보내기" 모달에서 고를 수 있는, 내가 속한 커뮤니티 목록."""
            if not current_user.is_authenticated:
                return []
            from app.communities.models import Community, CommunityMember

            return (
                Community.query.join(CommunityMember, CommunityMember.community_id == Community.id)
                .filter(CommunityMember.user_id == current_user.id)
                .order_by(Community.name)
                .all()
            )

        return {
            "app_name": "Ollim",
            "can_delete_post": can_delete_post,
            "unread_notification_count": unread_notification_count,
            "chat_unread_count": chat_unread_count,
            "my_repost_communities": my_repost_communities,
        }

    # --- CLI 명령 (flask seed-db) ---
    from app.cli import register_cli

    register_cli(app)

    return app
