# Generated manually for customer sub-account permissions

from django.db import migrations, models


def grant_existing_subaccounts_full_perms(apps, schema_editor):
    CustomerProfile = apps.get_model('accounts', 'CustomerProfile')
    full = {
        'place_order': True,
        'view_orders': True,
        'manage_addresses': True,
        'frame_tool': True,
        'view_statements': True,
    }
    for profile in CustomerProfile.objects.filter(is_main_account=False):
        profile.permissions = full
        profile.save(update_fields=['permissions'])


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0018_rename_accounts_me_merchant_9a514c_idx_accounts_me_merchan_0f1363_idx_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='customerprofile',
            name='permissions',
            field=models.JSONField(blank=True, default=dict, verbose_name='子账号权限'),
        ),
        migrations.RunPython(grant_existing_subaccounts_full_perms, noop),
    ]
