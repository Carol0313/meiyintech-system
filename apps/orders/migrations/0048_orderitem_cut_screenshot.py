# Generated for 2026-08-07 — OrderItem 增加手动分切截图字段

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0047_productionphoto_order_item'),
    ]

    operations = [
        migrations.AddField(
            model_name='orderitem',
            name='cut_screenshot',
            field=models.ImageField(
                blank=True, null=True,
                upload_to='cut_screenshots/%Y%m/',
                verbose_name='分切截图',
                help_text='商户在制版文件页手动上传的分切截图',
            ),
        ),
    ]
