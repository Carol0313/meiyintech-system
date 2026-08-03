from django.db import migrations


def grant_admin_order_delete(apps, schema_editor):
    """总管理员岗位默认获得删除订单权限。"""
    Role = apps.get_model('accounts', 'Role')
    for role in Role.objects.filter(name='admin'):
        permissions = role.permissions if isinstance(role.permissions, dict) else {}
        permissions['order_delete'] = True
        role.permissions = permissions
        role.save(update_fields=['permissions'])


def revoke_admin_order_delete(apps, schema_editor):
    Role = apps.get_model('accounts', 'Role')
    for role in Role.objects.filter(name='admin'):
        permissions = role.permissions if isinstance(role.permissions, dict) else {}
        if 'order_delete' in permissions:
            permissions.pop('order_delete', None)
            role.permissions = permissions
            role.save(update_fields=['permissions'])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0014_customerprofile_merchant_nullable'),
    ]

    operations = [
        migrations.RunPython(grant_admin_order_delete, revoke_admin_order_delete),
    ]
