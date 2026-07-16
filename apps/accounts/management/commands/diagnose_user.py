"""Diagnose why a user cannot log in."""

from django.contrib.auth import authenticate
from django.core.management.base import BaseCommand

from apps.accounts.models import User, CustomerProfile


class Command(BaseCommand):
    help = 'Diagnose login issues for a user by phone or username'

    def add_arguments(self, parser):
        parser.add_argument('login_id', help='Phone number or username')
        parser.add_argument(
            '--password',
            default='',
            help='Optional: test password (only run on server, do not share output)',
        )

    def handle(self, *args, **options):
        login_id = options['login_id'].strip()
        password = options.get('password') or ''

        user = User.objects.filter(phone=login_id, user_type='customer').first()
        if not user:
            user = User.objects.filter(username=login_id, user_type='customer').first()

        if not user:
            self.stdout.write(self.style.ERROR(f'NOT FOUND: no user with phone/username = {login_id!r}'))
            return

        profile = CustomerProfile.objects.filter(user=user).first()

        self.stdout.write('=== User ===')
        self.stdout.write(f'  id: {user.id}')
        self.stdout.write(f'  phone: {user.phone!r}')
        self.stdout.write(f'  username: {user.username!r}')
        self.stdout.write(f'  user_type: {user.user_type}')
        self.stdout.write(f'  is_active: {user.is_active}')
        self.stdout.write(f'  is_approved: {user.is_approved}')

        if profile:
            self.stdout.write('=== CustomerProfile ===')
            self.stdout.write(f'  company: {profile.company_name!r}')
            self.stdout.write(f'  registration_status: {profile.registration_status}')
            self.stdout.write(f'  merchant: {profile.merchant.name}')

        if password:
            auth_user = authenticate(username=user.phone, password=password)
            if auth_user:
                self.stdout.write(self.style.SUCCESS('  password: OK'))
            else:
                self.stdout.write(self.style.ERROR('  password: WRONG'))

        self.stdout.write('')
        if not user.is_approved or (profile and profile.registration_status != 'approved'):
            self.stdout.write(self.style.WARNING(
                'BLOCKED: account pending merchant approval.\n'
                'Merchant login -> Member list -> Pending -> Approve (fill pricing).'
            ))
        elif not user.phone:
            self.stdout.write(self.style.ERROR('BLOCKED: phone is empty in database.'))
        else:
            self.stdout.write(self.style.SUCCESS('Account looks OK for login (phone + password).'))
