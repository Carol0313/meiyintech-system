from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('merchant_platform', '0004_alter_factory_code'),
    ]

    operations = [
        migrations.AddField(
            model_name='factory',
            name='description',
            field=models.TextField(
                blank=True,
                help_text='如产能方向、主要版类等，供生产人员核对',
                verbose_name='工厂说明',
            ),
        ),
    ]
