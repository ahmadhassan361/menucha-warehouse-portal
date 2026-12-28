from django.db import migrations


def backfill(apps, schema_editor):
    """
    Separate the orders a packer actually packed from the ones the import
    sweep closed because they vanished from the website feed.

    A packer always stamps packed_by. The sweep never did, so a packed order
    with no packer is one the website finished with - shipped, delivered,
    picked up, cancelled or refunded - and calling it "packed" was always a
    guess. There are around 9,700 of them, which is why the Packed tab showed
    twelve thousand orders as needing to be closed out.
    """
    Order = apps.get_model('api', 'Order')
    Order.objects.filter(status='packed', packed_by__isnull=True).update(auto_closed=True)


def unbackfill(apps, schema_editor):
    Order = apps.get_model('api', 'Order')
    Order.objects.update(auto_closed=False)


class Migration(migrations.Migration):
    dependencies = [('api', '0023_order_auto_closed_order_nothing_to_ship')]
    operations = [migrations.RunPython(backfill, unbackfill)]
