from django.db import migrations, models


def enable_existing_production_merchant(apps, schema_editor):
    Merchant = apps.get_model('accounts', 'Merchant')
    Merchant.objects.filter(invite_code='M9CCACD').update(
        allow_platform_price_reference=True
    )


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0011_merchant_login_log'),
    ]

    operations = [
        migrations.AddField(
            model_name='merchant',
            name='allow_platform_price_reference',
            field=models.BooleanField(
                default=False,
                help_text='关闭后，商家端和客户下单不会回退显示平台默认价格，必须由商家给客户单独报价。',
                verbose_name='允许使用平台参考价',
            ),
        ),
        migrations.RunPython(
            enable_existing_production_merchant,
            migrations.RunPython.noop,
        ),
    ]
