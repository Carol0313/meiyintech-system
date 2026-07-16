from django.core.management.base import BaseCommand

from apps.products.models import ProductSpec
from utils.pricing_tiers import is_hidden_order_product


class Command(BaseCommand):
    help = 'Deactivate deprecated product specs hidden from order page'

    def handle(self, *args, **options):
        updated = 0
        for spec in ProductSpec.objects.filter(is_active=True):
            if is_hidden_order_product(spec.product_name):
                spec.is_active = False
                spec.save(update_fields=['is_active'])
                updated += 1
                self.stdout.write(
                    f'  deactivated: {spec.product_name} '
                    f'{spec.material} {spec.thickness}'
                )
        self.stdout.write(self.style.SUCCESS(f'Done: {updated} spec(s) deactivated'))
