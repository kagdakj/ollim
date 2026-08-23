import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.drive import services
from app.extensions import db
from app.users.models import User

auth_bp = Blueprint("auth", __name__)

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_-]{3,20}$")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.home"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        error = None
        if not username or not email or not password:
            error = "모든 항목을 입력해주세요."
        elif not USERNAME_RE.match(username):
            error = "아이디는 3~20자의 영문/숫자/-/_ 만 사용할 수 있습니다."
        elif username.lower() in services.RESERVED_USERNAMES:
            error = "이 아이디는 사용할 수 없습니다."
        elif len(password) < 6:
            error = "비밀번호는 6자 이상이어야 합니다."
        elif User.query.filter_by(username=username).first():
            error = "이미 사용 중인 아이디입니다."
        elif User.query.filter_by(email=email).first():
            error = "이미 사용 중인 이메일입니다."

        if error:
            flash(error, "error")
            return render_template("auth/register.html", username=username, email=email)

        user = User(username=username, email=email, display_name=username)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        # 가입과 동시에 실제 개인 폴더를 디스크에 만들어둔다 (storage/<username>/).
        services.ensure_user_root(user.username)

        # 가입하면 무조건 "올림" 공식 커뮤니티에 자동으로 들어간다.
        from app.communities.services import join_default_community

        join_default_community(user)
        db.session.commit()

        login_user(user)
        flash("Ollim에 오신 것을 환영합니다! 🎉", "success")
        return redirect(url_for("main.home"))

    return render_template("auth/register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.home"))

    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")

        user = User.query.filter(
            (User.username == identifier) | (User.email == identifier.lower())
        ).first()

        if user and user.check_password(password):
            # 이 기능이 생기기 전에 가입한 계정도, 로그인할 때 자동으로 "올림" 공식 커뮤니티에 넣어준다.
            from app.communities.services import join_default_community

            join_default_community(user)
            db.session.commit()

            login_user(user)
            next_url = request.args.get("next")
            return redirect(next_url or url_for("main.home"))

        flash("아이디 또는 비밀번호가 올바르지 않습니다.", "error")

    return render_template("auth/login.html")


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    flash("로그아웃되었습니다.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    """Account-level settings kept separate from public profile customization."""
    if request.method == "POST":
        action = request.form.get("action")

        if action == "email":
            email = request.form.get("email", "").strip().lower()
            existing = User.query.filter(User.email == email, User.id != current_user.id).first()
            if not email or "@" not in email or email.startswith("@") or existing:
                flash("사용 가능한 이메일 주소를 입력해주세요.", "error")
            else:
                current_user.email = email
                db.session.commit()
                flash("이메일 주소를 변경했어요.", "success")

        elif action == "password":
            current_password = request.form.get("current_password", "")
            new_password = request.form.get("new_password", "")
            confirm_password = request.form.get("confirm_password", "")
            if not current_user.check_password(current_password):
                flash("현재 비밀번호가 올바르지 않습니다.", "error")
            elif len(new_password) < 6:
                flash("새 비밀번호는 6자 이상이어야 합니다.", "error")
            elif new_password != confirm_password:
                flash("새 비밀번호 확인이 일치하지 않습니다.", "error")
            else:
                current_user.set_password(new_password)
                db.session.commit()
                flash("비밀번호를 변경했어요.", "success")

        return redirect(url_for("auth.settings"))

    return render_template("auth/settings.html")
