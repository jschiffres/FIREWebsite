from django.db import migrations, models


def classify_existing_plans(apps, schema_editor):
    plans = apps.get_model('lab', 'Scenario').objects.using(schema_editor.connection.alias)
    owners = plans.exclude(owner_id=None).values_list('owner_id', flat=True).distinct()
    for owner in owners.iterator():
        owned = plans.filter(owner_id=owner)
        oldest = owned.order_by('created', 'pk').values_list('pk', flat=True).first()
        owned.exclude(pk=oldest).update(is_alternate=True)


class Migration(migrations.Migration):
    dependencies = [('lab', '0016_household_connections')]
    operations = [
        migrations.AddField('scenario', 'is_alternate', models.BooleanField(default=False)),
        migrations.AddField('scenario', 'simulation_seed', models.PositiveBigIntegerField(null=True, editable=False)),
        migrations.RunPython(classify_existing_plans, migrations.RunPython.noop),
        migrations.AddConstraint('scenario', models.UniqueConstraint(
            fields=['owner'], condition=models.Q(is_alternate=False), name='lab_one_main_plan')),
    ]
