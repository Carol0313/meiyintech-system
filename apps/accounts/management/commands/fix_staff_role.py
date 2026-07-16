"""Fix merchant staff missing role (causes 500 on menu render)."""

from django.core.management.base import BaseCommand

from apps.accounts.models import Role, StaffProfile, User


class Command(BaseCommand):
    help = 'Assign customer_service role to staff profiles with empty role'

    def add_arguments(self, parser):
        parser.add_argument('phone', nargs='?', help='Optional staff phone to fix one user')

    def handle(self, *args, **options):
        phone = (options.get('phone') or '').strip()
        qs = StaffProfile.objects.select_related('user', 'merchant', 'role')
        if phone:
            qs = qs.filter(user__phone=phone, user__user_type='merchant_staff')

        fixed = 0
        for profile in qs:
            if profile.role_id:
                self.stdout.write(
                    f'OK: {profile.user.phone} role={profile.role.name if profile.role else "-"}'
                )
                continue
            role = Role.objects.filter(
                merchant=profile.merchant, name='customer_service',
            ).first()
            if not role:
                role = Role.objects.create(
                    merchant=profile.merchant,
                    name='customer_service',
                    custom_name='客服岗',
                )
                self.stdout.write(f'Created customer_service role for {profile.merchant.name}')
            profile.role = role
            profile.is_active = True
            profile.save(update_fields=['role', 'is_active'])
            profile.user.is_approved = True
            profile.user.is_active = True
            profile.user.save(update_fields=['is_approved', 'is_active'])
            fixed += 1
            self.stdout.write(self.style.SUCCESS(
                f'Fixed {profile.user.phone} -> {role.custom_name or role.name}'
            ))

        if fixed == 0 and not phone:
            self.stdout.write('No staff profiles needed fixing')
