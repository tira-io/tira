from django.db import migrations


def strip_groups(apps, schema_editor):
    """API keys created before the rule in `tira_api` carry all groups of their owner, e.g. the admin group."""
    Token = apps.get_model("tira_auth", "Token")
    for token in Token.objects.exclude(groups=None):
        groups = [g for g in token.groups if g == "tira_reviewer" or g.startswith(("tira_vm_", "tira_org_"))]
        if groups != token.groups:
            token.groups = groups
            token.save(update_fields=["groups"])


class Migration(migrations.Migration):

    dependencies = [("tira_auth", "0001_initial")]

    operations = [migrations.RunPython(strip_groups, migrations.RunPython.noop)]
