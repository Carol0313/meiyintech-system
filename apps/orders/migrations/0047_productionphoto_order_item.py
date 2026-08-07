# Generated for 2026-08-07 — 制版文件页按行上传成品照片

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0046_unify_decimal_places_one'),
    ]

    operations = [
        migrations.AddField(
            model_name='productionphoto',
            name='order_item',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='finished_photos',
                to='orders.orderitem',
                verbose_name='所属订单明细',
            ),
        ),
        migrations.AlterField(
            model_name='productionphoto',
            name='photo_type',
            field=models.CharField(
                choices=[
                    ('front', '成品正面'),
                    ('inspection', '检测结果'),
                    ('express_receipt', '快递单照片'),
                    ('delivery_photo', '派送照片'),
                    ('production', '生产实物照片'),
                    ('finished', '成品照片'),
                ],
                max_length=20,
                verbose_name='照片类型',
            ),
        ),
    ]
