from io import BytesIO
from django.test import TestCase
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from datetime import timedelta
from rest_framework.test import APIClient
from django.core.files.base import ContentFile
from PIL import Image
from .models import User, Prodi, Mahasiswa, Dosen, MataKuliah, Kelas, LokasiAbsensi, SesiAbsensi, Kehadiran, AuditLog, PengajuanAbsensi, Notifikasi


def make_test_png():
    buffer = BytesIO()
    Image.new('RGB', (1, 1), color='white').save(buffer, format='PNG')
    return buffer.getvalue()


class AttendancePermissionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.prodi = Prodi.objects.create(kode_prodi='IF-S1', nama_prodi='Informatika')
        self.mhs_user = User.objects.create_user(
            username='mhs1',
            password='password123',
            role='MHS',
            first_name='Mahasiswa',
            last_name='Satu',
        )
        self.other_user = User.objects.create_user(
            username='mhs2',
            password='password123',
            role='MHS',
        )
        self.dosen_user = User.objects.create_user(
            username='dsn1',
            password='password123',
            role='Dosen',
        )
        self.mahasiswa = Mahasiswa.objects.create(user=self.mhs_user, nim='221013015', prodi=self.prodi)
        self.other_mahasiswa = Mahasiswa.objects.create(user=self.other_user, nim='221013016', prodi=self.prodi)
        self.dosen = Dosen.objects.create(user=self.dosen_user, nidn='12345')
        self.matkul = MataKuliah.objects.create(kode='IF101', nama='Big Data', semester=6)
        self.kelas = Kelas.objects.create(mata_kuliah=self.matkul, dosen=self.dosen, nama_kelas='TI-6A')
        self.kelas.mahasiswa_terdaftar.add(self.mahasiswa)
        self.sesi = SesiAbsensi.objects.create(kelas=self.kelas, is_open=True)
        self.lokasi = LokasiAbsensi.objects.create(
            nama='Lab Komputer',
            latitude=-0.249512,
            longitude=100.627465,
            radius_toleransi=40.0,
        )

    def test_register_face_requires_authentication(self):
        response = self.client.post('/api/register-face/', {'nim': self.mahasiswa.nim, 'image': 'invalid'}, format='json')

        self.assertEqual(response.status_code, 401)

    def test_register_face_rejects_other_student_nim(self):
        self.client.force_authenticate(user=self.other_user)

        response = self.client.post('/api/register-face/', {'nim': self.mahasiswa.nim, 'image': 'invalid'}, format='json')

        self.assertEqual(response.status_code, 403)

    def test_dosen_endpoint_rejects_mahasiswa(self):
        self.client.force_authenticate(user=self.mhs_user)

        response = self.client.get('/api/dosen/monitoring/')

        self.assertEqual(response.status_code, 403)

    def test_verify_attendance_rejects_unregistered_student_before_face_check(self):
        self.client.force_authenticate(user=self.other_user)

        response = self.client.post(
            '/api/verify-attendance/',
            {'sesi_id': self.sesi.id, 'image': 'invalid'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_verify_attendance_rejects_duplicate_before_face_check(self):
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=self.sesi, status='HADIR')
        self.client.force_authenticate(user=self.mhs_user)

        response = self.client.post(
            '/api/verify-attendance/',
            {'sesi_id': self.sesi.id, 'image': 'invalid'},
            format='json',
        )

        self.assertEqual(response.status_code, 409)

    def test_offline_attendance_requires_location_before_face_check(self):
        self.sesi.mode_kelas = 'OFFLINE'
        self.sesi.save()
        self.client.force_authenticate(user=self.mhs_user)

        response = self.client.post(
            '/api/verify-attendance/',
            {'sesi_id': self.sesi.id, 'image': 'invalid'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error'], 'Lokasi wajib dikirim untuk kelas offline.')

    def test_online_attendance_skips_location_check(self):
        self.sesi.mode_kelas = 'ONLINE'
        self.sesi.save()
        self.client.force_authenticate(user=self.mhs_user)

        response = self.client.post(
            '/api/verify-attendance/',
            {'sesi_id': self.sesi.id, 'image': 'invalid'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertNotEqual(response.data['error'], 'Lokasi wajib dikirim untuk kelas offline.')

    def test_student_profile_photo_upload_is_saved_to_mahasiswa_record(self):
        self.client.force_authenticate(user=self.mhs_user)
        upload = SimpleUploadedFile('student.png', make_test_png(), content_type='image/png')

        response = self.client.put('/api/profile/', {'foto_profil': upload}, format='multipart')

        self.assertEqual(response.status_code, 200)
        self.mahasiswa.refresh_from_db()
        self.assertTrue(self.mahasiswa.foto_profil.name.startswith('profil/'))
        self.assertIsNotNone(response.data['foto_profil'])

    def test_lecturer_profile_photo_upload_is_saved_to_dosen_record(self):
        self.client.force_authenticate(user=self.dosen_user)
        upload = SimpleUploadedFile('lecturer.png', make_test_png(), content_type='image/png')

        response = self.client.put('/api/profile/', {'foto_profil': upload}, format='multipart')

        self.assertEqual(response.status_code, 200)
        self.dosen.refresh_from_db()
        self.dosen_user.refresh_from_db()
        self.assertTrue(self.dosen.foto_profil.name.startswith('profil/dosen/'))
        self.assertFalse(bool(self.dosen_user.avatar))
        self.assertIsNotNone(response.data['foto_profil'])

    def test_verify_attendance_rejects_expired_open_session(self):
        self.sesi.mode_kelas = 'ONLINE'
        self.sesi.is_open = True
        self.sesi.waktu_selesai = timezone.now() - timedelta(minutes=1)
        self.sesi.save()
        self.client.force_authenticate(user=self.mhs_user)

        response = self.client.post(
            '/api/verify-attendance/',
            {'sesi_id': self.sesi.id, 'image': 'invalid'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error'], 'Sesi absensi sudah berakhir.')
        self.sesi.refresh_from_db()
        self.assertFalse(self.sesi.is_open)

    def test_dosen_session_action_writes_audit_log(self):
        self.client.force_authenticate(user=self.dosen_user)

        response = self.client.post(
            '/api/dosen/monitoring/',
            {'sesi_id': self.sesi.id, 'action': 'CLOSE'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            AuditLog.objects.filter(
                actor=self.dosen_user,
                action='CLOSE_SESSION',
                sesi_absensi=self.sesi,
            ).exists()
        )

    def test_dosen_can_fetch_active_attendance_locations(self):
        self.client.force_authenticate(user=self.dosen_user)

        response = self.client.get('/api/dosen/lokasi/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['nama'], self.lokasi.nama)

    def test_schedule_creation_uses_selected_location_geofence(self):
        self.client.force_authenticate(user=self.dosen_user)

        response = self.client.post(
            '/api/dosen/schedule/',
            {
                'class_id': self.kelas.id,
                'pertemuan_ke': 2,
                'tanggal': '2026-06-16',
                'jam_mulai': '08:00',
                'jam_selesai': '10:00',
                'ruangan': 'Manual Room',
                'lokasi_id': self.lokasi.id,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        sesi = SesiAbsensi.objects.get(kelas=self.kelas, pertemuan_ke=2)
        self.assertEqual(sesi.lokasi_absensi, self.lokasi)
        self.assertEqual(sesi.ruangan, self.lokasi.nama)
        self.assertEqual(sesi.latitude_pusat, self.lokasi.latitude)
        self.assertEqual(sesi.longitude_pusat, self.lokasi.longitude)
        self.assertEqual(sesi.radius_toleransi, self.lokasi.radius_toleransi)

    def test_report_period_filters_visible_sessions(self):
        now = timezone.now()
        old_sesi = SesiAbsensi.objects.create(
            kelas=self.kelas,
            pertemuan_ke=2,
            waktu_mulai=now - timedelta(days=40),
        )
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=self.sesi, status='HADIR')
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=old_sesi, status='HADIR')
        self.client.force_authenticate(user=self.dosen_user)

        week_response = self.client.get(f'/api/dosen/report/?course_id={self.kelas.id}&period=week')
        semester_response = self.client.get(f'/api/dosen/report/?course_id={self.kelas.id}&period=semester')

        self.assertEqual(week_response.status_code, 200)
        self.assertEqual(semester_response.status_code, 200)
        self.assertEqual(len(week_response.data['summary']['logs']), 1)
        self.assertEqual(len(semester_response.data['summary']['logs']), 2)

    def test_report_counts_izin_and_sakit_as_fulfilled_attendance(self):
        self.kelas.mahasiswa_terdaftar.add(self.other_mahasiswa)
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=self.sesi, status='IZIN')
        Kehadiran.objects.create(mahasiswa=self.other_mahasiswa, sesi_absensi=self.sesi, status='SAKIT')
        self.client.force_authenticate(user=self.dosen_user)

        response = self.client.get(f'/api/dosen/report/?course_id={self.kelas.id}&period=week')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['summary']['logs'][0]['present'], 2)
        self.assertEqual(response.data['summary']['logs'][0]['absent'], 0)
        self.assertEqual(response.data['summary']['overallRate'], 100)
        self.assertEqual(response.data['rekap'][0]['persentase'], 6)

    def test_mahasiswa_can_submit_izin_request_with_parent_signature(self):
        self.client.force_authenticate(user=self.mhs_user)
        signature = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC'
        surat_izin = SimpleUploadedFile('surat-izin.pdf', b'PDF izin', content_type='application/pdf')

        response = self.client.post(
            '/api/pengajuan-absensi/',
            {
                'sesi_id': self.sesi.id,
                'jenis': 'IZIN',
                'alasan': 'Keperluan keluarga',
                'surat_izin': surat_izin,
                'ttd_orang_tua': signature,
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['status'], 'MENUNGGU')
        self.assertTrue(Notifikasi.objects.filter(dosen=self.dosen, judul='Pengajuan Baru').exists())

    def test_mahasiswa_cannot_submit_request_when_attendance_exists(self):
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=self.sesi, status='HADIR')
        self.client.force_authenticate(user=self.mhs_user)
        signature = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC'
        surat_izin = SimpleUploadedFile('surat-izin.pdf', b'PDF izin', content_type='application/pdf')

        response = self.client.post(
            '/api/pengajuan-absensi/',
            {
                'sesi_id': self.sesi.id,
                'jenis': 'IZIN',
                'alasan': 'Keperluan keluarga',
                'surat_izin': surat_izin,
                'ttd_orang_tua': signature,
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, 409)

    def test_dosen_can_approve_pengajuan_and_create_attendance_status(self):
        pengajuan = PengajuanAbsensi.objects.create(
            mahasiswa=self.mahasiswa,
            sesi_absensi=self.sesi,
            jenis='IZIN',
            alasan='Keperluan keluarga',
            surat_izin=SimpleUploadedFile('surat-izin.pdf', b'PDF izin', content_type='application/pdf'),
            ttd_orang_tua=ContentFile(b'ttd', name='ttd.png'),
        )
        self.client.force_authenticate(user=self.dosen_user)

        response = self.client.post(
            '/api/dosen/pengajuan-absensi/',
            {'pengajuan_id': pengajuan.id, 'action': 'APPROVE'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        pengajuan.refresh_from_db()
        self.assertEqual(pengajuan.status, 'DISETUJUI')
        self.assertTrue(
            Kehadiran.objects.filter(
                mahasiswa=self.mahasiswa,
                sesi_absensi=self.sesi,
                status='IZIN',
            ).exists()
        )

    def test_dosen_approval_does_not_overwrite_existing_attendance(self):
        pengajuan = PengajuanAbsensi.objects.create(
            mahasiswa=self.mahasiswa,
            sesi_absensi=self.sesi,
            jenis='IZIN',
            alasan='Keperluan keluarga',
            surat_izin=SimpleUploadedFile('surat-izin.pdf', b'PDF izin', content_type='application/pdf'),
            ttd_orang_tua=ContentFile(b'ttd', name='ttd.png'),
        )
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=self.sesi, status='HADIR')
        self.client.force_authenticate(user=self.dosen_user)

        response = self.client.post(
            '/api/dosen/pengajuan-absensi/',
            {'pengajuan_id': pengajuan.id, 'action': 'APPROVE'},
            format='json',
        )

        self.assertEqual(response.status_code, 409)
        self.assertTrue(Kehadiran.objects.filter(mahasiswa=self.mahasiswa, sesi_absensi=self.sesi, status='HADIR').exists())

    def test_report_separates_same_course_different_classes(self):
        third_user = User.objects.create_user(username='mhs3', password='password123', role='MHS')
        third_mahasiswa = Mahasiswa.objects.create(user=third_user, nim='221013017', prodi=self.prodi)
        kelas_b = Kelas.objects.create(mata_kuliah=self.matkul, dosen=self.dosen, nama_kelas='TI-6B')
        kelas_b.mahasiswa_terdaftar.add(third_mahasiswa)
        sesi_b = SesiAbsensi.objects.create(kelas=kelas_b, pertemuan_ke=1)
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=self.sesi, status='HADIR')
        Kehadiran.objects.create(mahasiswa=third_mahasiswa, sesi_absensi=sesi_b, status='SAKIT')
        self.client.force_authenticate(user=self.dosen_user)

        list_response = self.client.get('/api/dosen/report/')
        kelas_a_response = self.client.get(f'/api/dosen/report/?course_id={self.kelas.id}&period=semester')
        kelas_b_response = self.client.get(f'/api/dosen/report/?course_id={kelas_b.id}&period=semester')

        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(len(list_response.data), 2)
        self.assertEqual(kelas_a_response.status_code, 200)
        self.assertEqual(kelas_b_response.status_code, 200)
        self.assertEqual(kelas_a_response.data['metadata']['kelas'], 'TI-6A')
        self.assertEqual(kelas_b_response.data['metadata']['kelas'], 'TI-6B')
        self.assertEqual(kelas_a_response.data['rekap'][0]['nim'], self.mahasiswa.nim)
        self.assertEqual(kelas_b_response.data['rekap'][0]['nim'], third_mahasiswa.nim)

    def test_history_groups_courses_and_orders_sessions_from_first_meeting(self):
        now = timezone.now()
        sesi_tiga = SesiAbsensi.objects.create(
            kelas=self.kelas,
            pertemuan_ke=3,
            waktu_mulai=now + timedelta(days=3),
        )
        sesi_dua = SesiAbsensi.objects.create(
            kelas=self.kelas,
            pertemuan_ke=2,
            waktu_mulai=now + timedelta(days=2),
        )
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=sesi_tiga, status='IZIN')
        Kehadiran.objects.create(mahasiswa=self.mahasiswa, sesi_absensi=sesi_dua, status='HADIR')
        self.client.force_authenticate(user=self.mhs_user)

        response = self.client.get('/api/history/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['mata_kuliah'], self.matkul.nama)
        self.assertEqual(
            [item['pertemuan_ke'] for item in response.data[0]['pertemuan']],
            [1, 2, 3],
        )
        self.assertEqual(response.data[0]['pertemuan'][1]['status'], 'HADIR')
        self.assertEqual(response.data[0]['pertemuan'][2]['status'], 'IZIN')

# Create your tests here.
