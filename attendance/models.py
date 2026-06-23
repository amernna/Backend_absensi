from django.db import models
from django.contrib.auth.models import AbstractUser
from django.utils import timezone

# ==========================================
# 1. TABEL USER UTAMA (Untuk Login)
# ==========================================
class User(AbstractUser):
    ROLE_CHOICES = (
        ('Dosen', 'Dosen'),
        ('MHS', 'Mahasiswa'),
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default='MHS')
    phone = models.CharField(max_length=15, blank=True, null=True)
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True)

    def __str__(self):
        return f"{self.get_full_name()} ({self.role})"

# ==========================================
# 2. TABEL PROGRAM STUDI (Master Data)
# ==========================================
class Prodi(models.Model):
    kode_prodi = models.CharField(max_length=10, unique=True, help_text="Contoh: IF-S1")
    nama_prodi = models.CharField(max_length=100, help_text="Contoh: Informatika")
    jenjang = models.CharField(max_length=5, default='S1')

    def __str__(self):
        return f"{self.jenjang} {self.nama_prodi}"

# ==========================================
# 3. TABEL MAHASISWA & DOSEN (Relasi ke User)
# ==========================================
class Mahasiswa(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='mahasiswa_profile')
    nim = models.CharField(max_length=15, unique=True)
    prodi = models.ForeignKey(Prodi, on_delete=models.PROTECT, null=True, blank=True)
    semester = models.IntegerField(default=1)
    no_hp = models.CharField(max_length=15, blank=True, null=True) 
    foto_profil = models.ImageField(upload_to='profil/', blank=True, null=True)
    
    # "Brankas" untuk menyimpan 512 matriks angka hasil ekstraksi FaceNet
    face_embedding = models.JSONField(blank=True, null=True) 

    @property
    def nama(self):
        # Otomatis mengambil nama lengkap dari tabel User untuk views.py
        return self.user.get_full_name() or self.user.username

    def __str__(self):
        return f"{self.nim} - {self.nama}"


class Dosen(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='dosen_profile')
    nidn = models.CharField(max_length=15, unique=True)
    foto_profil = models.ImageField(upload_to='profil/dosen/', blank=True, null=True)

    @property
    def nama(self):
        return self.user.get_full_name() or self.user.username

    def __str__(self):
        return f"{self.nidn} - {self.nama}"

# ==========================================
# 4. TABEL JADWAL & KELAS (KRS)
# ==========================================
class MataKuliah(models.Model):
    kode = models.CharField(max_length=10, unique=True)
    nama = models.CharField(max_length=100)
    semester = models.IntegerField()

    def __str__(self):
        return self.nama


class Kelas(models.Model):
    mata_kuliah = models.ForeignKey(MataKuliah, on_delete=models.CASCADE, related_name='kelas')
    dosen = models.ForeignKey(Dosen, on_delete=models.CASCADE, related_name='kelas_diampu')
    nama_kelas = models.CharField(max_length=50, help_text="Contoh: TI-6A, Sistem Cerdas Pagi")
    
    # Relasi penting untuk mencatat siapa saja yang mengambil kelas ini
    mahasiswa_terdaftar = models.ManyToManyField(Mahasiswa, related_name='kelas_diambil', blank=True)

    def __str__(self):
        return f"{self.nama_kelas} - {self.mata_kuliah.nama}"


class LokasiAbsensi(models.Model):
    nama = models.CharField(max_length=100, unique=True, help_text="Contoh: Lab Komputer, Ruang Kelas A")
    deskripsi = models.CharField(max_length=150, blank=True, null=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    radius_toleransi = models.FloatField(default=50.0, help_text="Radius dalam meter")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['nama']

    def __str__(self):
        return f"{self.nama} ({self.radius_toleransi:g}m)"


class SesiAbsensi(models.Model):
    MODE_KELAS_CHOICES = (
        ('OFFLINE', 'Offline'),
        ('ONLINE', 'Online'),
    )

    kelas = models.ForeignKey(Kelas, on_delete=models.CASCADE, related_name='sesi', null=True, blank=True)
    lokasi_absensi = models.ForeignKey(LokasiAbsensi, on_delete=models.SET_NULL, related_name='sesi', null=True, blank=True)
    
    pertemuan_ke = models.IntegerField(default=1, help_text="Pertemuan ke 1-16")
    waktu_mulai = models.DateTimeField(default=timezone.now) 
    waktu_selesai = models.DateTimeField(null=True, blank=True) 
    ruangan = models.CharField(max_length=50, default="Lab Komputer") 
    is_open = models.BooleanField(default=False) 
    mode_kelas = models.CharField(max_length=10, choices=MODE_KELAS_CHOICES, default='OFFLINE')
    
    # Titik Koordinat Pusat & Radius Geofencing (Default ke area kampus STT Payakumbuh)
    latitude_pusat = models.FloatField(default=-0.249512)
    longitude_pusat = models.FloatField(default=100.627465)
    radius_toleransi = models.FloatField(default=50.0) # Dalam meter

    def __str__(self):
        if self.kelas:
            return f"{self.kelas.nama_kelas} (P-{self.pertemuan_ke}) - Terbuka: {self.is_open}"
        return f"Sesi Tanpa Kelas (P-{self.pertemuan_ke})"

# ==========================================
# 5. TABEL LOG TRANSAKSI ABSEN
# ==========================================
class Kehadiran(models.Model):
    STATUS_CHOICES = (
        ('HADIR', 'Hadir'),
        ('TERLAMBAT', 'Terlambat'),
        ('IZIN', 'Izin'),
        ('SAKIT', 'Sakit'),
        ('MANGKIR', 'Mangkir'),
    )
    mahasiswa = models.ForeignKey(Mahasiswa, on_delete=models.CASCADE, related_name='kehadiran')
    sesi_absensi = models.ForeignKey(SesiAbsensi, on_delete=models.CASCADE, related_name='log_kehadiran')
    waktu_absen = models.DateTimeField(default=timezone.now) 
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='HADIR')
    
    # Bukti verifikasi biometrik dan GPS untuk laporan
    skor_kemiripan_wajah = models.FloatField(null=True, blank=True)
    jarak_geofence = models.FloatField(null=True, blank=True) 
    
    # Ganti nama agar langsung cocok dengan API Pop-up Modal
    foto_absen = models.ImageField(upload_to='captured_scans/', blank=True, null=True) 

    class Meta:
        unique_together = ('mahasiswa', 'sesi_absensi')

    def __str__(self):
        # Update penamaan string agar aman jika kelas belum diset
        nama_matkul = self.sesi_absensi.kelas.mata_kuliah.nama if self.sesi_absensi.kelas else "Tidak Diketahui"
        return f"{self.mahasiswa.nama} - {nama_matkul} ({self.status})"


class PengajuanAbsensi(models.Model):
    JENIS_CHOICES = (
        ('IZIN', 'Izin'),
        ('SAKIT', 'Sakit'),
    )
    STATUS_CHOICES = (
        ('MENUNGGU', 'Menunggu'),
        ('DISETUJUI', 'Disetujui'),
        ('DITOLAK', 'Ditolak'),
    )

    mahasiswa = models.ForeignKey(Mahasiswa, on_delete=models.CASCADE, related_name='pengajuan_absensi')
    sesi_absensi = models.ForeignKey(SesiAbsensi, on_delete=models.CASCADE, related_name='pengajuan_absensi')
    jenis = models.CharField(max_length=10, choices=JENIS_CHOICES)
    alasan = models.TextField()
    surat_izin = models.FileField(upload_to='pengajuan/surat_izin/', blank=True, null=True)
    bukti_sakit = models.FileField(upload_to='pengajuan/bukti_sakit/', blank=True, null=True)
    surat_orang_tua = models.FileField(upload_to='pengajuan/surat_orang_tua/', blank=True, null=True)
    ttd_orang_tua = models.ImageField(upload_to='pengajuan/ttd_orang_tua/')
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='MENUNGGU')
    catatan_dosen = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = ('mahasiswa', 'sesi_absensi')

    def __str__(self):
        return f"{self.mahasiswa.nim} - P{self.sesi_absensi.pertemuan_ke} - {self.jenis} ({self.status})"
    
# ==========================================
# 6. TABEL NOTIFIKASI MAHASISWA
# ==========================================
class Notifikasi(models.Model):
    mahasiswa = models.ForeignKey(Mahasiswa, on_delete=models.CASCADE, related_name='notifikasi', blank=True, null=True)
    dosen = models.ForeignKey(Dosen, on_delete=models.CASCADE, related_name='notifikasi', blank=True, null=True)
    judul = models.CharField(max_length=100)
    pesan = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        penerima = self.mahasiswa.nama if self.mahasiswa else self.dosen.nama if self.dosen else 'Tanpa Penerima'
        return f"[{penerima}] {self.judul}"


class AuditLog(models.Model):
    ACTION_CHOICES = (
        ('OPEN_SESSION', 'Open Session'),
        ('CLOSE_SESSION', 'Close Session'),
        ('SET_MODE', 'Set Mode'),
        ('INVALIDATE_ATTENDANCE', 'Invalidate Attendance'),
        ('UPDATE_ATTENDANCE_STATUS', 'Update Attendance Status'),
        ('CREATE_SCHEDULE', 'Create Schedule'),
        ('UPDATE_SCHEDULE', 'Update Schedule'),
        ('DELETE_SCHEDULE', 'Delete Schedule'),
    )

    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs')
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    sesi_absensi = models.ForeignKey(SesiAbsensi, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs')
    mahasiswa = models.ForeignKey(Mahasiswa, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs')
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        actor_name = self.actor.get_username() if self.actor else 'system'
        return f"{self.action} by {actor_name} at {self.created_at:%Y-%m-%d %H:%M:%S}"
