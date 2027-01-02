from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tira", "0057_dataset_storage_task_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="registration",
            name="display_name",
            field=models.CharField(default=None, max_length=150, null=True),
        ),
    ]
