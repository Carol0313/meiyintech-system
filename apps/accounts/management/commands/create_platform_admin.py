"""Create or reset a platform admin (总平台管理员) account."""

from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model


class Command(BaseCommand):
    help = (
        'Create or reset a platform admin account. '
        'Example: python manage.py create_platform_admin '
        '--phone 13800000001 --password YourSecurePass123'
    )

    def add_arguments(self, parser):
        parser.add_argument('--phone', required=True, help='11-digit mobile number')
        parser.add_argument('--password', required=True, help='Login password (min 6 chars)')
        parser.add_argument('--username', default='', help='Login username (default: phone)')
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Reset password if phone already exists as platform_admin',
        )

    def handle(self, *args, **options):
        User = get_user_model()
        phone = options['phone'].strip()
        password = options['password']

        if len(phone) != 11 or not phone.isdigit():
            raise CommandError('phone must be 11 digits')
        if len(password) < 6:
            raise CommandError('password must be at least 6 characters')

        username = (options['username'] or phone).strip()
        existing = User.objects.filter(phone=phone, user_type='platform_admin').first()

        if existing and not options['reset']:
            raise CommandError(
                f'Platform admin {phone} already exists. Use --reset to update password.'
            )

        if existing:
            user = existing
            user.username = username
            user.is_active = True
            user.is_approved = True
            user.is_staff = True
            user.is_superuser = True
            user.set_password(password)
            user.save()
            action = 'Reset'
        else:
            conflict = User.objects.filter(phone=phone).exclude(user_type='platform_admin').first()
            if conflict:
                self.stdout.write(self.style.WARNING(
                    f'Note: phone {phone} also used by {conflict.user_type} account. '
                    'Login with portal=总平台 to enter platform admin.'
                ))
            user = User.objects.create_user(
                phone=phone,
                username=username,
                password=password,
            )
            user.user_type = 'platform_admin'
            user.is_active = True
            user.is_approved = True
            user.is_staff = True
            user.is_superuser = True
            user.save()
            action = 'Created'

        self.stdout.write(self.style.SUCCESS(
            f'{action} platform admin: phone={phone} username={username}'
        ))
        self.stdout.write('Login: https://www.zhibanhome.com/login/')
        self.stdout.write('  → 登录身份选「总平台」')
        self.stdout.write('  → 登录后进入 /platform/')
