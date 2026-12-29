from django.core import signing

SALT = "ws-ticket"
MAX_AGE_SECONDS = 60  # 30s was tight on slow/mobile networks


def make_ticket(user, room_code: str) -> str:
    return signing.dumps({"uid": user.pk, "room": room_code}, salt=SALT)


def read_ticket(ticket: str):
    """Return {"uid": int, "room": str} or None if invalid/expired/malformed."""
    try:
        data = signing.loads(ticket, salt=SALT, max_age=MAX_AGE_SECONDS)
    except signing.BadSignature:  # SignatureExpired is a subclass
        return None
    if not isinstance(data, dict) or not isinstance(data.get("uid"), int) or not isinstance(data.get("room"), str):
        return None
    return data