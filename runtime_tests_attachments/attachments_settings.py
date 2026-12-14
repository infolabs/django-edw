"""
Settings for the Entity attachments (EntityFile / EntityImage / DataMartImage)
dual-mode runtime safety suite.
"""

import atexit
import os
import shutil
import tempfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

_MEDIA_TMP = tempfile.mkdtemp(prefix='edw-attachments-suite-')
atexit.register(shutil.rmtree, _MEDIA_TMP, True)

SECRET_KEY = 'edw-attachments-runtime-suite-not-a-secret'
DEBUG = True
ALLOWED_HOSTS = ['*']

USE_TZ = True
TIME_ZONE = 'UTC'
LANGUAGE_CODE = 'ru'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
        'TEST': {'NAME': ':memory:'},
    },
}

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    }
}

EDW_APP_LABEL = 'edw_attachments'

INSTALLED_APPS = (
    'django.contrib.contenttypes',
    'django.contrib.auth',
    'polymorphic',
    'mptt',
    'easy_thumbnails',
    'filer',
    'rest_framework',
    'edw_attachments_app',
    'edw',
)

MIDDLEWARE = ()

ROOT_URLCONF = 'attachments_urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {'context_processors': []},
    }
]

DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'

MEDIA_ROOT = os.path.join(_MEDIA_TMP, 'public_media')
MEDIA_URL = '/media/'
PRIVATE_MEDIA_ROOT = os.path.join(_MEDIA_TMP, 'private_storage')

FILER_STORAGES = {
    'public': {
        'main': {
            'ENGINE': 'filer.storage.PublicFileSystemStorage',
            'OPTIONS': {
                'location': os.path.join(MEDIA_ROOT, 'filer_public'),
                'base_url': '/media/filer_public/',
            },
            'UPLOAD_TO': 'filer.utils.generate_filename.randomized',
        },
        'thumbnails': {
            'ENGINE': 'filer.storage.PublicFileSystemStorage',
            'OPTIONS': {
                'location': os.path.join(MEDIA_ROOT, 'filer_public_thumbnails'),
                'base_url': '/media/filer_public_thumbnails/',
            },
        },
    },
    'private': {
        'main': {
            'ENGINE': 'filer.storage.PrivateFileSystemStorage',
            'OPTIONS': {
                'location': os.path.join(PRIVATE_MEDIA_ROOT, 'filer_private'),
                'base_url': '/smedia/filer_private/',
            },
            'UPLOAD_TO': 'filer.utils.generate_filename.randomized',
        },
        'thumbnails': {
            'ENGINE': 'filer.storage.PrivateFileSystemStorage',
            'OPTIONS': {
                'location': os.path.join(PRIVATE_MEDIA_ROOT, 'filer_private_thumbnails'),
                'base_url': '/smedia/filer_private_thumbnails/',
            },
        },
    },
}

REST_FRAMEWORK = {
    'PAGE_SIZE': 10,
}
