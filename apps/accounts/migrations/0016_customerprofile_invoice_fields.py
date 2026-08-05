# Generated manually

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0015_grant_admin_order_delete'),
    ]

    operations = [
        migrations.AddField(
            model_name='customerprofile',
            name='need_invoice',
            field=models.BooleanField(default=False, verbose_name='是否需要开票'),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='invoice_type',
            field=models.CharField(
                blank=True,
                choices=[('', '不指定'), ('normal', '普票'), ('special', '专票')],
                default='',
                max_length=20,
                verbose_name='发票类型',
            ),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='invoice_title',
            field=models.CharField(blank=True, max_length=200, verbose_name='开票抬头'),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='invoice_tax_no',
            field=models.CharField(blank=True, max_length=50, verbose_name='税号'),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='invoice_address_phone',
            field=models.CharField(blank=True, max_length=200, verbose_name='地址电话'),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='invoice_bank',
            field=models.CharField(blank=True, max_length=200, verbose_name='开户行'),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='invoice_bank_account',
            field=models.CharField(blank=True, max_length=50, verbose_name='账号'),
        ),
    ]
