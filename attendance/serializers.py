from rest_framework import serializers
from .models import Mahasiswa, SesiAbsensi, Kehadiran

class MahasiswaSerializer(serializers.ModelSerializer):
    nama_lengkap = serializers.CharField(source='user.get_full_name', read_only=True)
    prodi = serializers.CharField(source='prodi.nama_prodi', read_only=True)

    class Meta:
        model = Mahasiswa
        fields = ['id', 'nim', 'nama_lengkap', 'prodi', 'semester', 'face_embedding']

class SesiAbsensiSerializer(serializers.ModelSerializer):
    nama_matkul = serializers.CharField(source='kelas.mata_kuliah.nama', read_only=True)
    nama_dosen = serializers.CharField(source='kelas.dosen.user.get_full_name', read_only=True)

    class Meta:
        model = SesiAbsensi
        fields = ['id', 'nama_matkul', 'nama_dosen', 'pertemuan_ke', 'waktu_mulai', 'waktu_selesai', 'ruangan', 'is_open', 'mode_kelas']

class KehadiranSerializer(serializers.ModelSerializer):
    nama_mahasiswa = serializers.CharField(source='mahasiswa.user.get_full_name', read_only=True)
    nim_mahasiswa = serializers.CharField(source='mahasiswa.nim', read_only=True)

    class Meta:
        model = Kehadiran
        fields = '__all__'
