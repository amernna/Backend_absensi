import logging
import base64
import binascii
import mimetypes
import numpy as np
from pathlib import Path
from io import BytesIO
from urllib.parse import quote
from uuid import uuid4
from django.conf import settings
from django.core.files.base import ContentFile
from django.core import signing
from django.db.models import Q
from django.http import FileResponse
from PIL import Image
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from datetime import datetime, timedelta
from .models import Mahasiswa, Dosen, SesiAbsensi, Kehadiran, Notifikasi, Kelas, LokasiAbsensi, AuditLog, PengajuanAbsensi
from .permissions import IsMahasiswa, IsDosen
from .face_service import get_face_models, decode_base64_image, validate_uploaded_image
from .attendance_service import hitung_jarak_haversine

logger = logging.getLogger(__name__)
PRESENT_STATUSES = ['HADIR', 'TERLAMBAT']
FULFILLED_ATTENDANCE_STATUSES = ['HADIR', 'TERLAMBAT', 'IZIN', 'SAKIT']
MANUAL_ATTENDANCE_STATUSES = ['HADIR', 'TERLAMBAT', 'IZIN', 'SAKIT', 'MANGKIR']
MIN_FACE_MATCH_PERCENT = 50.0
MAX_SUPPORTING_FILE_BYTES = 5 * 1024 * 1024
ALLOWED_SUPPORTING_FILE_CONTENT_TYPES = {
    'application/pdf',
    'image/jpeg',
    'image/png',
    'image/webp',
}
STATUS_DISPLAY_MAP = {
    'HADIR': 'PRESENT',
    'TERLAMBAT': 'LATE',
    'IZIN': 'IZIN',
    'SAKIT': 'SAKIT',
    'MANGKIR': 'MANGKIR',
    'ALFA': 'MANGKIR',
}
SIGNED_MEDIA_SALT = 'attendance.protected-media'

def server_error(message='Terjadi kesalahan server. Silakan coba lagi.'):
    logger.exception(message)
    return Response({'error': message}, status=500)

def signed_media_url(request, file_field):
    if not file_field:
        return None
    try:
        file_name = file_field.name
        if not file_name:
            return None
    except ValueError:
        return None

    signature = signing.dumps({'path': file_name}, salt=SIGNED_MEDIA_SALT, compress=True)
    quoted_path = quote(file_name)
    return request.build_absolute_uri(f'/api/media/{quoted_path}?signature={quote(signature)}')

def resolve_media_path(file_name):
    media_root = Path(settings.MEDIA_ROOT).resolve()
    requested_path = (media_root / file_name).resolve()
    if media_root != requested_path and media_root not in requested_path.parents:
        return None
    if not requested_path.is_file():
        return None
    return requested_path

def write_audit_log(request, action, sesi=None, mahasiswa=None, detail=None):
    AuditLog.objects.create(
        actor=request.user if request.user.is_authenticated else None,
        action=action,
        sesi_absensi=sesi,
        mahasiswa=mahasiswa,
        detail=detail or {},
    )

def parse_client_captured_at(value):
    if not value:
        return timezone.now()

    captured_at = parse_datetime(value)
    if captured_at is None:
        raise ValueError('Format waktu capture tidak valid.')
    if timezone.is_naive(captured_at):
        captured_at = timezone.make_aware(captured_at)
    return captured_at

def build_attendance_image_file(image, nim, sesi_id):
    buffer = BytesIO()
    image.save(buffer, format='JPEG', quality=85)
    filename = f"attendance_{nim}_{sesi_id}_{uuid4().hex}.jpg"
    return ContentFile(buffer.getvalue(), name=filename)

def close_expired_sessions(queryset=None):
    now = timezone.now()
    qs = queryset or SesiAbsensi.objects.all()
    return qs.filter(is_open=True, waktu_selesai__isnull=False, waktu_selesai__lt=now).update(is_open=False)

def validate_supporting_file(uploaded_file):
    if not uploaded_file:
        return

    if uploaded_file.size > MAX_SUPPORTING_FILE_BYTES:
        raise ValueError('Ukuran dokumen maksimal 5MB.')

    if uploaded_file.content_type not in ALLOWED_SUPPORTING_FILE_CONTENT_TYPES:
        raise ValueError('Format dokumen harus PDF, JPG, PNG, atau WebP.')

def build_parent_signature_file(signature_b64, nim, sesi_id):
    try:
        if "base64," in signature_b64:
            signature_b64 = signature_b64.split(",", 1)[1]
        image_data = base64.b64decode(signature_b64, validate=True)
        image = Image.open(BytesIO(image_data)).convert('RGBA')
        white_background = Image.new('RGBA', image.size, (255, 255, 255, 255))
        white_background.alpha_composite(image)
        image = white_background.convert('RGB')
        buffer = BytesIO()
        image.save(buffer, format='PNG')
        filename = f"ttd_ortu_{nim}_{sesi_id}_{uuid4().hex}.png"
        return ContentFile(buffer.getvalue(), name=filename)
    except (binascii.Error, ValueError, OSError) as exc:
        raise ValueError('Tanda tangan orang tua/wali tidak valid.') from exc

# ========================================================
# 1. API LOGIN
# ========================================================
class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        user = self.user
        
        data['username'] = user.username
        data['nama'] = user.get_full_name() or user.username
        data['role'] = user.role

        if user.role == 'MHS':
            mhs_profile = getattr(user, 'mahasiswa_profile', None)
            data['nim'] = mhs_profile.nim if mhs_profile else None
                
        elif user.role == 'Dosen':
            dsn_profile = getattr(user, 'dosen_profile', None)
            data['nidn'] = dsn_profile.nidn if dsn_profile else None

        return data

class CustomLoginAPI(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer

# ========================================================
# 2. API PENDAFTARAN WAJAH
# ========================================================
class RegisterFaceAPI(APIView):
    permission_classes = [IsMahasiswa]

    def post(self, request):
        nim = request.data.get('nim')
        image_b64 = request.data.get('image')

        if not nim or not image_b64:
            return Response({'error': 'NIM dan gambar wajib dikirim.'}, status=400)

        try:
            mahasiswa = Mahasiswa.objects.get(nim=nim)
            if mahasiswa.user_id != request.user.id:
                return Response({'error': 'Anda hanya dapat mendaftarkan wajah untuk akun sendiri.'}, status=403)

            img = decode_base64_image(image_b64)
            img.thumbnail((640, 640))
            mtcnn_model, resnet_model = get_face_models()
            img_cropped = mtcnn_model(img)
            
            if img_cropped is None:
                return Response({'error': 'Wajah tidak terdeteksi! Pastikan cahaya terang.'}, status=400)
            
            img_embedding = resnet_model(img_cropped.unsqueeze(0)).detach().numpy().tolist()[0]
            mahasiswa.face_embedding = img_embedding
            mahasiswa.save()
            
            return Response({'message': f'Wajah mahasiswa {mahasiswa.nama} sukses didaftarkan!'}, status=200)
            
        except Mahasiswa.DoesNotExist:
            return Response({'error': 'Mahasiswa dengan NIM tersebut tidak ditemukan.'}, status=404)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        except Exception:
            return server_error('Gagal mendaftarkan wajah.')

# ========================================================
# 3. API VERIFIKASI WAJAH & LOKASI 
# ========================================================

class VerifyAttendanceAPI(APIView):

    permission_classes = [IsMahasiswa] 

    def post(self, request):
        sesi_id = request.data.get('sesi_id')
        image_b64 = request.data.get('image')
        user_lat = request.data.get('latitude')
        user_lon = request.data.get('longitude')
        client_captured_at = request.data.get('client_captured_at')

        if not sesi_id or not image_b64:
            return Response({'error': 'Data sesi dan gambar wajib dikirim.'}, status=400)

        try:
            mahasiswa_login = request.user.mahasiswa_profile
        except AttributeError:
            return Response({'error': 'Anda tidak login sebagai mahasiswa.'}, status=403)

        try:
            sesi_kuliah = SesiAbsensi.objects.get(id=sesi_id)
            now = timezone.now()
            if sesi_kuliah.is_open and sesi_kuliah.waktu_selesai and sesi_kuliah.waktu_selesai < now:
                sesi_kuliah.is_open = False
                sesi_kuliah.save(update_fields=['is_open'])
                return Response({'error': 'Sesi absensi sudah berakhir.'}, status=400)
            if not sesi_kuliah.is_open:
                return Response({'error': 'Sesi absensi untuk kelas ini ditutup.'}, status=400)
            if not sesi_kuliah.kelas or not sesi_kuliah.kelas.mahasiswa_terdaftar.filter(id=mahasiswa_login.id).exists():
                return Response({'error': 'Anda tidak terdaftar pada kelas ini.'}, status=403)
        except SesiAbsensi.DoesNotExist:
            return Response({'error': 'Sesi kelas tidak ditemukan.'}, status=404)

        is_online_class = sesi_kuliah.mode_kelas == 'ONLINE'
        jarak_meter = None

        if Kehadiran.objects.filter(mahasiswa=mahasiswa_login, sesi_absensi=sesi_kuliah).exists():
            return Response({'error': 'Anda sudah melakukan absensi untuk sesi ini.'}, status=409)

        if not is_online_class:
            if not user_lat or not user_lon:
                return Response({'error': 'Lokasi wajib dikirim untuk kelas offline.'}, status=400)

            #  Cek Jarak GPS (Geofencing)
            try:
                jarak_meter = hitung_jarak_haversine(
                    float(user_lat), float(user_lon), 
                    sesi_kuliah.latitude_pusat, sesi_kuliah.longitude_pusat
                )
                
                batas_radius = sesi_kuliah.radius_toleransi
                if jarak_meter > batas_radius:
                    return Response({'error': f'Lokasi gagal! Anda berada {int(jarak_meter)} meter dari gedung. Maksimal {int(batas_radius)} meter.'}, status=403)
            except ValueError:
                return Response({'error': 'Format koordinat GPS tidak valid.'}, status=400)

        # 4. Deteksi dan Ekstraksi Wajah (FaceNet)
        try:
            img = decode_base64_image(image_b64)
            img_np = np.array(img)
            mtcnn_model, resnet_model = get_face_models()

            from deepface import DeepFace
            liveness = DeepFace.extract_faces(img_path=img_np, anti_spoofing=True, enforce_detection=False)
            if not liveness[0].get('is_real', True):
                return Response({'error': 'Akses Ditolak! Terdeteksi foto/layar palsu.'}, status=403)
            if img.mode != 'RGB':
                img = img.convert('RGB')

            img.thumbnail((640, 640))
            img_cropped = mtcnn_model(img)
            if img_cropped is None:
                return Response({'error': 'Wajah tidak terdeteksi dengan jelas.'}, status=400)
            
            current_embedding = resnet_model(img_cropped.unsqueeze(0)).detach().numpy().tolist()[0]
            current_emb_np = np.array(current_embedding)

            if not mahasiswa_login.face_embedding:
                return Response({'error': 'Anda belum mendaftarkan wajah di sistem!'}, status=400)

            db_emb_np = np.array(mahasiswa_login.face_embedding)
            
            current_emb_norm = current_emb_np / np.linalg.norm(current_emb_np)
            db_emb_norm = db_emb_np / np.linalg.norm(db_emb_np)

            jarak = np.linalg.norm(current_emb_norm - db_emb_norm)
            
            THRESHOLD = 1.00 

            if jarak > THRESHOLD:
                return Response({'error': 'Gagal! Wajah tidak cocok dengan akun Anda!'}, status=401)

            skor_persen = round((1 - (jarak / 1.5)) * 100, 2)
            skor_persen = max(0.0, min(100.0, skor_persen))

            if skor_persen < MIN_FACE_MATCH_PERCENT:
                return Response({
                    'error': 'Kemiripan wajah kurang dari 50%. Silakan ulangi scan wajah dengan posisi lebih jelas.',
                    'score': f"{skor_persen}%",
                    'retry_scan': True
                }, status=422)

            waktu_absen = parse_client_captured_at(client_captured_at)
            selisih_waktu = (waktu_absen - sesi_kuliah.waktu_mulai).total_seconds() / 60
            status_otomatis = 'TERLAMBAT' if selisih_waktu > 15 else 'HADIR'
            foto_absen = build_attendance_image_file(img, mahasiswa_login.nim, sesi_kuliah.id)

            kehadiran = Kehadiran.objects.create(
                mahasiswa=mahasiswa_login,
                sesi_absensi=sesi_kuliah,
                waktu_absen=waktu_absen,
                status=status_otomatis,
                skor_kemiripan_wajah=skor_persen,
                jarak_geofence=round(jarak_meter, 2) if jarak_meter is not None else None,
                foto_absen=foto_absen
            )

            return Response({
                'message': f'Absensi Berhasil! Status: {status_otomatis}',
                'nama': mahasiswa_login.nama,
                'nim': mahasiswa_login.nim,
                'score': f"{kehadiran.skor_kemiripan_wajah}%",
                'mode_kelas': sesi_kuliah.mode_kelas
            }, status=200)

        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        except Exception:
            return server_error('Gagal memproses absensi.')

# ========================================================
# 4. API DASHBOARD MAHASISWA
# ========================================================
class JadwalHariIniAPI(APIView):
    permission_classes = [IsMahasiswa]

    def get(self, request):
        try:
            close_expired_sessions()
            hari_ini = timezone.localtime(timezone.now()).date()
            mhs_profile = request.user.mahasiswa_profile
            sesi_hari_ini = SesiAbsensi.objects.filter(
                waktu_mulai__date=hari_ini,
                kelas__mahasiswa_terdaftar=mhs_profile
            ).order_by('waktu_mulai')
            
            data_jadwal = []
            for sesi in sesi_hari_ini:
                
                sudah_absen = Kehadiran.objects.filter(
                    sesi_absensi=sesi, 
                    mahasiswa=mhs_profile
                ).exists()

                w_mulai = timezone.localtime(sesi.waktu_mulai) if sesi.waktu_mulai else None
                w_selesai = timezone.localtime(sesi.waktu_selesai) if sesi.waktu_selesai else None
                
                nama_matkul = sesi.kelas.mata_kuliah.nama if sesi.kelas else "Tanpa Kelas"
                nama_dosen = sesi.kelas.dosen.nama if sesi.kelas else "Dosen"

                data_jadwal.append({
                    "id": sesi.id,
                    "mata_kuliah": nama_matkul,
                    "dosen": nama_dosen, 
                    "is_open": sesi.is_open,
                    "mode_kelas": sesi.mode_kelas,
                    "ruangan": sesi.ruangan if sesi.ruangan else "Belum Diatur",
                    "waktu_mulai": w_mulai.strftime("%H:%M") if w_mulai else "00:00",
                    "waktu_selesai": w_selesai.strftime("%H:%M") if w_selesai else "00:00",
                    "sudah_absen": sudah_absen # --- KIRIM STATUS KE FRONTEND ---
                })
            return Response(data_jadwal, status=200)

        except Exception:
            return server_error('Gagal mengambil jadwal.')

# ========================================================
# 5. API RIWAYAT ABSENSI
# ========================================================
class HistoryAPI(APIView):
    permission_classes = [IsMahasiswa]

    def get(self, request):
        try:
            mahasiswa_login = request.user.mahasiswa_profile

            kelas_diambil = mahasiswa_login.kelas_diambil.select_related(
                'mata_kuliah',
                'dosen__user',
            ).prefetch_related('sesi').order_by('mata_kuliah__nama', 'nama_kelas')

            sesi_ids = []
            for kelas in kelas_diambil:
                sesi_ids.extend([sesi.id for sesi in kelas.sesi.all()])

            kehadiran_map = {
                hadir.sesi_absensi_id: hadir
                for hadir in Kehadiran.objects.filter(
                    mahasiswa=mahasiswa_login,
                    sesi_absensi_id__in=sesi_ids,
                )
            }

            courses_data = []
            for kelas in kelas_diambil:
                sessions_data = []
                summary = {
                    'hadir': 0,
                    'terlambat': 0,
                    'izin': 0,
                    'sakit': 0,
                    'mangkir': 0,
                    'belum_ada_data': 0,
                }

                for sesi in kelas.sesi.all().order_by('pertemuan_ke', 'waktu_mulai'):
                    hadir = kehadiran_map.get(sesi.id)
                    waktu_absen = hadir.waktu_absen if hadir else None
                    status = 'BELUM_ADA_DATA'
                    skor = 0

                    if hadir:
                        status = 'MANGKIR' if hadir.status == 'ALFA' else (hadir.status or 'MANGKIR')
                        skor = hadir.skor_kemiripan_wajah if hadir.skor_kemiripan_wajah else 0
                        if status == 'HADIR':
                            summary['hadir'] += 1
                        elif status == 'TERLAMBAT':
                            summary['terlambat'] += 1
                        elif status == 'IZIN':
                            summary['izin'] += 1
                        elif status == 'SAKIT':
                            summary['sakit'] += 1
                        else:
                            summary['mangkir'] += 1
                    else:
                        summary['belum_ada_data'] += 1

                    waktu_mulai = sesi.waktu_mulai
                    if waktu_mulai and timezone.is_naive(waktu_mulai):
                        waktu_mulai = timezone.make_aware(waktu_mulai)
                    if waktu_mulai:
                        waktu_mulai = timezone.localtime(waktu_mulai)

                    sessions_data.append({
                        'id': sesi.id,
                        'pertemuan_ke': sesi.pertemuan_ke,
                        'tanggal': waktu_mulai.isoformat() if waktu_mulai else None,
                        'waktu_absen': waktu_absen.isoformat() if waktu_absen else None,
                        'status': status,
                        'skor': skor,
                        'ruangan': sesi.ruangan or '-',
                        'mode_kelas': sesi.mode_kelas,
                    })

                courses_data.append({
                    'id': kelas.id,
                    'mata_kuliah': kelas.mata_kuliah.nama,
                    'kelas': kelas.nama_kelas,
                    'dosen': kelas.dosen.nama,
                    'total_pertemuan': len(sessions_data),
                    'summary': summary,
                    'pertemuan': sessions_data,
                })

            return Response(courses_data, status=200)

        except Exception:
            return server_error('Gagal memuat riwayat.')


class PengajuanAbsensiAPI(APIView):
    permission_classes = [IsMahasiswa]
    parser_classes = (MultiPartParser, FormParser)

    def get(self, request):
        try:
            mahasiswa_login = request.user.mahasiswa_profile
            pengajuan_list = PengajuanAbsensi.objects.filter(mahasiswa=mahasiswa_login).select_related(
                'sesi_absensi__kelas__mata_kuliah'
            )

            data = []
            for pengajuan in pengajuan_list:
                sesi = pengajuan.sesi_absensi
                kelas = sesi.kelas
                data.append({
                    'id': pengajuan.id,
                    'jenis': pengajuan.jenis,
                    'status': pengajuan.status,
                    'alasan': pengajuan.alasan,
                    'catatan_dosen': pengajuan.catatan_dosen,
                    'mata_kuliah': kelas.mata_kuliah.nama if kelas else 'Tanpa Kelas',
                    'pertemuan_ke': sesi.pertemuan_ke,
                    'tanggal': timezone.localtime(sesi.waktu_mulai).strftime('%d %b %Y') if sesi.waktu_mulai else '-',
                    'created_at': timezone.localtime(pengajuan.created_at).strftime('%d %b %Y %H:%M'),
                })

            return Response(data, status=200)
        except Exception:
            return server_error('Gagal memuat pengajuan absensi.')

    def post(self, request):
        try:
            mahasiswa_login = request.user.mahasiswa_profile
            sesi_id = request.data.get('sesi_id')
            jenis = request.data.get('jenis')
            alasan = (request.data.get('alasan') or '').strip()
            ttd_orang_tua = request.data.get('ttd_orang_tua')

            if not sesi_id or not jenis or not alasan or not ttd_orang_tua:
                return Response({'error': 'Sesi, jenis pengajuan, alasan, dan tanda tangan orang tua/wali wajib diisi.'}, status=400)

            jenis = jenis.upper()
            if jenis not in ['IZIN', 'SAKIT']:
                return Response({'error': 'Jenis pengajuan tidak valid.'}, status=400)

            sesi = SesiAbsensi.objects.filter(id=sesi_id, kelas__mahasiswa_terdaftar=mahasiswa_login).first()
            if not sesi:
                return Response({'error': 'Sesi kelas tidak ditemukan atau Anda tidak terdaftar.'}, status=404)

            if Kehadiran.objects.filter(mahasiswa=mahasiswa_login, sesi_absensi=sesi).exists():
                return Response({'error': 'Anda sudah memiliki data absensi untuk pertemuan ini.'}, status=409)

            if PengajuanAbsensi.objects.filter(mahasiswa=mahasiswa_login, sesi_absensi=sesi).exists():
                return Response({'error': 'Anda sudah mengirim pengajuan untuk pertemuan ini.'}, status=409)

            surat_izin = request.FILES.get('surat_izin')
            bukti_sakit = request.FILES.get('bukti_sakit')
            surat_orang_tua = request.FILES.get('surat_orang_tua')

            if jenis == 'IZIN' and not surat_izin:
                return Response({'error': 'Surat izin wajib diunggah untuk pengajuan izin.'}, status=400)

            if jenis == 'SAKIT':
                if not bukti_sakit:
                    return Response({'error': 'Surat dokter atau foto bukti sakit wajib diunggah.'}, status=400)
                if not surat_orang_tua:
                    return Response({'error': 'Surat izin dari orang tua wajib diunggah untuk pengajuan sakit.'}, status=400)

            for dokumen in [surat_izin, bukti_sakit, surat_orang_tua]:
                validate_supporting_file(dokumen)

            pengajuan = PengajuanAbsensi.objects.create(
                mahasiswa=mahasiswa_login,
                sesi_absensi=sesi,
                jenis=jenis,
                alasan=alasan,
                surat_izin=surat_izin,
                bukti_sakit=bukti_sakit,
                surat_orang_tua=surat_orang_tua,
                ttd_orang_tua=build_parent_signature_file(ttd_orang_tua, mahasiswa_login.nim, sesi.id),
            )

            if sesi.kelas:
                Notifikasi.objects.create(
                    dosen=sesi.kelas.dosen,
                    judul="Pengajuan Baru",
                    pesan=f"{mahasiswa_login.nama} mengajukan {jenis.lower()} untuk {sesi.kelas.mata_kuliah.nama} pertemuan {sesi.pertemuan_ke}."
                )

            return Response({
                'message': 'Pengajuan berhasil dikirim dan menunggu persetujuan dosen.',
                'id': pengajuan.id,
                'status': pengajuan.status,
            }, status=201)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        except Exception:
            return server_error('Gagal mengirim pengajuan absensi.')


class DosenPengajuanAbsensiAPI(APIView):
    permission_classes = [IsDosen]

    def build_pengajuan_data(self, request, pengajuan):
        sesi = pengajuan.sesi_absensi
        kelas = sesi.kelas
        mahasiswa = pengajuan.mahasiswa

        def file_url(file_field):
            return signed_media_url(request, file_field)

        return {
            'id': pengajuan.id,
            'jenis': pengajuan.jenis,
            'status': pengajuan.status,
            'alasan': pengajuan.alasan,
            'catatan_dosen': pengajuan.catatan_dosen,
            'mahasiswa': {
                'nim': mahasiswa.nim,
                'nama': mahasiswa.nama,
                'prodi': str(mahasiswa.prodi) if mahasiswa.prodi else '-',
                'foto_profil': signed_media_url(request, mahasiswa.foto_profil),
            },
            'sesi': {
                'id': sesi.id,
                'mata_kuliah': kelas.mata_kuliah.nama if kelas else 'Tanpa Kelas',
                'kelas': kelas.nama_kelas if kelas else '-',
                'pertemuan_ke': sesi.pertemuan_ke,
                'tanggal': timezone.localtime(sesi.waktu_mulai).strftime('%d %b %Y') if sesi.waktu_mulai else '-',
                'waktu': timezone.localtime(sesi.waktu_mulai).strftime('%H:%M') if sesi.waktu_mulai else '-',
                'ruangan': sesi.ruangan or '-',
            },
            'dokumen': {
                'surat_izin': file_url(pengajuan.surat_izin),
                'bukti_sakit': file_url(pengajuan.bukti_sakit),
                'surat_orang_tua': file_url(pengajuan.surat_orang_tua),
                'ttd_orang_tua': file_url(pengajuan.ttd_orang_tua),
            },
            'created_at': timezone.localtime(pengajuan.created_at).strftime('%d %b %Y %H:%M'),
        }

    def get(self, request):
        try:
            status_filter = request.query_params.get('status')
            pengajuan_qs = PengajuanAbsensi.objects.filter(
                sesi_absensi__kelas__dosen__user=request.user
            ).select_related(
                'mahasiswa__prodi',
                'sesi_absensi__kelas__mata_kuliah',
            )

            if status_filter and status_filter != 'ALL':
                pengajuan_qs = pengajuan_qs.filter(status=status_filter)

            return Response([
                self.build_pengajuan_data(request, pengajuan)
                for pengajuan in pengajuan_qs
            ], status=200)
        except Exception:
            return server_error('Gagal memuat pengajuan absensi dosen.')

    def post(self, request):
        try:
            pengajuan_id = request.data.get('pengajuan_id')
            action = request.data.get('action')
            catatan = (request.data.get('catatan_dosen') or '').strip()

            if action not in ['APPROVE', 'REJECT']:
                return Response({'error': 'Aksi tidak valid.'}, status=400)

            pengajuan = PengajuanAbsensi.objects.select_related(
                'mahasiswa',
                'sesi_absensi__kelas__mata_kuliah',
            ).get(
                id=pengajuan_id,
                sesi_absensi__kelas__dosen__user=request.user,
            )

            if pengajuan.status != 'MENUNGGU':
                return Response({'error': 'Pengajuan ini sudah diproses.'}, status=400)

            if action == 'REJECT':
                pengajuan.status = 'DITOLAK'
                pengajuan.catatan_dosen = catatan or None
                pengajuan.save()
                return Response({'message': 'Pengajuan ditolak.', 'status': pengajuan.status}, status=200)

            if Kehadiran.objects.filter(mahasiswa=pengajuan.mahasiswa, sesi_absensi=pengajuan.sesi_absensi).exists():
                return Response({'error': 'Mahasiswa sudah memiliki data absensi untuk pertemuan ini.'}, status=409)

            kehadiran = Kehadiran.objects.create(
                mahasiswa=pengajuan.mahasiswa,
                sesi_absensi=pengajuan.sesi_absensi,
                status=pengajuan.jenis,
                waktu_absen=timezone.now(),
                skor_kemiripan_wajah=None,
                jarak_geofence=None,
                foto_absen=None,
            )
            pengajuan.status = 'DISETUJUI'
            pengajuan.catatan_dosen = catatan or None
            pengajuan.save()
            write_audit_log(
                request,
                'UPDATE_ATTENDANCE_STATUS',
                sesi=pengajuan.sesi_absensi,
                mahasiswa=pengajuan.mahasiswa,
                detail={'nim': pengajuan.mahasiswa.nim, 'status': pengajuan.jenis, 'source': 'pengajuan_absensi', 'pengajuan_id': pengajuan.id},
            )

            return Response({
                'message': f'Pengajuan disetujui dan status diubah menjadi {kehadiran.status}.',
                'status': pengajuan.status,
            }, status=200)
        except PengajuanAbsensi.DoesNotExist:
            return Response({'error': 'Pengajuan tidak ditemukan.'}, status=404)
        except Exception:
            return server_error('Gagal memproses pengajuan absensi.')
# ========================================================
# 6. API PROFIL
# ========================================================
class ProfileAPI(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = (MultiPartParser, FormParser)

    def get(self, request):
        try:
            if request.user.role == 'Dosen':
                dosen = Dosen.objects.get(user=request.user)
                foto_dosen = dosen.foto_profil or request.user.avatar
                data = {
                    "nama": dosen.nama,
                    "nidn": dosen.nidn,
                    "email": request.user.email,
                    "no_hp": request.user.phone or "",
                    "role": "Dosen",
                    "foto_profil": signed_media_url(request, foto_dosen)
                }
            else:
                mhs = Mahasiswa.objects.get(user=request.user)
                nama_prodi = str(mhs.prodi) if mhs.prodi else "-"
                data = {
                    "nama": mhs.nama,
                    "nim": mhs.nim,
                    "email": request.user.email,
                    "no_hp": mhs.no_hp or "",
                    "prodi": nama_prodi,
                    "role": "MHS",
                    "foto_profil": signed_media_url(request, mhs.foto_profil)
                }
            return Response(data, status=200)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        except Exception:
            return server_error('Gagal memuat profil.')

    def put(self, request):
        try:
            user_account = request.user
            is_dosen = user_account.role == 'Dosen'
            mhs = None if is_dosen else Mahasiswa.objects.get(user=request.user)
            dosen = Dosen.objects.get(user=request.user) if is_dosen else None

            if 'nama' in request.data and request.data['nama'].strip() != "":
                nama_baru = request.data['nama'].strip()
                nama_lengkap = nama_baru.split(" ", 1)
                user_account.first_name = nama_lengkap[0]
                if len(nama_lengkap) > 1:
                    user_account.last_name = nama_lengkap[1]
                else:
                    user_account.last_name = ""
            
            if 'no_hp' in request.data:
                if is_dosen:
                    user_account.phone = request.data['no_hp']
                else:
                    mhs.no_hp = request.data['no_hp']
            if 'email' in request.data: user_account.email = request.data['email']
            user_account.save()
                
            if 'password' in request.data and request.data['password'].strip() != "":
                current_password = request.data.get('current_password', '')
                if not current_password or not user_account.check_password(current_password):
                    return Response({'error': 'Password lama tidak sesuai.'}, status=400)
                user_account.set_password(request.data['password'])
                user_account.save()

            if 'foto_profil' in request.FILES:
                validate_uploaded_image(request.FILES['foto_profil'])
                if is_dosen:
                    dosen.foto_profil = request.FILES['foto_profil']
                else:
                    mhs.foto_profil = request.FILES['foto_profil']

            if mhs:
                mhs.save()
            if dosen:
                dosen.save()
            foto_dosen = dosen.foto_profil if is_dosen and dosen and dosen.foto_profil else user_account.avatar
            return Response({
                "message": "Profil diperbarui",
                "nama": dosen.nama if is_dosen else mhs.nama,
                "nidn": dosen.nidn if is_dosen else None,
                "nim": None if is_dosen else mhs.nim,
                "email": user_account.email,
                "no_hp": user_account.phone or "" if is_dosen else mhs.no_hp or "",
                "foto_profil": signed_media_url(request, foto_dosen) if is_dosen else signed_media_url(request, mhs.foto_profil)
            }, status=200)

        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        except Exception:
            return server_error('Gagal memperbarui profil.')
            
# ========================================================
# 7. API LIVE MONITORING DOSEN 
# ========================================================
class LiveMonitoringAPI(APIView):
    permission_classes = [IsDosen]

    def get(self, request):
        try:
            close_expired_sessions(SesiAbsensi.objects.filter(kelas__dosen__user=request.user))
            sesi_id = request.query_params.get('sesi_id')
            
            if sesi_id and sesi_id != "null":
                sesi = SesiAbsensi.objects.filter(id=sesi_id, kelas__dosen__user=request.user).first()
            else:
                sesi = SesiAbsensi.objects.filter(kelas__dosen__user=request.user).order_by('-id').first()
                
            if not sesi:
                return Response({'message': 'Belum ada sesi kelas'}, status=404)

            kehadiran_sesi = Kehadiran.objects.filter(sesi_absensi=sesi)
            dict_kehadiran = {k.mahasiswa.nim: k for k in kehadiran_sesi}

            if sesi.kelas:
                semua_mahasiswa = sesi.kelas.mahasiswa_terdaftar.all()
                mata_kuliah_nama = sesi.kelas.mata_kuliah.nama
                program_studi = str(semua_mahasiswa.first().prodi) if semua_mahasiswa.exists() and semua_mahasiswa.first().prodi else "-"
            else:
                semua_mahasiswa = Mahasiswa.objects.none()
                mata_kuliah_nama = "Tanpa Kelas"
                program_studi = "-"

            data_mahasiswa = []
            for mhs in semua_mahasiswa:
                hadir_obj = dict_kehadiran.get(mhs.nim)
                foto_absen_url = None
                if hadir_obj and hasattr(hadir_obj, 'foto_absen') and hadir_obj.foto_absen:
                    foto_absen_url = signed_media_url(request, hadir_obj.foto_absen)
                
                waktu_absen_str = None
                if hadir_obj and hadir_obj.waktu_absen:
                    dt = hadir_obj.waktu_absen
                    if timezone.is_naive(dt): dt = timezone.make_aware(dt)
                    waktu_lokal = timezone.localtime(dt)
                    waktu_absen_str = waktu_lokal.strftime("%H:%M:%S")

                status_display = "MANGKIR"
                if hadir_obj:
                    status_display = STATUS_DISPLAY_MAP.get(hadir_obj.status, "MANGKIR")

                data_mahasiswa.append({
                    "id": mhs.id,
                    "nama": mhs.nama,
                    "nim": mhs.nim,
                    "status": status_display, 
                    "foto_profil": signed_media_url(request, mhs.foto_profil),
                    "skor_kemiripan": hadir_obj.skor_kemiripan_wajah if hadir_obj else None,
                    "jarak_geofence": hadir_obj.jarak_geofence if hadir_obj else None,
                    "waktu_absen": waktu_absen_str, 
                    "foto_absen": foto_absen_url
                })
            
            pertemuan_ke = getattr(sesi, 'pertemuan_ke', 'Aktif')
            hadir_count = sum(1 for m in data_mahasiswa if m['status'] in ['PRESENT', 'LATE'])
            mangkir_count = sum(1 for m in data_mahasiswa if m['status'] == 'MANGKIR')
            
            w_mulai = sesi.waktu_mulai
            if w_mulai and timezone.is_naive(w_mulai): w_mulai = timezone.make_aware(w_mulai)
            if w_mulai: w_mulai = timezone.localtime(w_mulai)
            
            w_selesai = sesi.waktu_selesai
            if w_selesai and timezone.is_naive(w_selesai): w_selesai = timezone.make_aware(w_selesai)
            if w_selesai: w_selesai = timezone.localtime(w_selesai)

            return Response({
                "mata_kuliah": mata_kuliah_nama,
                "program_studi": program_studi,
                "pertemuan_ke": pertemuan_ke,
                "tanggal": w_mulai.strftime('%d %b %Y') if w_mulai else "-",
                "waktu_mulai": w_mulai.strftime('%H:%M') if w_mulai else "-",
                "waktu_selesai": w_selesai.strftime('%H:%M') if w_selesai else "-",
                "ruangan": sesi.ruangan if sesi.ruangan else "Belum Diatur",
                "hadir_count": hadir_count,
                "mangkir_count": mangkir_count,
                "alpa_count": mangkir_count,
                "sesi": {
                    "id": sesi.id,
                    "mata_kuliah": f"{mata_kuliah_nama} (Pertemuan {pertemuan_ke})",
                    "is_open": sesi.is_open,
                    "mode_kelas": sesi.mode_kelas
                },
                "mahasiswa": data_mahasiswa
            }, status=200)

        except Exception:
            return server_error('Gagal memuat live monitoring.')

    def post(self, request):
        try:
            sesi_id = request.data.get('sesi_id')
            action = request.data.get('action') 
            nim = request.data.get('nim') 
            
            sesi = SesiAbsensi.objects.get(id=sesi_id, kelas__dosen__user=request.user)
            
            if action in ["OPEN", "CLOSE"]:
                if action == "OPEN" and sesi.waktu_selesai and sesi.waktu_selesai < timezone.now():
                    sesi.is_open = False
                    sesi.save(update_fields=['is_open'])
                    return Response({'error': 'Sesi tidak bisa dibuka karena waktu selesai sudah lewat.'}, status=400)

                sesi.is_open = True if action == "OPEN" else False
                sesi.save()
                write_audit_log(
                    request,
                    'OPEN_SESSION' if action == "OPEN" else 'CLOSE_SESSION',
                    sesi=sesi,
                    detail={'is_open': sesi.is_open},
                )
                
                if sesi.is_open and sesi.kelas:
                    semua_mhs = sesi.kelas.mahasiswa_terdaftar.all()
                    nama_matkul = sesi.kelas.mata_kuliah.nama
                    Notifikasi.objects.bulk_create([
                        Notifikasi(
                            mahasiswa=m, 
                            judul="Kelas Dibuka", 
                            pesan=f"Sesi {nama_matkul} telah dibuka. Segera lakukan scan wajah Anda!"
                        ) for m in semua_mhs
                    ])
                    
                return Response({'message': 'Status sesi diubah', 'is_open': sesi.is_open}, status=200)

            elif action == "SET_MODE":
                mode_kelas = request.data.get('mode_kelas')
                if mode_kelas not in ["ONLINE", "OFFLINE"]:
                    return Response({'error': 'Mode kelas tidak valid.'}, status=400)

                sesi.mode_kelas = mode_kelas
                sesi.save()
                write_audit_log(request, 'SET_MODE', sesi=sesi, detail={'mode_kelas': mode_kelas})
                return Response({
                    'message': f'Mode kelas diubah menjadi {sesi.mode_kelas}.',
                    'mode_kelas': sesi.mode_kelas
                }, status=200)
            
            elif action == "INVALIDATE":
                if not nim: return Response({'error': 'NIM wajib dikirim!'}, status=400)
                kehadiran = Kehadiran.objects.filter(sesi_absensi=sesi, mahasiswa__nim=nim).first()
                if kehadiran:
                    mahasiswa_obj = kehadiran.mahasiswa
                    kehadiran.delete()
                    write_audit_log(
                        request,
                        'INVALIDATE_ATTENDANCE',
                        sesi=sesi,
                        mahasiswa=mahasiswa_obj,
                        detail={'nim': nim},
                    )
                    return Response({'message': f'Kehadiran NIM {nim} dibatalkan.'}, status=200)
                return Response({'error': 'Data absen tidak ditemukan.'}, status=404)


            elif action == "UPDATE_STATUS":
                status_baru = request.data.get('status') 
                if not nim or not status_baru: 
                    return Response({'error': 'NIM dan Status baru wajib dikirim!'}, status=400)
                if status_baru == "ALFA":
                    status_baru = "MANGKIR"
                if status_baru not in MANUAL_ATTENDANCE_STATUSES:
                    return Response({'error': 'Status tidak valid.'}, status=400)
                
                kehadiran = Kehadiran.objects.filter(sesi_absensi=sesi, mahasiswa__nim=nim).first()
                
                if kehadiran:
                    kehadiran.status = status_baru
                    if status_baru in ['IZIN', 'SAKIT', 'MANGKIR']:
                        kehadiran.skor_kemiripan_wajah = None
                        kehadiran.jarak_geofence = None
                        kehadiran.foto_absen = None
                    kehadiran.save()
                    write_audit_log(
                        request,
                        'UPDATE_ATTENDANCE_STATUS',
                        sesi=sesi,
                        mahasiswa=kehadiran.mahasiswa,
                        detail={'nim': nim, 'status': status_baru},
                    )
                    return Response({'message': f'Status {nim} berhasil diubah menjadi {status_baru}.'}, status=200)
                else:
                    mahasiswa_obj = Mahasiswa.objects.get(nim=nim)
                    if sesi.kelas and not sesi.kelas.mahasiswa_terdaftar.filter(id=mahasiswa_obj.id).exists():
                        return Response({'error': 'Mahasiswa tidak terdaftar pada kelas ini.'}, status=403)
                    is_manual_presence = status_baru in ['HADIR', 'TERLAMBAT']
                    Kehadiran.objects.create(
                        mahasiswa=mahasiswa_obj,
                        sesi_absensi=sesi,
                        waktu_absen=timezone.now(),
                        status=status_baru,
                        skor_kemiripan_wajah=100.0 if is_manual_presence else None, 
                        jarak_geofence=0.0 if is_manual_presence else None
                    )
                    write_audit_log(
                        request,
                        'UPDATE_ATTENDANCE_STATUS',
                        sesi=sesi,
                        mahasiswa=mahasiswa_obj,
                        detail={'nim': nim, 'status': status_baru, 'manual_create': True},
                    )
                    return Response({'message': f'Kehadiran manual {nim} berhasil ditambahkan sebagai {status_baru}.'}, status=200)

        except SesiAbsensi.DoesNotExist:
            return Response({'error': 'Sesi tidak ditemukan atau tidak memiliki akses'}, status=403)
        except Exception:
            return server_error('Gagal mengubah sesi absensi.')

# ========================================================
# 8. API JADWAL DOSEN
# ========================================================
class DosenScheduleAPI(APIView):
    permission_classes = [IsDosen]

    def get(self, request):
        try:
            close_expired_sessions(SesiAbsensi.objects.filter(kelas__dosen__user=request.user))
            kelas_list = Kelas.objects.filter(dosen__user=request.user).select_related('mata_kuliah')
            
            data_jadwal = []
            for kelas in kelas_list:
                matkul_id = kelas.mata_kuliah.id
                sesi_list = SesiAbsensi.objects.filter(kelas=kelas)
                existing_sessions = {s.pertemuan_ke: s for s in sesi_list}
                
                meetings_16 = []
                for i in range(1, 17):
                    if i in existing_sessions:
                        sesi = existing_sessions[i]
                        w_mulai = sesi.waktu_mulai
                        w_selesai = sesi.waktu_selesai
                        
                        if w_mulai and timezone.is_naive(w_mulai): w_mulai = timezone.make_aware(w_mulai)
                        if w_selesai and timezone.is_naive(w_selesai): w_selesai = timezone.make_aware(w_selesai)
                        if w_mulai: w_mulai = timezone.localtime(w_mulai)
                        if w_selesai: w_selesai = timezone.localtime(w_selesai)

                        waktu_str = f"{w_mulai.strftime('%H:%M')} - {w_selesai.strftime('%H:%M')}" if w_mulai and w_selesai else "Belum Diatur"
                        date_str = w_mulai.strftime('%d %b %Y') if w_mulai else "-"
                        
                        meetings_16.append({
                            "id": sesi.id,
                            "pertemuan_ke": i,
                            "room": sesi.ruangan if sesi.ruangan else "Belum Diatur",
                            "time": waktu_str,
                            "date": date_str,
                            "tanggal": w_mulai.strftime('%Y-%m-%d') if w_mulai else "",
                            "jam_mulai": w_mulai.strftime('%H:%M') if w_mulai else "",
                            "jam_selesai": w_selesai.strftime('%H:%M') if w_selesai else "",
                            "is_open": sesi.is_open,
                            "mode_kelas": sesi.mode_kelas,
                            "lokasi_id": sesi.lokasi_absensi_id,
                            "lokasi_nama": sesi.lokasi_absensi.nama if sesi.lokasi_absensi else None,
                        })
                    else:
                        meetings_16.append({
                            "id": None, "pertemuan_ke": i, "room": "-",
                            "time": "-", "date": "-", "tanggal": "", "jam_mulai": "", "jam_selesai": "", "is_open": False
                        })
                
                data_jadwal.append({
                    "course_id": matkul_id,
                    "course_code": kelas.mata_kuliah.kode,
                    "class_id": kelas.id,
                    "course_name": kelas.mata_kuliah.nama,
                    "details": kelas.nama_kelas,
                    "meetings": meetings_16
                })
                
            return Response(data_jadwal, status=200)
        except Exception:
            return server_error('Gagal memuat jadwal dosen.')

    def post(self, request):
        try:
            class_id = request.data.get('class_id') or request.data.get('course_id')
            pertemuan_ke = request.data.get('pertemuan_ke')
            tanggal = request.data.get('tanggal') 
            jam_mulai = request.data.get('jam_mulai') 
            jam_selesai = request.data.get('jam_selesai') 
            ruangan = request.data.get('ruangan')
            lokasi_id = request.data.get('lokasi_id')

            if not all([class_id, pertemuan_ke, tanggal, jam_mulai, jam_selesai]):
                return Response({'error': 'Data jadwal belum lengkap.'}, status=400)

            try:
                pertemuan_ke = int(pertemuan_ke)
            except (TypeError, ValueError):
                return Response({'error': 'Pertemuan ke harus berupa angka.'}, status=400)

            if pertemuan_ke < 1 or pertemuan_ke > 16:
                return Response({'error': 'Pertemuan ke harus antara 1 sampai 16.'}, status=400)
            
            waktu_mulai_dt = timezone.make_aware(datetime.strptime(f"{tanggal} {jam_mulai}", "%Y-%m-%d %H:%M"))
            waktu_selesai_dt = timezone.make_aware(datetime.strptime(f"{tanggal} {jam_selesai}", "%Y-%m-%d %H:%M"))
            if waktu_selesai_dt <= waktu_mulai_dt:
                return Response({'error': 'Jam selesai harus lebih besar dari jam mulai.'}, status=400)
            dosen_obj = request.user.dosen_profile 
            
            kelas_obj = Kelas.objects.filter(id=class_id, dosen=dosen_obj).select_related('mata_kuliah').first()
            if not kelas_obj:
                return Response({'error': 'Kelas tidak ditemukan untuk dosen ini.'}, status=400)

            if SesiAbsensi.objects.filter(kelas=kelas_obj, pertemuan_ke=pertemuan_ke).exists():
                return Response({'error': f'Pertemuan ke-{pertemuan_ke} sudah memiliki jadwal.'}, status=409)

            lokasi = None
            if lokasi_id:
                lokasi = LokasiAbsensi.objects.filter(id=lokasi_id, is_active=True).first()
                if not lokasi:
                    return Response({'error': 'Lokasi absensi tidak ditemukan atau tidak aktif.'}, status=400)
            
            sesi_baru = SesiAbsensi.objects.create(
                kelas=kelas_obj, 
                lokasi_absensi=lokasi,
                pertemuan_ke=pertemuan_ke,
                waktu_mulai=waktu_mulai_dt,
                waktu_selesai=waktu_selesai_dt,
                ruangan=lokasi.nama if lokasi else ruangan,
                is_open=False,
                mode_kelas='OFFLINE',
                latitude_pusat=lokasi.latitude if lokasi else -0.249512, 
                longitude_pusat=lokasi.longitude if lokasi else 100.627465,
                radius_toleransi=lokasi.radius_toleransi if lokasi else 50.0
            )
            
            semua_mhs = kelas_obj.mahasiswa_terdaftar.all()
            Notifikasi.objects.bulk_create([
                Notifikasi(
                    mahasiswa=m, 
                    judul="Jadwal Baru", 
                    pesan=f"Pertemuan ke-{pertemuan_ke} untuk {kelas_obj.mata_kuliah.nama} telah dijadwalkan pada {tanggal} jam {jam_mulai}."
                ) for m in semua_mhs
            ])
            write_audit_log(
                request,
                'CREATE_SCHEDULE',
                sesi=sesi_baru,
                detail={
                    'course_id': kelas_obj.mata_kuliah_id,
                    'class_id': kelas_obj.id,
                    'pertemuan_ke': pertemuan_ke,
                    'tanggal': tanggal,
                    'jam_mulai': jam_mulai,
                    'jam_selesai': jam_selesai,
                    'ruangan': sesi_baru.ruangan,
                    'lokasi_id': lokasi.id if lokasi else None,
                },
            )
            
            return Response({'message': 'Jadwal berhasil ditambahkan!'}, status=201)
            
        except Exception:
            return server_error('Gagal menyimpan jadwal dosen.')

    def put(self, request):
        try:
            sesi_id = request.data.get('sesi_id')
            tanggal = request.data.get('tanggal')
            jam_mulai = request.data.get('jam_mulai')
            jam_selesai = request.data.get('jam_selesai')
            ruangan = request.data.get('ruangan')
            lokasi_id = request.data.get('lokasi_id')

            if not all([sesi_id, tanggal, jam_mulai, jam_selesai]):
                return Response({'error': 'Data jadwal belum lengkap.'}, status=400)

            sesi = SesiAbsensi.objects.select_related('kelas__dosen').get(id=sesi_id, kelas__dosen__user=request.user)
            if Kehadiran.objects.filter(sesi_absensi=sesi).exists():
                return Response({'error': 'Jadwal yang sudah memiliki data absensi tidak bisa diubah.'}, status=409)

            waktu_mulai_dt = timezone.make_aware(datetime.strptime(f"{tanggal} {jam_mulai}", "%Y-%m-%d %H:%M"))
            waktu_selesai_dt = timezone.make_aware(datetime.strptime(f"{tanggal} {jam_selesai}", "%Y-%m-%d %H:%M"))
            if waktu_selesai_dt <= waktu_mulai_dt:
                return Response({'error': 'Jam selesai harus lebih besar dari jam mulai.'}, status=400)

            lokasi = None
            if lokasi_id:
                lokasi = LokasiAbsensi.objects.filter(id=lokasi_id, is_active=True).first()
                if not lokasi:
                    return Response({'error': 'Lokasi absensi tidak ditemukan atau tidak aktif.'}, status=400)

            sesi.lokasi_absensi = lokasi
            sesi.waktu_mulai = waktu_mulai_dt
            sesi.waktu_selesai = waktu_selesai_dt
            sesi.ruangan = lokasi.nama if lokasi else ruangan or sesi.ruangan
            sesi.latitude_pusat = lokasi.latitude if lokasi else sesi.latitude_pusat
            sesi.longitude_pusat = lokasi.longitude if lokasi else sesi.longitude_pusat
            sesi.radius_toleransi = lokasi.radius_toleransi if lokasi else sesi.radius_toleransi
            sesi.is_open = False
            sesi.save()

            write_audit_log(
                request,
                'UPDATE_SCHEDULE',
                sesi=sesi,
                detail={'reschedule': True, 'tanggal': tanggal, 'jam_mulai': jam_mulai, 'jam_selesai': jam_selesai, 'lokasi_id': lokasi.id if lokasi else None},
            )

            return Response({'message': 'Jadwal berhasil diperbarui.'}, status=200)
        except SesiAbsensi.DoesNotExist:
            return Response({'error': 'Jadwal tidak ditemukan.'}, status=404)
        except Exception:
            return server_error('Gagal memperbarui jadwal dosen.')

    def delete(self, request):
        try:
            sesi_id = request.data.get('sesi_id') or request.query_params.get('sesi_id')
            if not sesi_id:
                return Response({'error': 'ID sesi wajib dikirim.'}, status=400)

            sesi = SesiAbsensi.objects.get(id=sesi_id, kelas__dosen__user=request.user)
            if Kehadiran.objects.filter(sesi_absensi=sesi).exists() or PengajuanAbsensi.objects.filter(sesi_absensi=sesi).exists():
                return Response({'error': 'Jadwal yang sudah memiliki data absensi atau pengajuan tidak bisa dihapus.'}, status=409)

            write_audit_log(
                request,
                'DELETE_SCHEDULE',
                sesi=sesi,
                detail={'delete_schedule': True, 'sesi_id': sesi.id},
            )
            sesi.delete()
            return Response({'message': 'Jadwal berhasil dihapus.'}, status=200)
        except SesiAbsensi.DoesNotExist:
            return Response({'error': 'Jadwal tidak ditemukan.'}, status=404)
        except Exception:
            return server_error('Gagal menghapus jadwal dosen.')


class LokasiAbsensiAPI(APIView):
    permission_classes = [IsDosen]

    def get(self, request):
        try:
            lokasi_list = LokasiAbsensi.objects.filter(is_active=True).order_by('nama')
            return Response([
                {
                    'id': lokasi.id,
                    'nama': lokasi.nama,
                    'deskripsi': lokasi.deskripsi,
                    'latitude': lokasi.latitude,
                    'longitude': lokasi.longitude,
                    'radius_toleransi': lokasi.radius_toleransi,
                }
                for lokasi in lokasi_list
            ], status=200)
        except Exception:
            return server_error('Gagal memuat lokasi absensi.')

# ========================================================
# 9. API NOTIFIKASI MAHASISWA
# ========================================================
class NotifikasiAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            if request.user.role == 'Dosen':
                notif_list = Notifikasi.objects.filter(dosen__user=request.user).order_by('-created_at')[:10]
            else:
                notif_list = Notifikasi.objects.filter(mahasiswa__user=request.user).order_by('-created_at')[:10]

            data = [{
                "id": n.id, "judul": n.judul, "pesan": n.pesan,
                "is_read": n.is_read, "waktu": timezone.localtime(n.created_at).strftime("%d %b %H:%M")
            } for n in notif_list]
            return Response(data, status=200)
        except Exception:
            return server_error('Gagal memuat notifikasi.')

    def post(self, request):
        try:
            if request.user.role == 'Dosen':
                Notifikasi.objects.filter(dosen__user=request.user, is_read=False).update(is_read=True)
            else:
                Notifikasi.objects.filter(mahasiswa__user=request.user, is_read=False).update(is_read=True)
            return Response({'message': 'Semua notifikasi ditandai sudah dibaca'}, status=200)
        except Exception:
            return server_error('Gagal memperbarui notifikasi.')


class ProtectedMediaAPI(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, file_path):
        signature = request.query_params.get('signature')
        if not signature:
            return Response({'error': 'Media URL tidak valid.'}, status=403)

        try:
            payload = signing.loads(
                signature,
                salt=SIGNED_MEDIA_SALT,
                max_age=settings.SIGNED_MEDIA_URL_MAX_AGE_SECONDS,
            )
        except signing.BadSignature:
            return Response({'error': 'Media URL tidak valid atau sudah kedaluwarsa.'}, status=403)

        signed_path = payload.get('path')
        if signed_path != file_path:
            return Response({'error': 'Media URL tidak valid.'}, status=403)

        resolved_path = resolve_media_path(signed_path)
        if not resolved_path:
            return Response({'error': 'File tidak ditemukan.'}, status=404)

        content_type = mimetypes.guess_type(resolved_path.name)[0] or 'application/octet-stream'
        return FileResponse(open(resolved_path, 'rb'), content_type=content_type)

# ========================================================
# 10. API REKAP LAPORAN (REPORTS) DOSEN
# ========================================================
class DosenReportAPI(APIView):
    permission_classes = [IsDosen]

    def get(self, request):
        try:
            class_id = request.query_params.get('class_id') or request.query_params.get('course_id')
            period = request.query_params.get('period', 'semester')
            
            if class_id and class_id != "null":
                kelas_obj = Kelas.objects.filter(id=class_id, dosen__user=request.user).select_related('mata_kuliah', 'dosen__user').first()
                if not kelas_obj:
                    return Response({'error': 'Kelas tidak ditemukan.'}, status=404)

                sesi_course = SesiAbsensi.objects.filter(
                    kelas=kelas_obj,
                ).order_by('pertemuan_ke')
                
                if not sesi_course.exists():
                    return Response({'error': 'Belum ada sesi kelas untuk mata kuliah ini'}, status=404)
                
                mata_kuliah_nama = kelas_obj.mata_kuliah.nama
                semua_mahasiswa = kelas_obj.mahasiswa_terdaftar.all()
                total_mhs = semua_mahasiswa.count()

                filtered_sesi = sesi_course
                hari_ini = timezone.localdate()
                if period == 'week':
                    awal_minggu = hari_ini - timedelta(days=hari_ini.weekday())
                    akhir_minggu = awal_minggu + timedelta(days=7)
                    filtered_sesi = filtered_sesi.filter(
                        waktu_mulai__date__gte=awal_minggu,
                        waktu_mulai__date__lt=akhir_minggu,
                    )
                elif period == 'month':
                    filtered_sesi = filtered_sesi.filter(
                        waktu_mulai__year=hari_ini.year,
                        waktu_mulai__month=hari_ini.month,
                    )
                elif period != 'semester':
                    return Response({'error': 'Periode laporan tidak valid.'}, status=400)
                
                recent_sessions = filtered_sesi.order_by('-waktu_mulai')[:5]
                logs_data = []
                
                for sesi in recent_sessions:
                    fulfilled_count = Kehadiran.objects.filter(sesi_absensi=sesi, status__in=FULFILLED_ATTENDANCE_STATUSES).count()
                    waktu = sesi.waktu_mulai
                    if timezone.is_naive(waktu): waktu = timezone.make_aware(waktu)
                    
                    logs_data.append({
                        "id": sesi.id,
                        "date": timezone.localtime(waktu).strftime('%d %b %Y'),
                        "meeting": f"Pertemuan {sesi.pertemuan_ke}",
                        "present": fulfilled_count,
                        "absent": max(0, total_mhs - fulfilled_count),
                        "persentase": round((fulfilled_count / total_mhs) * 100) if total_mhs > 0 else 0
                    })
                
                trend_data = [log["persentase"] for log in reversed(logs_data)]
                trend_labels = [log["meeting"].replace("Pertemuan ", "P") for log in reversed(logs_data)]
                
                total_hadir_semua = Kehadiran.objects.filter(sesi_absensi__in=filtered_sesi, status__in=FULFILLED_ATTENDANCE_STATUSES).count()
                total_potensi = filtered_sesi.count() * total_mhs
                overall_rate = round((total_hadir_semua / total_potensi) * 100) if total_potensi > 0 else 0
                
                hadir_dict = {}
                for k in Kehadiran.objects.filter(sesi_absensi__in=filtered_sesi):
                    hadir_dict[(k.mahasiswa.nim, k.sesi_absensi.pertemuan_ke)] = k.status
                
                laporan_mahasiswa = []
                for mhs in semua_mahasiswa.order_by('nim'):
                    pertemuan_data = {}
                    hadir_mhs = 0
                    for p in range(1, 17):
                        status = hadir_dict.get((mhs.nim, p), "MANGKIR")
                        if status == "ALFA":
                            status = "MANGKIR"
                        pertemuan_data[f"P{p}"] = status
                        if status in FULFILLED_ATTENDANCE_STATUSES: hadir_mhs += 1
                    
                    laporan_mahasiswa.append({
                        "nim": mhs.nim, "nama": mhs.nama, 
                        "pertemuan": pertemuan_data, "persentase": round((hadir_mhs / 16) * 100)
                    })

                return Response({
                    "mata_kuliah": mata_kuliah_nama,
                    "metadata": {
                        "kode_mata_kuliah": kelas_obj.mata_kuliah.kode,
                        "kelas": kelas_obj.nama_kelas,
                        "ruangan": sesi_course.first().ruangan or "-",
                        "dosen": kelas_obj.dosen.nama,
                        "semester": kelas_obj.mata_kuliah.semester,
                        "sks": "-",
                        "program_studi": str(semua_mahasiswa.first().prodi) if semua_mahasiswa.exists() and semua_mahasiswa.first().prodi else "-",
                    },
                    "summary": {
                        "trend": trend_data, "trendLabels": trend_labels,
                        "overallRate": overall_rate, "logs": logs_data
                    },
                    "rekap": laporan_mahasiswa 
                }, status=200)

            else:
                kelas_list = Kelas.objects.filter(dosen__user=request.user).select_related('mata_kuliah').order_by('mata_kuliah__nama', 'nama_kelas')
                courses_data = [
                    {
                        "id": kelas.id,
                        "course_id": kelas.mata_kuliah_id,
                        "nama": f"{kelas.mata_kuliah.nama} - {kelas.nama_kelas}",
                        "mata_kuliah": kelas.mata_kuliah.nama,
                        "kelas": kelas.nama_kelas,
                    }
                    for kelas in kelas_list
                ]
                return Response(courses_data, status=200)

        except Exception:
            return server_error('Gagal memuat laporan dosen.')
