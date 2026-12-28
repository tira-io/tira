from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tira", "0055_dockersoftwareautomaticreview"),
    ]

    operations = [
        migrations.AddField(
            model_name="task",
            name="is_deprecated",
            field=models.BooleanField(default=False),
        ),
    ]
