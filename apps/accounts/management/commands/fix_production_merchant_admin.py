"""Ensure production merchant admin is bound to the real merchant, not the test merchant."""

from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.db.models import Count, Q

from apps.accounts.models import Merchant, StaffProfile
from utils.merchant_context import (
    LEGACY_PRODUCTION_INVITE,
    TEST_MERCHANT_INVITE,
    get_production_merchant,
)

PRODUCTION_ADMIN_PHONE = '13800138000'


class Command(BaseCommand):
    help = 'Bind 13800138000 to real merchant (M9CCACD) and detach from test merchant'

    def _find_production_merchant(self):
        real = get_production_merchant()
        if real:
            return real

        real = Merchant.objects.filter(invite_code=LEGACY_PRODUCTION_INVITE).first()
        if real:
            return real

        real = (
            Merchant.objects.exclude(invite_code=TEST_MERCHANT_INVITE)
            .annotate(order_count=Count('orders', filter=Q(orders__is_submitted=True)))
            .order_by('-order_count', '-created_at')
            .first()
        )
        if not real:
            return None

        self.stdout.write(self.style.WARNING(
            f'{LEGACY_PRODUCTION_INVITE} not found; using merchant with most orders: {real.name} ({real.invite_code})'
        ))
        if real.invite_code != LEGACY_PRODUCTION_INVITE:
            pass  # do not overwrite invite codes automatically
        return real

    def handle(self, *args, **options):
        User = get_user_model()
        user = User.objects.filter(phone=PRODUCTION_ADMIN_PHONE).first()
        if not user:
            self.stderr.write(self.style.ERROR(f'User {PRODUCTION_ADMIN_PHONE} not found'))
            return

        real = self._find_production_merchant()
        if not real:
            self.stderr.write(self.style.ERROR('No production merchant found in database'))
            self.stdout.write('All merchants:')
            for m in Merchant.objects.all():
                oc = m.orders.filter(is_submitted=True).count()
                self.stdout.write(
                    f'  {m.name} | {m.invite_code} | orders={oc} | customers={m.customers.count()}'
                )
            return

        test = Merchant.objects.filter(invite_code=TEST_MERCHANT_INVITE).first()

        if test and test.admin_user_id:
            old_phone = test.admin_user.phone if test.admin_user else test.admin_user_id
            test.admin_user = None
            test.save(update_fields=['admin_user'])
            self.stdout.write(f'Removed admin from test merchant {TEST_MERCHANT_INVITE} (was {old_phone})')

        real.admin_user = user
        real.allow_platform_price_reference = True
        real.save(update_fields=['admin_user', 'allow_platform_price_reference'])

        if test:
            moved = StaffProfile.objects.filter(merchant=test).update(merchant=real)
            if moved:
                self.stdout.write(f'Moved {moved} staff profiles to {real.name}')

        user.refresh_from_db()
        bound = getattr(user, 'managed_merchant', None)
        order_count = real.orders.filter(is_submitted=True).count()
        customer_count = real.customers.count()

        self.stdout.write(self.style.SUCCESS(
            f'Bound {PRODUCTION_ADMIN_PHONE} -> {real.name} ({real.invite_code})'
        ))
        self.stdout.write(
            f'User managed_merchant: {bound.name if bound else None} / {bound.invite_code if bound else "-"}'
        )
        self.stdout.write(f'Orders: {order_count} | Customers: {customer_count}')

        if test:
            self.stdout.write(
                f'Test merchant {test.name} ({TEST_MERCHANT_INVITE}) customers: {test.customers.count()}'
            )
