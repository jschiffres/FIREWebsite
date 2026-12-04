from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('lab', '0009_scenario_sample_data'),
    ]

    operations = [
        migrations.AlterField(
            model_name='scenario',
            name='name',
            field=models.CharField(default='My Plan', max_length=60),
        ),
    ]
