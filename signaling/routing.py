from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    re_path(r"^ws/rooms/(?P<code>[A-Za-z0-9_-]{4,40})/$", consumers.RoomConsumer.as_asgi()),
]