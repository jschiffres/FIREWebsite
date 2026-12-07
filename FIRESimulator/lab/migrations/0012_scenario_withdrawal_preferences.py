from django.db import migrations, models

ORDERS = [('standard', 'Cash, taxable, then retirement accounts'),
          ('deferred_first', 'Tax-deferred accounts first (smaller RMDs later)')]


class Migration(migrations.Migration):
    dependencies = [
        ('lab', '0011_scenario_share_token'),
    ]

    operations = [
        migrations.AddField(
            model_name='scenario',
            name='pre_fi_order',
            field=models.CharField(choices=ORDERS, default='standard', max_length=16),
        ),
        migrations.AddField(
            model_name='scenario',
            name='withdrawal_order',
            field=models.CharField(choices=ORDERS, default='standard', max_length=16),
        ),
        migrations.AddField(
            model_name='scenario',
            name='rmds',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='scenario',
            name='rmd_age',
            field=models.PositiveSmallIntegerField(default=75),
        ),
    ]
