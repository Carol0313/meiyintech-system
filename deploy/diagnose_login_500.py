#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Diagnose GET /login/ and staff user state. Run on server as magnesium user."""
import os
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings')

import django
django.setup()

from django.test import Client
from django.contrib.auth import get_user_model

from apps.accounts.user_utils import safe_get_related

User = get_user_model()


def main():
    phone = sys.argv[1] if len(sys.argv) > 1 else '13982567152'

    print('=== GET /login/ ===')
    c = Client(HTTP_HOST='www.zhibanhome.com')
    r = c.get('/login/')
    print('status', r.status_code)
    if r.status_code >= 500:
        print('FAIL login GET')
        print(r.content[:500])
    else:
        print('OK login GET')

    print('')
    print('=== users with phone', phone, '===')
    for u in User.objects.filter(phone=phone):
        print(
            f'  id={u.pk} type={u.user_type} approved={u.is_approved} '
            f'active={u.is_active} username={u.username}'
        )
        if u.user_type == 'merchant_staff':
            sp = safe_get_related(u, 'staff_profile')
            if sp:
                print(f'    staff merchant={sp.merchant.name} role={sp.role.name if sp.role else None}')
            else:
                print('    staff_profile MISSING')
        if u.user_type == 'customer':
            cp = safe_get_related(u, 'customer_profile')
            if cp:
                print(f'    customer status={cp.registration_status}')

    print('')
    print('=== POST login merchant portal ===')
    staff = User.objects.filter(phone=phone, user_type='merchant_staff').first()
    if staff:
        r2 = c.post('/login/', {
            'username': phone,
            'password': 'WRONG_PASSWORD_TEST',
            'portal': 'merchant',
        })
        print('wrong password status', r2.status_code)
        r3 = c.get('/merchant/')
        print('merchant GET without auth', r3.status_code)

    print('')
    print('=== GET /merchant/ as staff (need password) ===')
    print('Run manually with real password if needed')


if __name__ == '__main__':
    main()
