import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

User = get_user_model()


@pytest.mark.django_db
class TestAuthFlow:
    def test_register_login_me(self):
        client = APIClient()
        reg = client.post(
            "/api/auth/register/",
            {"username": "alice", "email": "alice@example.com", "password": "StrongPass123!"},
            format="json",
        )
        assert reg.status_code == 201

        login = client.post(
            "/api/auth/login/",
            {"username": "alice", "password": "StrongPass123!"},
            format="json",
        )
        assert login.status_code == 200
        assert "access" in login.data
        assert "refresh" in login.data

        client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        me = client.get("/api/auth/me/")
        assert me.status_code == 200
        assert me.data["username"] == "alice"

    def test_logout_blacklists_refresh_token(self):
        user = User.objects.create_user(username="bob", email="bob@example.com", password="StrongPass123!")
        client = APIClient()
        login = client.post("/api/auth/login/", {"username": "bob", "password": "StrongPass123!"}, format="json")
        assert login.status_code == 200
        refresh = login.data["refresh"]

        client.force_authenticate(user=user)
        logout = client.post("/api/auth/logout/", {"refresh": refresh}, format="json")
        assert logout.status_code == 204

        refresh_resp = client.post("/api/auth/refresh/", {"refresh": refresh}, format="json")
        assert refresh_resp.status_code == 401

    def test_logout_with_garbage_or_missing_body_returns_400(self):
        user = User.objects.create_user(username="carol", email="carol@example.com", password="StrongPass123!")
        client = APIClient()
        client.force_authenticate(user=user)

        missing = client.post("/api/auth/logout/", {}, format="json")
        assert missing.status_code == 400
        assert missing.data["detail"] == "Invalid refresh token."

        garbage = client.post("/api/auth/logout/", {"refresh": "not-a-token"}, format="json")
        assert garbage.status_code == 400
        assert garbage.data["detail"] == "Invalid refresh token."

    def test_refresh_rotation_blacklists_old_refresh_token(self):
        User.objects.create_user(username="dave", email="dave@example.com", password="StrongPass123!")
        client = APIClient()
        login = client.post("/api/auth/login/", {"username": "dave", "password": "StrongPass123!"}, format="json")
        assert login.status_code == 200

        old_refresh = login.data["refresh"]
        rotated = client.post("/api/auth/refresh/", {"refresh": old_refresh}, format="json")
        assert rotated.status_code == 200
        assert "refresh" in rotated.data
        assert rotated.data["refresh"] != old_refresh

        old_again = client.post("/api/auth/refresh/", {"refresh": old_refresh}, format="json")
        assert old_again.status_code == 401

    def test_duplicate_email_case_insensitive_rejected(self):
        User.objects.create_user(username="first", email="Same@Example.com", password="StrongPass123!")
        client = APIClient()
        resp = client.post(
            "/api/auth/register/",
            {"username": "second", "email": "same@example.com", "password": "StrongPass123!"},
            format="json",
        )
        assert resp.status_code == 400
        assert "email" in resp.data

    def test_weak_password_rejected(self):
        client = APIClient()
        resp = client.post(
            "/api/auth/register/",
            {"username": "weak", "email": "weak@example.com", "password": "123"},
            format="json",
        )
        assert resp.status_code == 400
        assert "password" in resp.data

    def test_me_with_shared_auth_client_fixture(self, auth_client, user):
        resp = auth_client.get("/api/auth/me/")
        assert resp.status_code == 200
        assert resp.data == {"id": user.pk, "username": user.username, "email": user.email}
