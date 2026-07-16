"""Approve a pending customer by phone (merchant onboarding helper)."""

from django.core.management.base import BaseCommand
from django.db import transaction
from decimal import Decimal

from apps.accounts.models import User, CustomerProfile


class Command(BaseCommand):
    help = 'Approve a customer account by phone number'

    def add_arguments(self, parser):
        parser.add_argument('phone', help='Customer phone number')
        parser.add_argument(
            '--credit',
            default='10000',
            help='Credit limit after approval (default 10000)',
        )

    def handle(self, *args, **options):
        phone = options['phone'].strip()
        credit = Decimal(options['credit'])

        try:
            user = User.objects.get(phone=phone, user_type='customer')
        except User.DoesNotExist:
            self.stderr.write(self.style.ERROR(f'Customer not found: {phone}'))
            return

        profile = CustomerProfile.objects.filter(user=user).first()
        if not profile:
            self.stderr.write(self.style.ERROR('CustomerProfile missing'))
            return

        with transaction.atomic():
            profile.registration_status = 'approved'
            profile.credit_limit = credit
            profile.save(update_fields=['registration_status', 'credit_limit'])
            user.is_approved = True
            user.save(update_fields=['is_approved'])

        self.stdout.write(self.style.SUCCESS(
            f'Approved {phone} ({profile.company_name or profile.real_name}) '
            f'credit_limit={credit}'
        ))
