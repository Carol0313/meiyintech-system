#!/usr/bin/env python3
"""Capture exact 500 traceback on server. Run as magnesium user."""
import os
import sys
import traceback
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
os.chdir(PROJECT)

# load .env same as wsgi.py
env_path = PROJECT / '.env'
if env_path.exists():
    with open(env_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                os.environ[key] = value

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings')

out = PROJECT / 'logs' / '500_debug.txt'
out.parent.mkdir(parents=True, exist_ok=True)

lines = []
lines.append('=== ENV CHECK ===')
for k in ('DB_ENGINE', 'DB_NAME', 'DB_USER', 'DB_HOST', 'REDIS_URL', 'DJANGO_DEBUG'):
    lines.append(f'{k}={os.environ.get(k, "MISSING")}')
pw = os.environ.get('DB_PASSWORD', '')
lines.append(f'DB_PASSWORD len={len(pw)} tail={pw[-4:] if pw else "empty"}')

try:
    import django
    django.setup()
    lines.append('django.setup: OK')

    from django.db import connection
    connection.ensure_connection()
    lines.append('database: OK')

    from django.core.cache import cache
    cache.set('_health', '1', 5)
    cache.get('_health')
    lines.append('redis cache: OK')

    from django.test import Client
    for path in ('/', '/login/', '/register/customer/'):
        c = Client(HTTP_HOST='www.zhibanhome.com', secure=True)
        try:
            r = c.get(path)
            lines.append(f'GET {path} -> {r.status_code}')
            if r.status_code >= 500:
                lines.append(r.content[:800].decode('utf-8', errors='replace'))
        except Exception:
            lines.append(f'GET {path} FAILED:')
            lines.append(traceback.format_exc())

except Exception:
    lines.append('FATAL:')
    lines.append(traceback.format_exc())

text = '\n'.join(lines)
out.write_text(text, encoding='utf-8')
print(text)
print(f'\nSaved to {out}')
