from django.db import migrations


def fill(apps, schema_editor):
    from events.catalog import guess_town, normalise_category

    Event = apps.get_model("events", "Event")
    for event in Event.objects.all().only("pk", "category", "venue", "town"):
        category = normalise_category(event.category)
        town = event.town or guess_town(event.venue)
        if category != event.category or town != event.town:
            Event.objects.filter(pk=event.pk).update(category=category, town=town)


class Migration(migrations.Migration):
    dependencies = [
        ("events", "0014_event_featured_rank_event_is_featured_event_town_and_more"),
    ]

    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
