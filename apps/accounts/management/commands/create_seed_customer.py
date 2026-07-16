"""Create or reset a beta/seed customer account (approved, ready to login)."""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import CustomerProfile, Merchant, User
from utils.merchant_context import get_production_merchant
from utils.pricing_tiers import get_tier_by_province


class Command(BaseCommand):
    help = (
        'Create an approved seed customer for beta testing. '
        'Example: python manage.py create_seed_customer --phone 13912345678 '
        '--password Beta123456 --company "Test Co" --province 上海 --city 上海 --real-name 张三'
    )

    def add_arguments(self, parser):
        parser.add_argument('--phone', required=True, help='11-digit mobile number')
        parser.add_argument('--password', required=True, help='Login password (min 6 chars)')
        parser.add_argument(
            '--merchant-invite',
            default='',
            help='Merchant invite code (default: PRODUCTION_MERCHANT_INVITE from .env or newest approved merchant)',
        )
        parser.add_argument('--username', default='', help='Login username (default: phone)')
        parser.add_argument('--company', default='内测客户', help='Company name')
        parser.add_argument('--province', default='上海', help='Province for pricing tier')
        parser.add_argument('--city', default='', help='City')
        parser.add_argument('--real-name', default='', dest='real_name', help='Contact name')
        parser.add_argument(
            '--credit',
            default='50000',
            help='Credit limit after approval (default 50000)',
        )
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Reset password and re-approve if phone already exists',
        )

    def handle(self, *args, **options):
        phone = options['phone'].strip()
        password = options['password']
        if len(phone) != 11 or not phone.isdigit():
            raise CommandError('phone must be 11 digits')
        if len(password) < 6:
            raise CommandError('password must be at least 6 characters')

        invite_code = options['merchant_invite'].strip()
        if not invite_code:
            prod = get_production_merchant()
            if not prod:
                raise CommandError(
                    'No approved merchant found. Pass --merchant-invite or set PRODUCTION_MERCHANT_INVITE in .env'
                )
            invite_code = prod.invite_code

        merchant = Merchant.objects.filter(
            invite_code=invite_code,
            status='approved',
        ).first()
        if not merchant:
            raise CommandError(f'No approved merchant for invite {invite_code}')

        username = (options['username'] or phone).strip()
        credit = Decimal(options['credit'])
        province = options['province'].strip()
        city = (options['city'] or province).strip()
        real_name = options['real_name'].strip() or username

        existing = User.objects.filter(phone=phone, user_type='customer').first()
        if existing and not options['reset']:
            raise CommandError(
                f'Phone {phone} already registered. Use --reset to update password and re-approve.'
            )

        with transaction.atomic():
            if existing:
                user = existing
                if user.user_type != 'customer':
                    raise CommandError(f'Phone {phone} belongs to {user.user_type}, not customer')
                user.username = username
                user.is_active = True
                user.is_approved = True
                user.set_password(password)
                user.save()
                profile = CustomerProfile.objects.filter(user=user).first()
                if not profile:
                    profile = CustomerProfile(user=user)
            else:
                user = User.objects.create_user(
                    phone=phone,
                    username=username,
                    password=password,
                )
                user.user_type = 'customer'
                user.is_approved = True
                user.save(update_fields=['user_type', 'is_approved'])
                profile = CustomerProfile(user=user)

            profile.merchant = merchant
            profile.invite_code = merchant.invite_code
            profile.registration_status = 'approved'
            profile.company_name = options['company']
            profile.province = province
            profile.city = city
            profile.real_name = real_name
            profile.pricing_tier = get_tier_by_province(province)
            profile.credit_limit = credit
            profile.is_main_account = True
            profile.save()

        action = 'Reset' if existing else 'Created'
        self.stdout.write(self.style.SUCCESS(
            f'{action} seed customer {phone} ({profile.company_name}) '
            f'merchant={merchant.name} credit={credit}'
        ))
        self.stdout.write(f'Login: https://www.zhibanhome.com/login/  phone={phone}  password=(as set)')
