from django.db import migrations


LIGHTNING_MERCHANT_INVITES = ['M9CCACD', 'M3AAA95']


def enable_lightning_merchants(apps, schema_editor):
    Merchant = apps.get_model('accounts', 'Merchant')
    Merchant.objects.filter(invite_code__in=LIGHTNING_MERCHANT_INVITES).update(
        allow_platform_price_reference=True
    )


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0012_merchant_allow_platform_price_reference'),
    ]

    operations = [
        migrations.RunPython(
            enable_lightning_merchants,
            migrations.RunPython.noop,
        ),
    ]
