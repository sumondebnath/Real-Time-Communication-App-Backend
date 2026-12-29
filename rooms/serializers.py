from rest_framework import serializers

from .models import Room


class RoomCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    passcode = serializers.CharField(max_length=64, required=False, allow_blank=True)


class RoomSerializer(serializers.ModelSerializer):
    host = serializers.CharField(source="host.username", read_only=True)
    has_passcode = serializers.BooleanField(read_only=True)
    participant_count = serializers.SerializerMethodField()

    class Meta:
        model = Room
        fields = ("code", "name", "host", "has_passcode", "is_active", "participant_count", "created_at")

    # def get_participant_count(self, obj):
    #     return obj.participants.filter(left_at__isnull=True).count()

    def get_participant_count(self, obj):
        return obj.participants.active().count()


class RoomPublicSerializer(serializers.ModelSerializer):
    """Limited room metadata for non-hosts (has_passcode drives the passcode prompt)."""

    has_passcode = serializers.BooleanField(read_only=True)

    class Meta:
        model = Room
        fields = ("code", "has_passcode", "is_active")