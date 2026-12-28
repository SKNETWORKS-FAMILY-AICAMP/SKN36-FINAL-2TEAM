from hashlib import sha256

import jwt


class InvalidCursor(ValueError):
    pass


def encode_cursor(query: str, limit: int, audience: str, secret: str, page: int, kind: str) -> str:
    claims = {"aud": audience, "query": _query_digest(query), "limit": limit, "page": page, "kind": kind}
    return jwt.encode(claims, secret, algorithm="HS256")


def decode_cursor(cursor: str, query: str, limit: int, audience: str, secret: str,
                  kinds: set[str], *, max_page: int | None = None) -> tuple[int, str]:
    try:
        if len(cursor) > 512:
            raise InvalidCursor
        payload = jwt.decode(cursor, secret, algorithms=["HS256"], audience=audience)
        page, kind = payload["page"], payload["kind"]
        if (payload["query"] != _query_digest(query) or payload["limit"] != limit or type(page) is not int
                or page < 2 or (max_page is not None and page > max_page) or kind not in kinds):
            raise InvalidCursor
        return page, kind
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise InvalidCursor from None


def _query_digest(query: str) -> str:
    return sha256(query.encode()).hexdigest()
