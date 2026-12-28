import re

from django.db import migrations, models


def preserve_deleted_task_storage(apps, schema_editor):
    Dataset = apps.get_model("tira", "Dataset")
    alias = schema_editor.connection.alias
    for dataset in Dataset.objects.using(alias).filter(default_task__is_deprecated=True).iterator():
        match = re.fullmatch(r"(.+)__DELETED__[1-9][0-9]*", dataset.default_task_id)
        if match:
            dataset.storage_task_id = match.group(1)
            dataset.save(using=alias, update_fields=["storage_task_id"])


class Migration(migrations.Migration):
    dependencies = [
        ("tira", "0056_task_is_deprecated"),
    ]

    operations = [
        migrations.AddField(
            model_name="dataset",
            name="storage_task_id",
            field=models.CharField(default=None, max_length=150, null=True),
        ),
        migrations.RunPython(preserve_deleted_task_storage, migrations.RunPython.noop),
    ]
