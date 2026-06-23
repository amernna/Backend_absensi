# Generated manually for lecturer notifications.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0012_pengajuanabsensi'),
    ]

    operations = [
        migrations.AlterField(
            model_name='notifikasi',
            name='mahasiswa',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='notifikasi', to='attendance.mahasiswa'),
        ),
        migrations.AddField(
            model_name='notifikasi',
            name='dosen',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='notifikasi', to='attendance.dosen'),
        ),
    ]
