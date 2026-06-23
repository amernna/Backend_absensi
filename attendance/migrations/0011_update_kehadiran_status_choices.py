# Generated manually on 2026-06-17

from django.db import migrations, models


def migrate_alfa_to_mangkir(apps, schema_editor):
    Kehadiran = apps.get_model('attendance', 'Kehadiran')
    Kehadiran.objects.filter(status='ALFA').update(status='MANGKIR')


def migrate_mangkir_to_alfa(apps, schema_editor):
    Kehadiran = apps.get_model('attendance', 'Kehadiran')
    Kehadiran.objects.filter(status='MANGKIR').update(status='ALFA')


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0010_lokasiabsensi_sesiabsensi_lokasi_absensi'),
    ]

    operations = [
        migrations.RunPython(migrate_alfa_to_mangkir, migrate_mangkir_to_alfa),
        migrations.AlterField(
            model_name='kehadiran',
            name='status',
            field=models.CharField(
                choices=[
                    ('HADIR', 'Hadir'),
                    ('TERLAMBAT', 'Terlambat'),
                    ('IZIN', 'Izin'),
                    ('SAKIT', 'Sakit'),
                    ('MANGKIR', 'Mangkir'),
                ],
                default='HADIR',
                max_length=15,
            ),
        ),
    ]
