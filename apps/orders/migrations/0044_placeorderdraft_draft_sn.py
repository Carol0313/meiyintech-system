from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0043_alter_carving_product_name_labels'),
    ]

    operations = [
        migrations.AddField(
            model_name='placeorderdraft',
            name='draft_sn',
            field=models.CharField(
                blank=True,
                db_index=True,
                default='',
                max_length=30,
                verbose_name='暂定订单号',
            ),
        ),
    ]
