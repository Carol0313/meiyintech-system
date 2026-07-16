"""Remove invalid etching ProductSpec rows (non-magnesium materials)."""

from django.core.management.base import BaseCommand

from apps.products.models import ProductSpec
from utils.pricing_tiers import is_etching_product, ETCHING_MATERIAL


class Command(BaseCommand):
    help = 'Delete etching specs that use materials other than magnesium'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Only print rows that would be deleted',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        to_remove = []
        for spec in ProductSpec.objects.all().order_by('product_name', 'material', 'thickness'):
            if is_etching_product(spec.product_name) and spec.material != ETCHING_MATERIAL:
                to_remove.append(spec)

        if not to_remove:
            self.stdout.write(self.style.SUCCESS('No invalid etching specs found.'))
            return

        for spec in to_remove:
            label = (
                f'{spec.get_product_name_display()} / '
                f'{spec.get_material_display()} / {spec.thickness}mm'
            )
            if dry_run:
                self.stdout.write(f'  would delete: {label} (id={spec.pk})')
            else:
                spec.delete()
                self.stdout.write(f'  deleted: {label} (id={spec.pk})')

        action = 'Would delete' if dry_run else 'Deleted'
        self.stdout.write(self.style.SUCCESS(f'{action} {len(to_remove)} invalid etching spec(s).'))
