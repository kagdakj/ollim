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

        # ProxyFix has already applied a trusted X-Forwarded-Prefix.
        if environ.get("SCRIPT_NAME", "").rstrip("/") == self.prefix:
            return self.app(environ, start_response)

        path = environ.get("PATH_INFO", "")
        if path == self.prefix or path.startswith(f"{self.prefix}/"):
            environ = environ.copy()
            environ["SCRIPT_NAME"] = f"{environ.get('SCRIPT_NAME', '').rstrip('/')}{self.prefix}"
            environ["PATH_INFO"] = path[len(self.prefix) :] or "/"
            return self.app(environ, start_response)

        return NotFound()(environ, start_response)
