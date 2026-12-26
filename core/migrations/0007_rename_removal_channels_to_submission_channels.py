from django.db import migrations


def convert_channels(apps, schema_editor):
    Broker = apps.get_model("core", "Broker")
    channel_kinds = {"email", "web_form", "api", "manual"}
    for broker in Broker.objects.all():
        channels = broker.submission_channels
        if not channels:
            continue
        converted = []
        if isinstance(channels, list):
            for entry in channels:
                if isinstance(entry, str):
                    converted.append(
                        {
                            "channel": entry if entry in channel_kinds else "manual",
                            "value": "",
                            "basis": "unknown",
                        }
                    )
                elif isinstance(entry, dict):
                    converted.append(entry)
        if converted != list(broker.submission_channels or []):
            broker.submission_channels = converted
            broker.save(update_fields=["submission_channels"])


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0006_jurisdiction_holiday_calendar_alter_brokerfact_basis"),
    ]

    operations = [
        migrations.RenameField(
            model_name="broker",
            old_name="removal_channels",
            new_name="submission_channels",
        ),
        migrations.RunPython(convert_channels, migrations.RunPython.noop),
    ]
