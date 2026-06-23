# Generated manually for schedule update/delete audit labels.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0013_notifikasi_dosen_nullable'),
    ]

    operations = [
        migrations.AlterField(
            model_name='auditlog',
            name='action',
            field=models.CharField(choices=[('OPEN_SESSION', 'Open Session'), ('CLOSE_SESSION', 'Close Session'), ('SET_MODE', 'Set Mode'), ('INVALIDATE_ATTENDANCE', 'Invalidate Attendance'), ('UPDATE_ATTENDANCE_STATUS', 'Update Attendance Status'), ('CREATE_SCHEDULE', 'Create Schedule'), ('UPDATE_SCHEDULE', 'Update Schedule'), ('DELETE_SCHEDULE', 'Delete Schedule')], max_length=40),
        ),
    ]
