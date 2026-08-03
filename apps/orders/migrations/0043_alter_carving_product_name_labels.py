from django.db import migrations, models


PRODUCT_NAME_CHOICES = [
    ('etching_convex', '凸版（烫金版）'),
    ('etching_concave', '凹版（压纹板）'),
    ('etching_double_sided_magnesium_bump', '凹凸版（双面镁击凸）'),
    ('etching_magnesium_concave_resin_convex', '凹凸版（镁配树脂-击凸）'),
    ('carving_flat_convex', '凸版（烫金）'),
    ('carving_flat_concave', '凹版（压纹）'),
    ('carving_relief_bump_gold', '凹凸版（烫金击凸一体）'),
    ('carving_relief_multi_bump_gold', '凹凸版（浮雕击凸）'),
    ('carving_relief_complex', '凹凸版（浮雕击凹）'),
    ('resin_mold', '树脂版-倒模树脂版'),
    ('resin_water', '树脂版-水洗树脂版'),
    ('film_alignment', '菲林-对位菲林'),
    ('film_uv', '菲林-UV菲林'),
]


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0042_orderitem_emboss_direction_orderitem_emboss_strength'),
    ]

    operations = [
        migrations.AlterField(
            model_name='orderitem',
            name='product_name',
            field=models.CharField(
                choices=PRODUCT_NAME_CHOICES,
                default='etching_convex',
                max_length=50,
                verbose_name='产品名称',
            ),
        ),
    ]
