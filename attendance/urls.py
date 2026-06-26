from django.urls import path
from .views import (
    CustomLoginAPI, 
    RegisterFaceAPI, 
    VerifyAttendanceAPI, 
    JadwalHariIniAPI, 
    HistoryAPI, 
    PengajuanAbsensiAPI,
    ProfileAPI,
    LiveMonitoringAPI,
    DosenScheduleAPI,
    LokasiAbsensiAPI,
    NotifikasiAPI,
    DosenReportAPI,
    DosenPengajuanAbsensiAPI,
    ProtectedMediaAPI
)

urlpatterns = [
    path('api/login/', CustomLoginAPI.as_view(), name='login'),
    
    path('api/register-face/', RegisterFaceAPI.as_view(), name='register-face'),
    path('api/verify-attendance/', VerifyAttendanceAPI.as_view(), name='verify-attendance'), 
    
    path('api/jadwal/', JadwalHariIniAPI.as_view(), name='jadwal-hari-ini'),
    path('api/history/', HistoryAPI.as_view(), name='history'),
    path('api/pengajuan-absensi/', PengajuanAbsensiAPI.as_view(), name='pengajuan-absensi'),
    
    path('api/profile/', ProfileAPI.as_view(), name='profile-api'),

    path('api/dosen/monitoring/', LiveMonitoringAPI.as_view(), name='dosen_monitoring'),
    path('api/dosen/schedule/', DosenScheduleAPI.as_view(), name='dosen_schedule'), 
    path('api/dosen/lokasi/', LokasiAbsensiAPI.as_view(), name='dosen_lokasi'), 
    path('api/dosen/pengajuan-absensi/', DosenPengajuanAbsensiAPI.as_view(), name='dosen_pengajuan_absensi'),
    
    path('api/notifikasi/', NotifikasiAPI.as_view(), name='notifikasi'),
    path('api/media/<path:file_path>', ProtectedMediaAPI.as_view(), name='protected-media'),

    path('api/dosen/report/', DosenReportAPI.as_view(), name='dosen_report'),
]
