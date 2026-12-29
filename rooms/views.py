from django.utils import timezone
import secrets

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from signaling.tickets import make_ticket

from .models import Room
from .serializers import RoomCreateSerializer, RoomPublicSerializer, RoomSerializer


def generate_code():
    while True:
        code = secrets.token_urlsafe(8)  # letters, digits, "-" and "_" only
        if not Room.objects.filter(code=code).exists():
            return code


class RoomCreateView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "room_create"
    MAX_ACTIVE_ROOMS_PER_HOST = 10

    def post(self, request):
        if Room.objects.filter(host=request.user, is_active=True).count() >= self.MAX_ACTIVE_ROOMS_PER_HOST:
            return Response({"detail": "Too many active rooms. End one first."}, status=429)
        
        serializer = RoomCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        room = Room(host=request.user, name=data.get("name", ""), code=generate_code())
        if data.get("passcode"):
            room.set_passcode(data["passcode"])
        room.save()
        return Response(RoomSerializer(room).data, status=201)


class RoomDetailView(APIView):
    def get(self, request, code):
        room = get_object_or_404(Room, code=code, is_active=True)
        if room.host_id == request.user.id:
            return Response(RoomSerializer(room).data)
        return Response(RoomPublicSerializer(room).data)


class RoomTicketView(APIView):
    """Checks room + passcode, then issues a 30-second WebSocket ticket."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "ticket"

    def post(self, request, code):
        room = get_object_or_404(Room, code=code, is_active=True)
        is_host = room.host_id == request.user.id
        if room.has_passcode and not is_host:
            if not room.check_passcode(str(request.data.get("passcode", ""))):
                return Response({"detail": "Invalid passcode."}, status=403)
        return Response({"ticket": make_ticket(request.user, room.code)})



class RoomEndView(APIView):
    def post(self, request, code):
        room = get_object_or_404(Room, code=code, is_active=True)
        if room.host_id != request.user.id:
            return Response({"detail": "Only the host can end the meeting."}, status=403)
        room.is_active = False
        room.save(update_fields=["is_active"])
        room.participants.filter(left_at__isnull=True).update(left_at=timezone.now())
        async_to_sync(get_channel_layer().group_send)(f"room_{room.code}", {"type": "room.closed"})
        return Response(status=204)


class IceServersView(APIView):
    """STUN always; TURN only if configured. Credentials never live in the frontend."""

    def get(self, request):
        servers = [{"urls": "stun:stun.l.google.com:19302"}]
        if settings.TURN_URLS and settings.TURN_USERNAME:
            servers.append(
                {
                    "urls": settings.TURN_URLS,
                    "username": settings.TURN_USERNAME,
                    "credential": settings.TURN_CREDENTIAL,
                }
            )
        return Response({"iceServers": servers})
