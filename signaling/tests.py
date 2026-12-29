import asyncio

import pytest
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth import get_user_model

from config.asgi import application as asgi_application
from rooms.models import Room
from signaling.tickets import make_ticket, read_ticket

User = get_user_model()

ALLOWED_ORIGIN = settings.CORS_ALLOWED_ORIGINS[0]


async def connect(code, ticket=None, origin=ALLOWED_ORIGIN):
    query = f"?ticket={ticket}" if ticket else ""
    headers = [(b"origin", origin.encode())] if origin is not None else []
    communicator = WebsocketCommunicator(
        asgi_application,
        f"/ws/rooms/{code}/{query}",
        headers=headers,
    )
    connected, _ = await communicator.connect()
    return communicator, connected


async def safe_disconnect(communicator):
    """A receive timeout cancels the communicator future; disconnect then raises CancelledError."""
    try:
        await communicator.disconnect()
    except asyncio.CancelledError:
        pass


@pytest.mark.django_db(transaction=True)
class TestTicketContract:
    def test_ticket_is_room_bound(self):
        user = User.objects.create_user(username="alice", email="a@example.com", password="pass12345!")
        room = Room.objects.create(code="ROOMAAA1", host=user, name="r")

        ticket = make_ticket(user, room.code)
        data = read_ticket(ticket)

        assert data == {"uid": user.pk, "room": room.code}

    def test_expired_ticket_rejected(self, monkeypatch):
        import signaling.tickets as tickets

        user = User.objects.create_user(username="alice2", email="a2@example.com", password="pass12345!")
        room = Room.objects.create(code="ROOMAAA2", host=user, name="r")
        ticket = make_ticket(user, room.code)

        monkeypatch.setattr(tickets, "MAX_AGE_SECONDS", -1)
        assert read_ticket(ticket) is None

    def test_tampered_ticket_rejected(self):
        user = User.objects.create_user(username="alice3", email="a3@example.com", password="pass12345!")
        room = Room.objects.create(code="ROOMAAA3", host=user, name="r")
        ticket = make_ticket(user, room.code)

        tampered = ticket[:-2] + ("A" if ticket[-1] != "A" else "B")
        assert read_ticket(tampered) is None


@pytest.mark.django_db(transaction=True)
class TestWebSocketTicketAuth:
    async def test_valid_ticket_receives_welcome(self):
        user = await sync_to_async(User.objects.create_user)(
            username="wsalice", email="wsalice@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="WSCODE01", host=user, name="room")
        ticket = make_ticket(user, room.code)

        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True

        message = await communicator.receive_json_from()
        assert message["type"] == "welcome"
        assert isinstance(message["peer_id"], str)
        assert len(message["peer_id"]) == 32

        await communicator.disconnect()

    async def test_missing_ticket_closes_4401(self):
        user = await sync_to_async(User.objects.create_user)(
            username="wsbob", email="wsbob@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="WSCODE02", host=user, name="room")

        communicator, connected = await connect(room.code, ticket=None)
        assert connected is True  # accepted first, then closed with custom code
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 4401

    async def test_ticket_for_room_a_used_on_room_b_closes_4403(self):
        user = await sync_to_async(User.objects.create_user)(
            username="wscarol", email="wscarol@example.com", password="pass12345!"
        )
        room_a = await sync_to_async(Room.objects.create)(code="ROOMA001", host=user, name="room a")
        room_b = await sync_to_async(Room.objects.create)(code="ROOMB001", host=user, name="room b")
        ticket_for_a = make_ticket(user, room_a.code)

        communicator, connected = await connect(room_b.code, ticket=ticket_for_a)
        assert connected is True
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 4403


@pytest.mark.django_db(transaction=True)
class TestOriginValidation:
    async def test_allowed_origin_succeeds(self):
        user = await sync_to_async(User.objects.create_user)(
            username="originok", email="originok@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="ORIGOK01", host=user, name="room")
        ticket = make_ticket(user, room.code)

        communicator, connected = await connect(room.code, ticket=ticket)  # uses allowed TEST_ORIGIN
        assert connected is True
        await communicator.disconnect()

    async def test_disallowed_origin_rejected(self):
        user = await sync_to_async(User.objects.create_user)(
            username="originbad", email="originbad@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="ORIGBAD1", host=user, name="room")
        ticket = make_ticket(user, room.code)

        _, connected = await connect(room.code, ticket=ticket, origin="http://evil.example")
        assert connected is False

    async def test_missing_origin_rejected(self):
        user = await sync_to_async(User.objects.create_user)(
            username="originno", email="originno@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="ORIGNO01", host=user, name="room")
        ticket = make_ticket(user, room.code)

        _, connected = await connect(room.code, ticket=ticket, origin=None)
        assert connected is False


@pytest.mark.django_db(transaction=True)
class TestParticipantLiveness:
    async def test_ghost_rows_older_than_ttl_do_not_consume_capacity(self):
        from datetime import timedelta

        from django.utils import timezone

        from rooms.models import Participant

        host = await sync_to_async(User.objects.create_user)(
            username="ghosthost", email="ghosthost@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="GHOST001", host=host, name="room")
        stale = timezone.now() - timedelta(seconds=91)

        @sync_to_async
        def make_ghosts():
            for i in range(6):
                u = User.objects.create_user(
                    username=f"ghost{i}", email=f"ghost{i}@example.com", password="pass12345!"
                )
                Participant.objects.create(room=room, user=u, last_seen=stale)

        await make_ghosts()
        ticket = make_ticket(host, room.code)

        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        message = await communicator.receive_json_from()
        assert message["type"] == "welcome"
        await communicator.disconnect()

    async def test_six_fresh_rows_produce_4409(self):
        host = await sync_to_async(User.objects.create_user)(
            username="fullhost", email="fullhost@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="FULL0001", host=host, name="room")

        @sync_to_async
        def fill_room():
            for i in range(6):
                u = User.objects.create_user(
                    username=f"full{i}", email=f"full{i}@example.com", password="pass12345!"
                )
                room.participants.create(user=u)

        await fill_room()
        ticket = make_ticket(host, room.code)

        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 4409

    async def test_ping_returns_pong_and_refreshes_last_seen(self):
        from datetime import timedelta

        from django.utils import timezone

        host = await sync_to_async(User.objects.create_user)(
            username="pinghost", email="pinghost@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="PING0001", host=host, name="room")
        ticket = make_ticket(host, room.code)
        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        welcome = await communicator.receive_json_from()
        assert welcome["type"] == "welcome"

        @sync_to_async
        def stale_participant():
            from rooms.models import Participant

            p = Participant.objects.get(room__code=room.code, left_at__isnull=True)
            old = timezone.now() - timedelta(seconds=80)
            Participant.objects.filter(pk=p.pk).update(last_seen=old)
            return p.pk, old

        pk, old = await stale_participant()
        await communicator.send_json_to({"type": "ping"})
        pong = await communicator.receive_json_from()
        assert pong == {"type": "pong"}

        @sync_to_async
        def current_last_seen():
            from rooms.models import Participant

            return Participant.objects.get(pk=pk).last_seen

        assert await current_last_seen() > old
        await communicator.disconnect()


@pytest.mark.django_db(transaction=True)
class TestMalformedFrames:
    async def test_malformed_frames_survive_and_ping_still_works(self):
        user = await sync_to_async(User.objects.create_user)(
            username="frameuser", email="frameuser@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="FRAME001", host=user, name="room")
        ticket = make_ticket(user, room.code)
        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        welcome = await communicator.receive_json_from()
        assert welcome["type"] == "welcome"

        await communicator.send_input({"type": "websocket.receive", "text": ""})
        await communicator.send_to("{not json")
        await communicator.send_to("[1,2]")
        await communicator.send_json_to({"type": "ping"})

        pong = await communicator.receive_json_from()
        assert pong == {"type": "pong"}
        await communicator.disconnect()

    async def test_binary_frame_closes_1003(self):
        user = await sync_to_async(User.objects.create_user)(
            username="binuser", email="binuser@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="BINARY01", host=user, name="room")
        ticket = make_ticket(user, room.code)
        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        await communicator.receive_json_from()  # welcome

        await communicator.send_to(bytes_data=b"\x00\x01")
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 1003

    async def test_oversized_frame_closes_1009(self):
        from signaling.consumers import MAX_MESSAGE_CHARS

        user = await sync_to_async(User.objects.create_user)(
            username="biguser", email="biguser@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="BIGFRM01", host=user, name="room")
        ticket = make_ticket(user, room.code)
        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        await communicator.receive_json_from()  # welcome

        await communicator.send_to("x" * (MAX_MESSAGE_CHARS + 1))
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 1009


@pytest.mark.django_db(transaction=True)
class TestSignalingProtocol:
    async def test_unknown_room_closes_4404(self):
        user = await sync_to_async(User.objects.create_user)(
            username="notfound", email="notfound@example.com", password="pass12345!"
        )
        ticket = make_ticket(user, "UNKNOWN1")
        communicator, connected = await connect("UNKNOWN1", ticket=ticket)
        assert connected is True
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 4404

    async def test_ended_room_closes_4404(self):
        from rest_framework.test import APIClient

        host = await sync_to_async(User.objects.create_user)(
            username="endedhost", email="endedhost@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="ENDED001", host=host, name="room")

        @sync_to_async
        def end_room():
            client = APIClient()
            client.force_authenticate(user=host)
            assert client.post(f"/api/rooms/{room.code}/end/").status_code == 204

        await end_room()
        ticket = make_ticket(host, room.code)
        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 4404

    async def test_offer_reaches_only_target_peer_and_is_never_echoed(self):
        user = await sync_to_async(User.objects.create_user)(
            username="offerhost", email="offerhost@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="OFFER001", host=user, name="room")
        ticket = make_ticket(user, room.code)

        c1, connected1 = await connect(room.code, ticket=ticket)
        assert connected1 is True
        welcome1 = await c1.receive_json_from()
        peer1 = welcome1["peer_id"]

        c2, connected2 = await connect(room.code, ticket=ticket)
        assert connected2 is True
        joined = await c1.receive_json_from()
        assert joined["type"] == "peer-joined"
        welcome2 = await c2.receive_json_from()
        peer2 = welcome2["peer_id"]

        await c1.send_json_to({"type": "offer", "to": peer2, "data": {"sdp": "v=0"}})
        offer = await c2.receive_json_from()
        assert offer["type"] == "offer"
        assert offer["from"] == peer1
        assert offer["data"] == {"sdp": "v=0"}

        with pytest.raises(asyncio.TimeoutError):
            await c1.receive_json_from(timeout=0.1)

        await safe_disconnect(c1)
        await c2.disconnect()

    async def test_broadcast_reaches_everyone_except_sender(self):
        user = await sync_to_async(User.objects.create_user)(
            username="bcasthost", email="bcasthost@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="BCAST001", host=user, name="room")
        ticket = make_ticket(user, room.code)

        c1, connected1 = await connect(room.code, ticket=ticket)
        assert connected1 is True
        await c1.receive_json_from()  # welcome

        c2, connected2 = await connect(room.code, ticket=ticket)
        assert connected2 is True
        await c1.receive_json_from()  # peer-joined
        welcome2 = await c2.receive_json_from()
        peer2 = welcome2["peer_id"]

        await c2.send_json_to({"type": "chat", "data": "hello"})
        chat = await c1.receive_json_from()
        assert chat["type"] == "chat"
        assert chat["from"] == peer2
        assert chat["data"] == "hello"

        with pytest.raises(asyncio.TimeoutError):
            await c2.receive_json_from(timeout=0.1)

        await c1.disconnect()
        await safe_disconnect(c2)

    async def test_meeting_ended_then_close_4000(self):
        from rest_framework.test import APIClient

        host = await sync_to_async(User.objects.create_user)(
            username="endws", email="endws@example.com", password="pass12345!"
        )
        room = await sync_to_async(Room.objects.create)(code="CLOSE400", host=host, name="room")
        ticket = make_ticket(host, room.code)
        communicator, connected = await connect(room.code, ticket=ticket)
        assert connected is True
        await communicator.receive_json_from()  # welcome

        @sync_to_async
        def end_room():
            client = APIClient()
            client.force_authenticate(user=host)
            assert client.post(f"/api/rooms/{room.code}/end/").status_code == 204

        await end_room()
        msg = await communicator.receive_json_from()
        assert msg["type"] == "meeting-ended"
        close = await communicator.receive_output()
        assert close["type"] == "websocket.close"
        assert close["code"] == 4000
