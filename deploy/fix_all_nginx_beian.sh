#!/bin/bash
# Patch ALL nginx vhosts for zhibanhome -> gunicorn 8000 + proxy headers.
# Usage: sudo bash deploy/fix_all_nginx_beian.sh
set -euo pipefail

NGINX_BIN="/www/server/nginx/sbin/nginx"
DIRS="/www/server/panel/vhost/nginx /etc/nginx/conf.d /www/server/nginx/conf/vhost"

echo "========== Patch all zhibanhome nginx configs =========="
python3 <<'PY'
import re
from pathlib import Path

dirs = [
    "/www/server/panel/vhost/nginx",
    "/etc/nginx/conf.d",
    "/www/server/nginx/conf/vhost",
]
headers = """
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
"""
static = """
    location /static/ {
        alias /home/magnesium/magnesium_order_platform/staticfiles/;
        expires 7d;
    }
"""
patched = 0
for d in dirs:
    p = Path(d)
    if not p.is_dir():
        continue
    for f in sorted(p.glob("*.conf")):
        text = f.read_text(encoding="utf-8", errors="replace")
        if "zhibanhome" not in text and "magnesium" not in text:
            continue
        orig = text
        text = re.sub(r"127\.0\.0\.1:800[0-9]+", "127.0.0.1:8000", text)
        if "location /static/" not in text and "location /" in text:
            text = text.replace("    location / {", static + "\n    location / {", 1)
        if "X-Forwarded-Proto" not in text and "proxy_pass" in text:
            text = re.sub(
                r"(location\s+/\s*\{[^}]*?proxy_pass[^;]+;)",
                lambda m: m.group(1) + headers if "X-Forwarded-Proto" not in m.group(1) else m.group(1),
                text,
                count=1,
                flags=re.S,
            )
        if text != orig:
            f.write_text(text, encoding="utf-8")
            print("Patched:", f)
            patched += 1
print("Total patched:", patched)
PY

"$NGINX_BIN" -t
"$NGINX_BIN" -s reload
systemctl restart magnesium
sleep 2
echo "Done. Test: https://www.zhibanhome.com/login/ (use www, not bare domain)"
