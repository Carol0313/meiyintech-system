"""Diagnose GET /login/ and merchant staff login state."""

from django.core.management.base import BaseCommand
from django.test import Client

from apps.accounts.models import Role, StaffProfile, User
from apps.accounts.user_utils import safe_get_related


class Command(BaseCommand):
    help = 'Diagnose login page and staff account state (run on server as magnesium user)'

    def add_arguments(self, parser):
        parser.add_argument('phone', nargs='?', default='13982567152', help='Staff phone to inspect')
        parser.add_argument(
            '--host', default='www.zhibanhome.com', help='HTTP_HOST for test client',
        )

    def handle(self, *args, **options):
        phone = (options['phone'] or '').strip()
        host = (options['host'] or 'www.zhibanhome.com').strip()
        client = Client(HTTP_HOST=host)

        self.stdout.write('=== GET /login/ ===')
        response = client.get('/login/')
        self.stdout.write(f'status={response.status_code}')
        if response.status_code >= 500:
            self.stdout.write(self.style.ERROR('FAIL login GET'))
            self.stdout.write(response.content[:500].decode('utf-8', errors='replace'))
        else:
            self.stdout.write(self.style.SUCCESS('OK login GET'))

        self.stdout.write('')
        self.stdout.write(f'=== users with phone {phone} ===')
        for user in User.objects.filter(phone=phone):
            self.stdout.write(
                f'  id={user.pk} type={user.user_type} approved={user.is_approved} '
                f'active={user.is_active} username={user.username}'
            )
            if user.user_type == 'merchant_staff':
                staff = safe_get_related(user, 'staff_profile')
                if staff:
                    role_name = staff.role.name if staff.role else None
                    self.stdout.write(
                        f'    staff merchant={staff.merchant.name} role={role_name} '
                        f'active={staff.is_active}'
                    )
                else:
                    self.stdout.write(self.style.WARNING('    staff_profile MISSING'))

        self.stdout.write('')
        self.stdout.write('=== POST login merchant portal (wrong password) ===')
        staff = User.objects.filter(phone=phone, user_type='merchant_staff').first()
        if staff:
            response = client.post('/login/', {
                'username': phone,
                'password': 'WRONG_PASSWORD_TEST',
                'portal': 'merchant',
            })
            self.stdout.write(f'wrong password status={response.status_code}')
            if response.status_code >= 500:
                self.stdout.write(self.style.ERROR('FAIL login POST'))
            else:
                self.stdout.write(self.style.SUCCESS('OK login POST (expected auth failure)'))

            self.stdout.write('')
            self.stdout.write('=== GET /merchant/ dashboard render as staff ===')
            client.force_login(staff)
            dashboard = client.get('/merchant/')
            self.stdout.write(f'merchant dashboard status={dashboard.status_code}')
            if dashboard.status_code >= 500:
                self.stdout.write(self.style.ERROR('FAIL merchant dashboard'))
                self.stdout.write(dashboard.content[:500].decode('utf-8', errors='replace'))
            elif dashboard.status_code == 200:
                self.stdout.write(self.style.SUCCESS('OK merchant dashboard'))
            else:
                self.stdout.write(f'redirect/other status={dashboard.status_code}')
        else:
            self.stdout.write(self.style.WARNING(f'No merchant_staff user for phone {phone}'))

        self.stdout.write('')
        self.stdout.write('Tip: fix missing role with: python manage.py fix_staff_role', phone)
