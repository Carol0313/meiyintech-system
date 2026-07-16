from django.db import migrations


def grant_customer_service_design_layout(apps, schema_editor):
    Role = apps.get_model('accounts', 'Role')
    for role in Role.objects.filter(name='customer_service'):
        permissions = role.permissions if isinstance(role.permissions, dict) else {}
        permissions['design_layout'] = True
        role.permissions = permissions
        role.save(update_fields=['permissions'])


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0009_user_phone_unique_per_type'),
    ]

    operations = [
        migrations.RunPython(grant_customer_service_design_layout, noop),
    ]

