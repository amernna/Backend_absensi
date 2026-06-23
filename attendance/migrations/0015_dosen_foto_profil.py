from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0014_update_auditlog_schedule_actions'),
    ]

    operations = [
        migrations.AddField(
            model_name='dosen',
            name='foto_profil',
            field=models.ImageField(blank=True, null=True, upload_to='profil/dosen/'),
        ),
    ]
