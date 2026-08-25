from werkzeug.exceptions import NotFound


class PrefixMiddleware:
    """Mount a WSGI app below a fixed URL prefix.

    A reverse proxy may either forward the prefix unchanged or remove it and
    send ``X-Forwarded-Prefix``.  This middleware supports the former; the
    latter is handled by ``ProxyFix`` before this middleware runs.
    """

    def __init__(self, app, prefix):
        self.app = app
        self.prefix = prefix.rstrip("/")

    def __call__(self, environ, start_response):
        if not self.prefix:
            return self.app(environ, start_response)

        path = environ.get("PATH_INFO", "")
        script_name = environ.get("SCRIPT_NAME", "").rstrip("/")
        has_prefix = path == self.prefix or path.startswith(f"{self.prefix}/")

        # ProxyFix has already applied a trusted X-Forwarded-Prefix.
        # 다만 프리픽스를 헤더로 보내면서 PATH_INFO 에도 그대로 남겨두는 프록시 설정이 흔하다.
        # 그때 여기서 그냥 넘겨버리면 모든 요청이 404 가 되므로, 아래에서 마저 떼어낸다.
        if script_name == self.prefix and not has_prefix:
            return self.app(environ, start_response)

        if has_prefix:
            environ = environ.copy()
            # 이미 SCRIPT_NAME 이 프리픽스인데 또 붙이면 url_for 가 프리픽스를 두 번 단 주소를 만든다.
            if script_name != self.prefix:
                environ["SCRIPT_NAME"] = f"{script_name}{self.prefix}"
            environ["PATH_INFO"] = path[len(self.prefix) :] or "/"
            return self.app(environ, start_response)

        # 프리픽스 밖으로 들어온 요청. 여기서 Flask 로 넘겨버리면 "/" 가 main.home 에 매칭돼서
        # 앱이 /ollim 과 / 양쪽에서 서빙된다 — 프리픽스로 마운트한 의미가 사라지고,
        # SESSION_COOKIE_PATH 가 /ollim 이라 세션도 안 붙는 반쪽짜리 화면이 나간다.
        # 그래서 Flask 를 거치지 않고 404 로 끊는다 (errors/404.html 대신 기본 화면이 나가지만,
        # 실제 배포에서는 프록시가 프리픽스 밖 요청을 여기까지 보내지도 않는다).
        return NotFound()(environ, start_response)
