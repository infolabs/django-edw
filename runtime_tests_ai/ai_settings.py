"""Settings for the `edw.ai` (Neuro-Symbolic System-One `Laya S1`) runtime safety suite."""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

SECRET_KEY = "edw-ai-runtime-suite-not-a-secret"
DEBUG = True
ALLOWED_HOSTS = ["*"]

USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "ru"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
        "TEST": {"NAME": ":memory:"},
    },
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

EDW_APP_LABEL = "edw_ai_test"

INSTALLED_APPS = (
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.admin",
    "django.contrib.postgres",
    "polymorphic",
    "mptt",
    "rest_framework",
    "edw_ai_app",
    "edw",
)

MIDDLEWARE = (
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
)

ROOT_URLCONF = "ai_urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

REST_FRAMEWORK = {
    "PAGE_SIZE": 10,
}

EDW_AI = {
    "enabled": True,
    "job_model": "edw_ai_test.AIJob",
    "trace_model": "edw_ai_test.AIDecisionTrace",
    "artifact_model": "edw_ai_test.AIModelArtifact",
    "decision_chain": ["stub"],
    "worker_token": "test-worker-secret-token",
    "min_confidence": 0.50,
}

EDW_KNOWLEDGE = {
    "enabled": True,
    "chunk_model": "edw_ai_test.KnowledgeChunk",
    "mode": "auto",
    "scrubber": "edw.ai.scrubbers.DefaultContactScrubber",
}
