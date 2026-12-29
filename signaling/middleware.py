from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from .tickets import read_ticket

User = get_user_model()


@database_sync_to_async
def get_user(uid):
    try:
        return User.objects.get(pk=uid, is_active=True)
    except User.DoesNotExist:
        return AnonymousUser()


class TicketAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        scope["user"] = AnonymousUser()
        scope["ticket_room"] = None

        query = parse_qs(scope.get("query_string", b"").decode())
        ticket = (query.get("ticket") or [None])[0]
        data = read_ticket(ticket) if ticket else None

        if data:
            scope["user"] = await get_user(data["uid"])
            scope["ticket_room"] = data["room"]

        return await super().__call__(scope, receive, send)