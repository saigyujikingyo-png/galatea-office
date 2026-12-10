"""Loopback audience validation used by both the legacy demo and the Alpha API."""

from central import Rejected


def local_origin(handler):
    hosts = handler.headers.get_all("Host") or []
    origins = handler.headers.get_all("Origin") or []
    valid = {
        "127.0.0.1:" + str(handler.server.server_port),
        "localhost:" + str(handler.server.server_port),
    }
    if (
        len(hosts) != 1
        or hosts[0] not in valid
        or (origins and origins != ["http://" + hosts[0]])
        or handler.headers.get("Sec-Fetch-Site") == "cross-site"
    ):
        raise Rejected(403, "Untrusted request origin")


class Gateway:
    """HMAC capabilities from one configured local TLS/identity terminator."""

    def __init__(self, key, audience="galatea-office-alpha"):
        if len(key) < 32:
            raise ValueError("Gateway key too short")
        self.key, self.audience = key, audience

    def verify(self, token, app):
        import base64, hashlib, hmac, json
        from central import ident

        try:
            if len(token) > 1500:
                raise ValueError()
            encoded, signature = token.split(".")
            mac = hmac.new(
                self.key, encoded.encode("ascii"), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(mac, signature):
                raise ValueError()
            c = json.loads(
                base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            )
            if (
                set(c) != {"iss", "aud", "sub", "nbf", "exp", "sid"}
                or c["iss"] != "office-gateway"
                or c["aud"] != self.audience
            ):
                raise ValueError()
            if (
                type(c["exp"]) is not int
                or type(c["nbf"]) is not int
                or not c["nbf"] <= app.now() < c["exp"] <= c["nbf"] + 300
            ):
                raise ValueError()
            actor = ident(c["sub"])
            ident(c["sid"])
            with app.cv:
                if not app.one("SELECT 1 FROM persons WHERE id=?", (actor,)):
                    raise ValueError()
            return actor
        except (Rejected, KeyError, ValueError, TypeError, UnicodeError):
            raise Rejected(401, "Invalid or expired gateway session") from None
