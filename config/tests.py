import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def run_settings_import(env_overrides, code="import config.settings"):
    env = os.environ.copy()
    env.update(env_overrides)
    # Explicit empty values stop load_dotenv() from restoring local .env values.
    for name in ("DEBUG", "SECRET_KEY", "ALLOWED_HOSTS", "DATABASE_URL", "REDIS_URL", "CORS_ALLOWED_ORIGINS"):
        env.setdefault(name, "")
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
    )


def test_settings_import_with_debug_true_and_no_secret_key():
    result = run_settings_import(
        {"DEBUG": "True", "SECRET_KEY": ""},
        "import config.settings as s; print(s.DEBUG, s.SECRET_KEY)",
    )
    assert result.returncode == 0, result.stderr
    assert "True dev-only-insecure-key" in result.stdout


def test_production_validation_reports_all_missing_vars():
    result = run_settings_import(
        {
            "DEBUG": "False",
            "SECRET_KEY": "test-secret-value",
            "ALLOWED_HOSTS": "",
            "DATABASE_URL": "",
            "REDIS_URL": "",
            "CORS_ALLOWED_ORIGINS": "",
        }
    )
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    for name in ("ALLOWED_HOSTS", "DATABASE_URL", "REDIS_URL", "CORS_ALLOWED_ORIGINS"):
        assert name in result.stderr


def test_production_settings_when_all_required_vars_set():
    result = run_settings_import(
        {
            "DEBUG": "False",
            "SECRET_KEY": "test-secret-value",
            "ALLOWED_HOSTS": "example.com",
            "DATABASE_URL": "sqlite:///:memory:",
            "REDIS_URL": "redis://localhost:6379/0",
            "CORS_ALLOWED_ORIGINS": "https://example.com",
        },
        "import config.settings as s; print(s.SECURE_PROXY_SSL_HEADER, s.SECURE_SSL_REDIRECT, s.CHANNEL_LAYERS['default']['BACKEND'])",
    )
    assert result.returncode == 0, result.stderr
    assert "('HTTP_X_FORWARDED_PROTO', 'https') True channels_redis.core.RedisChannelLayer" in result.stdout


def test_api_docs_cover_rest_routes_and_close_codes():
    import accounts.urls
    import rooms.urls
    from signaling import consumers

    doc = (BASE_DIR / "docs" / "API.md").read_text()
    for prefix, module in (("/api/auth/", accounts.urls), ("/api/rooms/", rooms.urls)):
        for pattern in module.urlpatterns:
            route = prefix + str(pattern.pattern).replace("<str:code>", "<code>")
            assert route in doc
    for code in (
        consumers.CLOSE_UNAUTHENTICATED,
        consumers.CLOSE_FORBIDDEN,
        consumers.CLOSE_NOT_FOUND,
        consumers.CLOSE_FULL,
        consumers.CLOSE_MEETING_ENDED,
        1003,
        1009,
    ):
        assert f"| `{code}` |" in doc
