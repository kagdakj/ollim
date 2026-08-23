import os

from flask import Flask, render_template

from app.extensions import db, login_manager, migrate
from config import Config


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)

    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["STORAGE_ROOT"], exist_ok=True)

    # --- 확장 초기화 ---
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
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
    from app.drive.routes import drive_bp
    from app.main.routes import main_bp
    from app.posts.routes import posts_bp
    from app.social.routes import social_bp
    from app.users.routes import users_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(users_bp, url_prefix="/u")
    app.register_blueprint(drive_bp, url_prefix="/drive")
    app.register_blueprint(communities_bp, url_prefix="/c")
    app.register_blueprint(posts_bp, url_prefix="/posts")
    app.register_blueprint(social_bp, url_prefix="/social")
    app.register_blueprint(achievements_bp, url_prefix="/achievements")
    app.register_blueprint(chat_bp, url_prefix="/messages")

    # --- 에러 핸들러 ---
    @app.errorhandler(404)
    def not_found(_e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(_e):
        return render_template("errors/500.html"), 500

    # --- 템플릿 전역 값 ---
    @app.context_processor
    def inject_globals():
        return {"app_name": "Ollim"}

    # --- CLI 명령 (flask seed-db) ---
    from app.cli import register_cli

    register_cli(app)

    return app
