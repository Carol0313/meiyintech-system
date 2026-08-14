# Grant view_prices to existing customer sub-accounts (backward compatible)

from django.db import migrations


def grant_view_prices(apps, schema_editor):
    CustomerProfile = apps.get_model('accounts', 'CustomerProfile')
    for profile in CustomerProfile.objects.filter(is_main_account=False):
        perms = dict(profile.permissions or {})
        perms['view_prices'] = True
        profile.permissions = perms
        profile.save(update_fields=['permissions'])


def revoke_view_prices(apps, schema_editor):
    CustomerProfile = apps.get_model('accounts', 'CustomerProfile')
    for profile in CustomerProfile.objects.filter(is_main_account=False):
        perms = dict(profile.permissions or {})
        if 'view_prices' in perms:
            perms.pop('view_prices', None)
            profile.permissions = perms
            profile.save(update_fields=['permissions'])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0019_customerprofile_sub_permissions'),
    ]

    operations = [
        migrations.RunPython(grant_view_prices, revoke_view_prices),
    ]
