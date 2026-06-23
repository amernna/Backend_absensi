from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0005_remove_sesiabsensi_dosen_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='sesiabsensi',
            name='mode_kelas',
            field=models.CharField(
                choices=[('OFFLINE', 'Offline'), ('ONLINE', 'Online')],
                default='OFFLINE',
                max_length=10,
            ),
        ),
    ]
