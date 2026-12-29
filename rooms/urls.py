from django.urls import path

from .views import IceServersView, RoomCreateView, RoomDetailView, RoomEndView, RoomTicketView

urlpatterns = [
    path("", RoomCreateView.as_view()),
    path("ice-servers/", IceServersView.as_view()),  # before <code>/ so it isn't captured
    path("<str:code>/", RoomDetailView.as_view()),
    path("<str:code>/ticket/", RoomTicketView.as_view()),
    path("<str:code>/end/", RoomEndView.as_view()),
]