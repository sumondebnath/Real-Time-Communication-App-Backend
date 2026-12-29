import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from rooms.models import Room

User = get_user_model()


@pytest.mark.django_db
class TestRoomEnd:
    def test_host_can_end_room(self):
        host = User.objects.create_user(username="host", email="host@example.com", password="pass12345!")
        room = Room.objects.create(code="ENDROOM1", host=host, name="room")
        client = APIClient()
        client.force_authenticate(user=host)

        resp = client.post(f"/api/rooms/{room.code}/end/")

        assert resp.status_code == 204
        room.refresh_from_db()
        assert room.is_active is False

    def test_non_host_cannot_end_room(self):
        host = User.objects.create_user(username="host2", email="host2@example.com", password="pass12345!")
        other = User.objects.create_user(username="other", email="other@example.com", password="pass12345!")
        room = Room.objects.create(code="ENDROOM2", host=host, name="room")
        client = APIClient()
        client.force_authenticate(user=other)

        resp = client.post(f"/api/rooms/{room.code}/end/")

        assert resp.status_code == 403
        room.refresh_from_db()
        assert room.is_active is True


@pytest.mark.django_db
class TestParticipantLiveness:
    def test_ending_room_closes_participant_rows(self):
        host = User.objects.create_user(username="host3", email="host3@example.com", password="pass12345!")
        guest = User.objects.create_user(username="guest3", email="guest3@example.com", password="pass12345!")
        room = Room.objects.create(code="ENDROOM3", host=host, name="room")
        p1 = room.participants.create(user=host)
        p2 = room.participants.create(user=guest)
        client = APIClient()
        client.force_authenticate(user=host)

        resp = client.post(f"/api/rooms/{room.code}/end/")

        assert resp.status_code == 204
        p1.refresh_from_db()
        p2.refresh_from_db()
        assert p1.left_at is not None
        assert p2.left_at is not None

    def test_serializer_count_matches_active_definition(self):
        from datetime import timedelta

        from django.utils import timezone
        from rooms.serializers import RoomSerializer

        host = User.objects.create_user(username="host4", email="host4@example.com", password="pass12345!")
        ghost_user = User.objects.create_user(username="ghost", email="ghost@example.com", password="pass12345!")
        room = Room.objects.create(code="ENDROOM4", host=host, name="room")
        room.participants.create(user=host)
        room.participants.create(
            user=ghost_user,
            last_seen=timezone.now() - timedelta(seconds=91),
        )

        assert RoomSerializer(room).data["participant_count"] == room.participants.active().count() == 1

    def test_cleanup_participants_command_closes_open_rows(self):
        from django.core.management import call_command

        host = User.objects.create_user(username="host5", email="host5@example.com", password="pass12345!")
        room = Room.objects.create(code="ENDROOM5", host=host, name="room")
        p = room.participants.create(user=host)

        call_command("cleanup_participants")

        p.refresh_from_db()
        assert p.left_at is not None


@pytest.mark.django_db
class TestRoomCreationLimits:
    def test_eleventh_active_room_rejected(self):
        host = User.objects.create_user(username="capHost", email="caphost@example.com", password="pass12345!")
        client = APIClient()
        client.force_authenticate(user=host)

        for i in range(10):
            resp = client.post("/api/rooms/", {"name": f"room {i}"}, format="json")
            assert resp.status_code == 201

        eleventh = client.post("/api/rooms/", {"name": "room 11"}, format="json")
        assert eleventh.status_code == 429
        assert "Too many active rooms" in eleventh.data["detail"]

    def test_room_create_throttle_returns_429_after_limit(self, monkeypatch):
        from django.core.cache import cache
        from rest_framework.throttling import ScopedRateThrottle

        cache.clear()
        monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {**ScopedRateThrottle.THROTTLE_RATES, "room_create": "2/min"})
        host = User.objects.create_user(username="throttleHost", email="throttle@example.com", password="pass12345!")
        client = APIClient()
        client.force_authenticate(user=host)

        assert client.post("/api/rooms/", {"name": "r1"}, format="json").status_code == 201
        assert client.post("/api/rooms/", {"name": "r2"}, format="json").status_code == 201
        assert client.post("/api/rooms/", {"name": "r3"}, format="json").status_code == 429


@pytest.mark.django_db
class TestRoomDetailExposure:
    def test_host_sees_full_details_and_guest_sees_limited_metadata(self):
        host = User.objects.create_user(username="detailHost", email="detailhost@example.com", password="pass12345!")
        guest = User.objects.create_user(username="detailGuest", email="detailguest@example.com", password="pass12345!")
        room = Room.objects.create(code="DETAIL01", host=host, name="secret meeting")
        room.set_passcode("secret")
        room.save(update_fields=["passcode_hash"])

        host_client = APIClient()
        host_client.force_authenticate(user=host)
        host_resp = host_client.get(f"/api/rooms/{room.code}/")
        assert host_resp.status_code == 200
        assert set(host_resp.data) == {
            "code", "name", "host", "has_passcode", "is_active", "participant_count", "created_at"
        }
        assert host_resp.data["name"] == "secret meeting"
        assert host_resp.data["has_passcode"] is True

        guest_client = APIClient()
        guest_client.force_authenticate(user=guest)
        guest_resp = guest_client.get(f"/api/rooms/{room.code}/")
        assert guest_resp.status_code == 200
        assert guest_resp.data == {"code": "DETAIL01", "has_passcode": True, "is_active": True}

    def test_unauthenticated_detail_returns_401(self):
        host = User.objects.create_user(username="detailHost2", email="detailhost2@example.com", password="pass12345!")
        room = Room.objects.create(code="DETAIL02", host=host, name="room")
        resp = APIClient().get(f"/api/rooms/{room.code}/")
        assert resp.status_code == 401


@pytest.mark.django_db
class TestRoomApiContract:
    def test_create_with_and_without_passcode(self, auth_client):
        plain = auth_client.post("/api/rooms/", {}, format="json")
        assert plain.status_code == 201
        assert plain.data["has_passcode"] is False
        assert plain.data["is_active"] is True

        protected = auth_client.post("/api/rooms/", {"name": "Private", "passcode": "secret"}, format="json")
        assert protected.status_code == 201
        assert protected.data["has_passcode"] is True
        assert protected.data["name"] == "Private"
        assert "passcode" not in protected.data

    def test_passcode_enforced_for_guests_but_not_host(self, auth_client):
        room_resp = auth_client.post("/api/rooms/", {"passcode": "secret"}, format="json")
        code = room_resp.data["code"]

        guest = User.objects.create_user(username="passGuest", email="passguest@example.com", password="pass12345!")
        guest_client = APIClient()
        guest_client.force_authenticate(user=guest)

        bad = guest_client.post(f"/api/rooms/{code}/ticket/", {"passcode": "wrong"}, format="json")
        assert bad.status_code == 403
        good = guest_client.post(f"/api/rooms/{code}/ticket/", {"passcode": "secret"}, format="json")
        assert good.status_code == 200
        assert "ticket" in good.data

        host_ticket = auth_client.post(f"/api/rooms/{code}/ticket/", {}, format="json")
        assert host_ticket.status_code == 200
        assert "ticket" in host_ticket.data

    def test_ended_room_returns_404_on_detail(self, auth_client):
        code = auth_client.post("/api/rooms/", {}, format="json").data["code"]
        assert auth_client.get(f"/api/rooms/{code}/").status_code == 200
        assert auth_client.post(f"/api/rooms/{code}/end/").status_code == 204
        assert auth_client.get(f"/api/rooms/{code}/").status_code == 404

    def test_ice_servers_returns_stun(self, auth_client):
        resp = auth_client.get("/api/rooms/ice-servers/")
        assert resp.status_code == 200
        assert resp.data["iceServers"] == [{"urls": "stun:stun.l.google.com:19302"}]
