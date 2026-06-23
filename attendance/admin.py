from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, Prodi, Mahasiswa, Dosen, MataKuliah, Kelas, LokasiAbsensi, SesiAbsensi, Kehadiran, Notifikasi, AuditLog, PengajuanAbsensi

# ==========================================
# 1. FORM TEMPELAN (INLINES) UNTUK USER
# ==========================================
class MahasiswaInline(admin.StackedInline):
    model = Mahasiswa
    can_delete = False
    verbose_name_plural = 'DATA PROFIL MAHASISWA (Isi bagian ini jika Role = MHS)'
    fk_name = 'user'
    extra = 1

class DosenInline(admin.StackedInline):
    model = Dosen
    can_delete = False
    verbose_name_plural = 'DATA PROFIL DOSEN (Isi bagian ini jika Role = Dosen)'
    fk_name = 'user'
    extra = 1

# ==========================================
# 2. KUSTOMISASI USER ADMIN (Tabel Utama)
# ==========================================
class CustomUserAdmin(UserAdmin):
    # Menempelkan form profil Mahasiswa dan Dosen di halaman User
    inlines = (MahasiswaInline, DosenInline)
    
    list_display = ('username', 'get_full_name', 'role', 'is_active', 'is_staff')
    list_filter = ('role', 'is_active', 'is_staff')
    search_fields = ('username', 'first_name', 'last_name')

    fieldsets = UserAdmin.fieldsets + (
        ('Informasi Tambahan (Sistem Absensi)', {'fields': ('role', 'phone', 'avatar')}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Pilih Peran Pengguna', {'fields': ('role',)}),
    )

# Daftarkan User dengan kustomisasi baru
admin.site.register(User, CustomUserAdmin)

# ==========================================
# 3. DAFTARKAN MODEL DASAR
# ==========================================
admin.site.register(Prodi)
admin.site.register(MataKuliah)
admin.site.register(Notifikasi)

@admin.register(LokasiAbsensi)
class LokasiAbsensiAdmin(admin.ModelAdmin):
    list_display = ('nama', 'latitude', 'longitude', 'radius_toleransi', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('nama', 'deskripsi')

@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('action', 'actor', 'sesi_absensi', 'mahasiswa', 'created_at')
    list_filter = ('action', 'created_at')
    search_fields = ('actor__username', 'mahasiswa__nim', 'mahasiswa__user__first_name', 'mahasiswa__user__last_name')
    readonly_fields = ('actor', 'action', 'sesi_absensi', 'mahasiswa', 'detail', 'created_at')

@admin.register(Mahasiswa)
class MahasiswaAdmin(admin.ModelAdmin):
    list_display = ('nim', 'nama', 'prodi', 'semester')
    search_fields = ('nim', 'user__first_name', 'user__last_name')

@admin.register(Dosen)
class DosenAdmin(admin.ModelAdmin):
    list_display = ('nidn', 'nama', 'foto_profil')
    search_fields = ('nidn', 'user__first_name', 'user__last_name')

# --- TABEL KRS (KELAS) ---
@admin.register(Kelas)
class KelasAdmin(admin.ModelAdmin):
    list_display = ('nama_kelas', 'mata_kuliah', 'dosen')
    list_filter = ('mata_kuliah', 'dosen')
    filter_horizontal = ('mahasiswa_terdaftar',) 

# --- TABEL SESI ABSENSI YANG SUDAH DIPERBARUI ---
@admin.register(SesiAbsensi)
class SesiAbsensiAdmin(admin.ModelAdmin):
    list_display = ('get_nama_kelas', 'get_mata_kuliah', 'pertemuan_ke', 'lokasi_absensi', 'mode_kelas', 'is_open', 'waktu_mulai')
    list_filter = ('is_open', 'mode_kelas', 'lokasi_absensi', 'kelas__mata_kuliah', 'kelas__dosen')

    # PELINDUNG UNTUK DATA LAMA
    def get_nama_kelas(self, obj):
        return obj.kelas.nama_kelas if obj.kelas else "Tanpa Kelas (Data Lama)"
    get_nama_kelas.short_description = 'Kelas'

    def get_mata_kuliah(self, obj):
        return obj.kelas.mata_kuliah.nama if obj.kelas else "Tidak Diketahui"
    get_mata_kuliah.short_description = 'Mata Kuliah'

@admin.register(Kehadiran)
class KehadiranAdmin(admin.ModelAdmin):
    list_display = ('mahasiswa', 'get_sesi', 'status', 'waktu_absen')
    list_filter = ('status', 'sesi_absensi__kelas__mata_kuliah')

    # PELINDUNG UNTUK DATA LAMA
    def get_sesi(self, obj):
        if obj.sesi_absensi and obj.sesi_absensi.kelas:
            return f"{obj.sesi_absensi.kelas.mata_kuliah.nama} (P-{obj.sesi_absensi.pertemuan_ke})"
        return f"Sesi Lama / Tanpa Kelas (P-{obj.sesi_absensi.pertemuan_ke})"
    get_sesi.short_description = 'Sesi'

@admin.register(PengajuanAbsensi)
class PengajuanAbsensiAdmin(admin.ModelAdmin):
    list_display = ('mahasiswa', 'get_nim', 'get_sesi', 'jenis', 'status', 'created_at')
    list_filter = ('jenis', 'status', 'sesi_absensi__kelas__mata_kuliah', 'created_at')
    search_fields = (
        'mahasiswa__nim',
        'mahasiswa__user__first_name',
        'mahasiswa__user__last_name',
        'sesi_absensi__kelas__mata_kuliah__nama',
    )
    readonly_fields = ('created_at', 'updated_at')
    date_hierarchy = 'created_at'

    def get_nim(self, obj):
        return obj.mahasiswa.nim
    get_nim.short_description = 'NIM'

    def get_sesi(self, obj):
        if obj.sesi_absensi and obj.sesi_absensi.kelas:
            return f"{obj.sesi_absensi.kelas.mata_kuliah.nama} (P-{obj.sesi_absensi.pertemuan_ke})"
        return f"Sesi Lama / Tanpa Kelas (P-{obj.sesi_absensi.pertemuan_ke})"
    get_sesi.short_description = 'Sesi'
