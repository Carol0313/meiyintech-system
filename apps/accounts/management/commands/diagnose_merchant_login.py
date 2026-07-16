"""Show which merchant a user resolves to after login (debug merchant routing)."""

from django.core.management.base import BaseCommand

from apps.accounts.models import User
from utils.merchant_context import get_production_merchant, resolve_merchant_for_user


class Command(BaseCommand):
    help = 'Diagnose merchant login routing for a phone number'

    def add_arguments(self, parser):
        parser.add_argument('phone', help='User phone number')

    def handle(self, *args, **options):
        phone = options['phone'].strip()
        user = User.objects.filter(phone=phone).first()
        if not user:
            self.stderr.write(self.style.ERROR(f'User not found: {phone}'))
            return

        managed = getattr(user, 'managed_merchant', None)
        staff = getattr(user, 'staff_profile', None)
        resolved = resolve_merchant_for_user(user)
        prod = get_production_merchant()

        self.stdout.write(f'phone={phone} user_type={user.user_type} is_approved={user.is_approved}')
        if managed:
            self.stdout.write(
                f'managed_merchant: {managed.name} invite={managed.invite_code} id={managed.pk}'
            )
        else:
            self.stdout.write('managed_merchant: (none)')
        if staff:
            self.stdout.write(
                f'staff_profile.merchant: {staff.merchant.name} invite={staff.merchant.invite_code}'
            )
        self.stdout.write(
            f'resolve_merchant_for_user -> '
            f'{resolved.name if resolved else None} '
            f'invite={resolved.invite_code if resolved else "-"}'
        )
        self.stdout.write(
            f'get_production_merchant -> '
            f'{prod.name if prod else None} invite={prod.invite_code if prod else "-"}'
        )
        if managed and resolved and managed.pk != resolved.pk:
            self.stdout.write(self.style.ERROR(
                'MISMATCH: login will NOT use managed_merchant (check merchant_context.py on server)'
            ))
        elif resolved:
            self.stdout.write(self.style.SUCCESS('Routing looks consistent'))
