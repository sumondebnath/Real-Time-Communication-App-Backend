import json
import re
import uuid

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.db import transaction
from django.utils import timezone

from rooms.models import Participant, Room

ALLOWED_TYPES = {"offer", "answer", "ice-candidate", "chat", "draw", "clear-board", "media-state"}
PEER_ID_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_MESSAGE_CHARS = 64 * 1024
MAX_PARTICIPANTS = 6  # mesh topology limit

# Close codes the React app can react to
CLOSE_UNAUTHENTICATED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_NOT_FOUND = 4404
CLOSE_FULL = 4409
CLOSE_MEETING_ENDED = 4000


class RoomConsumer(AsyncJsonWebsocketConsumer):
    peer_id = None
    participant_id = None

    # ---------- lifecycle ----------
    async def connect(self):
        # Accept first so the browser can receive our custom close code
        # (closing before accept() shows up as a generic 1006).
        await self.accept()

        user = self.scope["user"]
        self.code = self.scope["url_route"]["kwargs"]["code"]

        if not user.is_authenticated:
            return await self.close(code=CLOSE_UNAUTHENTICATED)
        if self.scope.get("ticket_room") != self.code:
            return await self.close(code=CLOSE_FORBIDDEN)

        status = await self._join_room(user)
        if status == "not_found":
            return await self.close(code=CLOSE_NOT_FOUND)
        if status == "full":
            return await self.close(code=CLOSE_FULL)

        self.user_info = {"id": user.pk, "name": user.get_username()}
        self.peer_id = uuid.uuid4().hex
        self.room_group = f"room_{self.code}"
        self.peer_group = f"peer_{self.code}_{self.peer_id}"

        await self.channel_layer.group_add(self.room_group, self.channel_name)
        await self.channel_layer.group_add(self.peer_group, self.channel_name)

        await self.send_json({"type": "welcome", "peer_id": self.peer_id})
        await self._send_to_group(self.room_group, self._envelope("peer-joined", None))

    async def disconnect(self, code):
        if self.participant_id:
            await self._leave_room()
        if self.peer_id is None:  # was rejected before joining
            return
        await self._send_to_group(self.room_group, self._envelope("peer-left", None))
        await self.channel_layer.group_discard(self.room_group, self.channel_name)
        await self.channel_layer.group_discard(self.peer_group, self.channel_name)

    # ---------- incoming ----------
    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if bytes_data is not None:
            return await self.close(code=1003)      # binary unsupported
        if not text_data:
            return                                   # ignore empty frames
        if len(text_data) > MAX_MESSAGE_CHARS:
            return await self.close(code=1009)       # message too big (64 KB)
        try:
            content = json.loads(text_data)
        except ValueError:
            return                                   # ignore invalid JSON
        await self.receive_json(content)

    async def receive_json(self, content, **kwargs):
        if self.peer_id is None or not isinstance(content, dict):
            return
        if content.get("type") == "ping":
            await self._touch()
            await self.send_json({"type": "pong"})
            return
        msg_type = content.get("type")
        if msg_type not in ALLOWED_TYPES:
            return

        message = self._envelope(msg_type, content.get("data"))
        target = content.get("to")

        if target:
            if not (isinstance(target, str) and PEER_ID_RE.match(target)):
                return
            group = f"peer_{self.code}_{target}"  # room code in the name: no cross-room messaging
        else:
            group = self.room_group

        await self._send_to_group(group, message)

    # ---------- group handlers ----------
    async def relay_message(self, event):
        if event["sender"] == self.peer_id:
            return  # never echo to the sender
        await self.send_json(event["payload"])

    async def room_closed(self, event):
        await self.send_json({"type": "meeting-ended", "from": None, "user": None, "data": None})
        await self.close(code=CLOSE_MEETING_ENDED)

    # ---------- helpers ----------
    def _envelope(self, msg_type, data):
        return {"type": msg_type, "from": self.peer_id, "user": self.user_info, "data": data}

    async def _send_to_group(self, group, payload):
        await self.channel_layer.group_send(
            group, {"type": "relay.message", "sender": self.peer_id, "payload": payload}
        )

    @database_sync_to_async
    def _join_room(self, user):
        with transaction.atomic():
            room = Room.objects.select_for_update().filter(code=self.code, is_active=True).first()
            if room is None:
                return "not_found"
            if room.participants.active().count() >= MAX_PARTICIPANTS:
                return "full"
            self.participant_id = Participant.objects.create(room=room, user=user).pk
        return "ok"

    @database_sync_to_async
    def _touch(self):
        Participant.objects.filter(pk=self.participant_id, left_at__isnull=True).update(
            last_seen=timezone.now()
        )

    @database_sync_to_async
    def _leave_room(self):
        Participant.objects.filter(pk=self.participant_id, left_at__isnull=True).update(
            left_at=timezone.now()
        )