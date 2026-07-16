"""
测试专用配置：SQLite 内存库 + 本地文件存储，无需 PostgreSQL / Redis / OSS。
"""
import os

# 必须在 import settings 之前设置，否则生产 fail-closed 校验会失败
os.environ.setdefault(
    'DJANGO_SECRET_KEY',
    'test-secret-key-for-unit-tests-only-32chars!!',
)
os.environ.setdefault('DJANGO_ALLOWED_HOSTS', 'testserver,localhost,127.0.0.1')
os.environ.setdefault('DJANGO_DEBUG', 'False')

from .settings import *  # noqa: E402

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}

EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
DEFAULT_FILE_STORAGE = 'django.core.files.storage.FileSystemStorage'
MEDIA_ROOT = BASE_DIR / 'test_media'

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    }
}

DEBUG = False
ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1', '*']
CANONICAL_HOST = ''
CANONICAL_HOST_ALIASES = frozenset()
USE_HTTPS = False
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.MD5PasswordHasher',
]

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler'},
    },
    'loggers': {
        'django': {'handlers': ['console'], 'level': 'ERROR'},
    },
}

KUAIDI100_KEY = 'test_key'
KUAIDI100_CUSTOMER = 'test_customer'
KUAIDI100_CALLBACK_URL = 'http://test.example.com/webhook/kuaidi100/'

OSS_ACCESS_KEY_ID = 'test'
OSS_ACCESS_KEY_SECRET = 'test'
OSS_BUCKET_NAME = 'test-bucket'
OSS_ENDPOINT = 'oss-cn-hangzhou.aliyuncs.com'
