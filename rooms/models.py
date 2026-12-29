from django.conf import settings
from datetime import timedelta
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone

PARTICIPANT_TTL = timedelta(seconds=90)


class Room(models.Model):
    code = models.CharField(max_length=40, unique=True, editable=False)
    name = models.CharField(max_length=100, blank=True)
    host = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="hosted_rooms")
    passcode_hash = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def has_passcode(self):
        return bool(self.passcode_hash)

    def set_passcode(self, raw):
        self.passcode_hash = make_password(raw)

    def check_passcode(self, raw):
        return check_password(raw, self.passcode_hash)

    def __str__(self):
        return self.code



class ParticipantQuerySet(models.QuerySet):
    def active(self):
        return self.filter(left_at__isnull=True, last_seen__gte=timezone.now() - PARTICIPANT_TTL)



class Participant(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    joined_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)

    objects = ParticipantQuerySet.as_manager()

    class Meta:
        indexes = [models.Index(fields=["room", "left_at", "last_seen"])]