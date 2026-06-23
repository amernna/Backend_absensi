from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0006_sesiabsensi_mode_kelas'),
    ]

    operations = [
        migrations.AlterField(
            model_name='sesiabsensi',
            name='latitude_pusat',
            field=models.FloatField(default=-0.249512),
        ),
        migrations.AlterField(
            model_name='sesiabsensi',
            name='longitude_pusat',
            field=models.FloatField(default=100.627465),
        ),
    ]
