"""从 JSON 批量注册已审核客户账号（含默认收货地址）。

用法（生产）：
  cd /www/wwwroot/zhibanhome
  source venv/bin/activate
  set -a && source .env && set +a
  python manage.py bulk_register_customers deploy/batch_customers_20260812.json --password '123456a'
"""

import json
from decimal import Decimal
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Address, CustomerProfile, Merchant, User
from apps.accounts.user_utils import phone_taken_for_type, suggest_username
from utils.merchant_context import get_production_merchant
from utils.pricing_tiers import get_tier_by_province


class Command(BaseCommand):
    help = 'Bulk register approved customer accounts from a JSON file'

    def add_arguments(self, parser):
        parser.add_argument('json_path', help='Path to JSON list of customers')
        parser.add_argument('--password', required=True, help='Initial login password for all accounts')
        parser.add_argument(
            '--merchant-invite',
            default='',
            help='Merchant invite code (default: PRODUCTION_MERCHANT_INVITE / production merchant)',
        )
        parser.add_argument(
            '--credit',
            default='0',
            help='Credit limit for new accounts (default 0)',
        )
        parser.add_argument(
            '--skip-existing',
            action='store_true',
            help='Skip phones that already exist instead of failing',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Validate only, do not write',
        )

    def handle(self, *args, **options):
        path = Path(options['json_path'])
        if not path.is_file():
            raise CommandError(f'File not found: {path}')

        password = options['password']
        if len(password) < 6:
            raise CommandError('password must be at least 6 characters')

        try:
            rows = json.loads(path.read_text(encoding='utf-8'))
        except Exception as exc:
            raise CommandError(f'Invalid JSON: {exc}') from exc
        if not isinstance(rows, list) or not rows:
            raise CommandError('JSON must be a non-empty list')

        invite_code = (options['merchant_invite'] or '').strip()
        if invite_code:
            merchant = Merchant.objects.filter(invite_code=invite_code, status='approved').first()
        else:
            merchant = get_production_merchant()
        if not merchant:
            raise CommandError('No approved merchant found; pass --merchant-invite')

        credit = Decimal(str(options['credit']))
        created, skipped, errors = [], [], []

        for i, row in enumerate(rows, start=1):
            phone = str(row.get('phone') or '').strip()
            company = str(row.get('company_name') or '').strip()
            real_name = str(row.get('real_name') or company).strip()
            province = str(row.get('province') or '').strip()
            city = str(row.get('city') or province).strip()
            try:
                if len(phone) != 11 or not phone.isdigit():
                    raise CommandError(f'invalid phone: {phone}')
                if not company:
                    raise CommandError('company_name required')
                if not province:
                    raise CommandError('province required')

                if phone_taken_for_type(phone, 'customer'):
                    if options['skip_existing']:
                        skipped.append(phone)
                        self.stdout.write(self.style.WARNING(f'[{i}] skip existing {phone}'))
                        continue
                    raise CommandError(f'phone already registered: {phone}')

                if options['dry_run']:
                    created.append(phone)
                    self.stdout.write(f'[{i}] dry-run OK {phone} {company}')
                    continue

                with transaction.atomic():
                    username = suggest_username(phone, 'customer', row.get('username') or phone)
                    user = User.objects.create_user(
                        username=username,
                        phone=phone,
                        password=password,
                        user_type='customer',
                        is_approved=True,
                    )
                    profile = CustomerProfile.objects.create(
                        user=user,
                        merchant=merchant,
                        invite_code=merchant.invite_code,
                        registration_status='approved',
                        company_name=company,
                        province=province,
                        city=city,
                        real_name=real_name,
                        pricing_tier=get_tier_by_province(province),
                        credit_limit=credit,
                        is_main_account=True,
                    )
                    detail = (
                        str(row.get('detail') or '').strip()
                        or str(row.get('address_full') or '').strip()
                    )
                    if detail:
                        Address.objects.create(
                            user=user,
                            contact_name=real_name,
                            phone=phone,
                            province=province,
                            city=city,
                            district=str(row.get('district') or '').strip(),
                            town=str(row.get('town') or '').strip(),
                            village=str(row.get('village') or '').strip(),
                            detail=detail,
                            is_default=True,
                        )
                created.append(phone)
                self.stdout.write(self.style.SUCCESS(
                    f'[{i}] created {phone} | {company} | {real_name} | tier={profile.pricing_tier}'
                ))
            except Exception as exc:
                msg = f'[{i}] FAIL {phone or "?"}: {exc}'
                errors.append(msg)
                self.stdout.write(self.style.ERROR(msg))

        self.stdout.write('')
        self.stdout.write(
            f'Done. merchant={merchant.name}({merchant.invite_code}) '
            f'created={len(created)} skipped={len(skipped)} errors={len(errors)}'
        )
        if errors and not options['dry_run']:
            raise CommandError(f'{len(errors)} row(s) failed')
