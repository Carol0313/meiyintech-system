# Generated manually for platform-assign registration flow

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0013_enable_lightning_price_references'),
    ]

    operations = [
        migrations.AlterField(
            model_name='customerprofile',
            name='merchant',
            field=models.ForeignKey(
                blank=True,
                help_text='注册后由总平台分配商家；未分配前为空',
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='customers',
                to='accounts.merchant',
                verbose_name='关联商家',
            ),
        ),
    ]
