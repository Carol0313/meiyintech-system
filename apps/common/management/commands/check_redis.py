"""?? Redis ??????????????"""
from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = '?? Redis ????????'

    def handle(self, *args, **options):
        backend = settings.CACHES['default']['BACKEND']
        if 'redis' not in backend.lower():
            self.stdout.write(self.style.WARNING(
                f'??????? {backend}???? Redis?'
                '??? worker ????? REDIS_URL?'
            ))
            return

        key = 'healthcheck:redis'
        cache.set(key, 'ok', 10)
        value = cache.get(key)
        cache.delete(key)

        if value != 'ok':
            self.stderr.write(self.style.ERROR('Redis ???????? REDIS_URL ? redis-server ??'))
            raise SystemExit(1)

        location = settings.CACHES['default'].get('LOCATION', '')
        self.stdout.write(self.style.SUCCESS(f'Redis ?????? ({location})'))
