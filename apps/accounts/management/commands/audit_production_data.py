# -*- coding: utf-8 -*-
"""Audit merchants, orders, users. Diagnose missing production merchant."""

from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.db.models import Count

from apps.accounts.models import Merchant, StaffProfile
from apps.orders.models import Order

# ASCII-safe names (unicode escapes avoid server encoding issues)
PRODUCTION_MERCHANT_NAME = '\u95ea\u7535\u5236\u7248'  # lightning plate merchant
TEST_MERCHANT_NAME = '\u6d4b\u8bd5\u5546\u5bb6'  # test merchant


class Command(BaseCommand):
    help = 'List merchants/orders; use --restore to bind production merchant M9CCACD'

    def add_arguments(self, parser):
        parser.add_argument(
            '--restore',
            action='store_true',
            help='Fix/create production merchant M9CCACD and bind 13800138000',
        )

    def handle(self, *args, **options):
        User = get_user_model()

        self.stdout.write('=== Merchants ===')
        for m in Merchant.objects.all().order_by('-created_at'):
            oc = m.orders.filter(is_submitted=True).count()
            cc = m.customers.count()
            admin = m.admin_user.phone if m.admin_user else '-'
            self.stdout.write(
                f'  {m.name} | {m.invite_code} | status={m.status} | '
                f'admin={admin} | orders={oc} | customers={cc}'
            )

        total_orders = Order.objects.filter(is_submitted=True).count()
        self.stdout.write(f'\n=== Submitted orders total: {total_orders} ===')
        self.stdout.write('(If this number is ~60, your business data is SAFE in PostgreSQL.)')

        from apps.products.models import ProductSpec
        from apps.orders.models import OrderItem

        spec_total = ProductSpec.objects.count()
        spec_active = ProductSpec.objects.filter(is_active=True).count()
        spec_preset = ProductSpec.objects.filter(is_platform_preset=True).count()
        item_total = OrderItem.objects.count()
        self.stdout.write('\n=== Products (specs) ===')
        self.stdout.write(f'  product_specs total: {spec_total}')
        self.stdout.write(f'  active: {spec_active} | platform_preset: {spec_preset}')
        self.stdout.write(f'  order_items (lines on orders): {item_total}')
        if spec_total:
            self.stdout.write('  sample specs:')
            for s in ProductSpec.objects.order_by('product_name', 'material', 'thickness')[:8]:
                self.stdout.write(
                    f'    {s.get_product_name_display()} | {s.get_material_display()} | '
                    f'{s.thickness}mm | price={s.unit_price} | active={s.is_active}'
                )

        self.stdout.write('\n=== Key users ===')
        for phone in ('13800138000', '13800000000'):
            u = User.objects.filter(phone=phone).first()
            if not u:
                self.stdout.write(f'  {phone}: NOT FOUND')
                continue
            mm = getattr(u, 'managed_merchant', None)
            sp = getattr(u, 'staff_profile', None)
            self.stdout.write(
                f'  {phone} | type={u.user_type} | '
                f'managed={mm.invite_code if mm else "-"} | '
                f'staff={sp.merchant.invite_code if sp and sp.merchant else "-"}'
            )

        if not options['restore']:
            self.stdout.write('\nAdd --restore to fix production merchant binding (does NOT delete orders).')
            return

        self.stdout.write('\n=== Restore binding (no data deletion) ===')
        user = User.objects.filter(phone='13800138000').first()
        if not user:
            self.stderr.write(self.style.ERROR('13800138000 not found'))
            return

        real = Merchant.objects.filter(invite_code='M9CCACD').first()
        test = Merchant.objects.filter(invite_code='MA1B2C3').first()

        if not real:
            top = (
                Order.objects.filter(is_submitted=True)
                .values('merchant_id')
                .annotate(c=Count('id'))
                .order_by('-c')
                .first()
            )
            if top and top['merchant_id']:
                candidate = Merchant.objects.filter(pk=top['merchant_id']).exclude(
                    invite_code='MA1B2C3'
                ).first()
                if not candidate:
                    candidate = Merchant.objects.filter(pk=top['merchant_id']).first()
                if candidate:
                    real = candidate
                    real.invite_code = 'M9CCACD'
                    if real.name in (TEST_MERCHANT_NAME, ''):
                        real.name = PRODUCTION_MERCHANT_NAME
                    real.status = 'approved'
                    real.annual_fee_paid = True
                    real.save()
                    self.stdout.write(f'Rebound merchant with most orders -> {real.name}')

            if not real:
                real = Merchant.objects.create(
                    name=PRODUCTION_MERCHANT_NAME,
                    invite_code='M9CCACD',
                    status='approved',
                    annual_fee_paid=True,
                    allow_platform_price_reference=True,
                )
                self.stdout.write(f'Created {PRODUCTION_MERCHANT_NAME} (M9CCACD)')

        if test and test.admin_user_id:
            test.admin_user = None
            test.save(update_fields=['admin_user'])

        real.admin_user = user
        real.status = 'approved'
        real.annual_fee_paid = True
        real.allow_platform_price_reference = True
        real.save()

        if test:
            StaffProfile.objects.filter(merchant=test).update(merchant=real)

        self.stdout.write(self.style.SUCCESS(
            f'OK: {real.name} ({real.invite_code}) orders='
            f'{real.orders.filter(is_submitted=True).count()} customers={real.customers.count()}'
        ))
