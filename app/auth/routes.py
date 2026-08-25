import re
from urllib.parse import urlsplit

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.drive import services
from app.extensions import db
from app.users.models import User

auth_bp = Blueprint("auth", __name__)

# 첫 글자를 영문/숫자로 강제한다. "_" 로 시작하는 이름은 drive 쪽 is_reserved_name 이 거부해서
# 가입은 되는데 정작 그 사람 드라이브는 아무것도 못 하는 상태가 된다.
USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{2,19}$")

# 가입과 설정이 서로 다른 기준을 쓰면 한쪽에서 통과한 주소가 다른 쪽에서 막힌다. 한 곳에 둔다.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _safe_next_url(target):
    """로그인 후 돌아갈 주소는 우리 사이트 내부 경로만 허용한다.

    ?next= 를 그대로 믿으면 로그인 직후 외부(피싱) 사이트로 튕겨보낼 수 있다.
    "/\\evil.com" 은 브라우저가 "//evil.com" 으로 고쳐 읽어 결국 외부로 나가므로 같이 막는다.
    """
    if not target or not target.startswith("/") or target.startswith(("//", "/\\")):
        return None
    if urlsplit(target).netloc:
        return None
    return target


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
        elif not EMAIL_RE.match(email):
            error = "올바른 이메일 주소를 입력해주세요."
        elif len(password) < 6:
            error = "비밀번호는 6자 이상이어야 합니다."
        elif User.query.filter(func.lower(User.username) == username.lower()).first():
            error = "이미 사용 중인 아이디입니다."
        elif User.query.filter(func.lower(User.email) == email).first():
            error = "이미 사용 중인 이메일입니다."

        if error:
            flash(error, "error")
            return render_template("auth/register.html", username=username, email=email)

        # storage/<username> 은 Windows/macOS 에서 대소문자를 구분하지 않는다. 소문자로 통일해두지
        # 않으면 나중에 가입한 Alice 가 alice 의 드라이브를 통째로 넘겨받는다. (입력한 대소문자는
        # 표시용 display_name 에만 남긴다.)
        user = User(username=username.lower(), email=email, display_name=username)
        user.set_password(password)
        db.session.add(user)

        # 커밋 뒤에 만들면 폴더 생성이 실패했을 때 "드라이브 없는 계정"이 영구히 남는다.
        try:
            services.ensure_user_root(user.username)
        except OSError:
            db.session.rollback()
            flash("계정을 만들지 못했어요. 잠시 후 다시 시도해주세요.", "error")
            return render_template("auth/register.html", username=username, email=email)

        try:
            db.session.commit()
        except IntegrityError:
            # 위 중복 검사와 INSERT 사이에 같은 아이디/이메일이 먼저 들어올 수 있다 (검사-후-삽입 경쟁).
            db.session.rollback()
            flash("이미 사용 중인 아이디 또는 이메일입니다.", "error")
            return render_template("auth/register.html", username=username, email=email)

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

        # 아이디는 소문자로 저장되므로, 대문자로 입력해도 로그인은 되어야 한다.
        user = User.query.filter(
            (func.lower(User.username) == identifier.lower())
            | (func.lower(User.email) == identifier.lower())
        ).first()

        if user and user.check_password(password):
            # 이 기능이 생기기 전에 가입한 계정도, 로그인할 때 자동으로 "올림" 공식 커뮤니티에 넣어준다.
            from app.communities.services import join_default_community

            join_default_community(user)
            db.session.commit()

            login_user(user)
            next_url = _safe_next_url(request.args.get("next"))
            return redirect(next_url or url_for("main.home"))

        flash("아이디 또는 비밀번호가 올바르지 않습니다.", "error")

    return render_template("auth/login.html")


# GET 으로 열어두면 <img src=".../auth/logout"> 한 줄로 아무 사이트에서나 로그아웃시킬 수 있다.
@auth_bp.route("/logout", methods=["POST"])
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
            existing = User.query.filter(
                func.lower(User.email) == email, User.id != current_user.id
            ).first()
            if not EMAIL_RE.match(email) or existing:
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
