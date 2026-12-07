"""Isi Peta Kebun dengan lokasi contoh supaya peta web dan mobile tidak kosong saat demo.

Pakai:  python manage.py seed_map
Aman dijalankan berulang: lokasi dicari berdasarkan nama, jadi tidak ada duplikat.
Lokasi contoh tidak punya pemilik (``owner`` kosong), artinya dikelola Admin.
Semua nama dan alamat di bawah ini fiktif, hanya untuk demo.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand

from map_module.models import Location

K = Location.Kind
V = Location.DetailVisibility

# (jenis, nama, lat, lng, wilayah, komoditas, jadwal, deskripsi, alamat, kontak, visibilitas)
LOCATIONS = [
    (K.COMMUNITY_GARDEN, 'Kebun Komunitas Kukusan', '-6.368120', '106.822410', 'Kukusan, Depok',
     'Selada, kangkung, bayam', 'Sabtu–Minggu 07.00–10.00',
     'Kebun bersama warga RW 05. Terbuka untuk relawan yang ingin belajar menanam.',
     'Jl. Kukusan Raya Gg. Melati (contoh)', '', V.PUBLIC),
    (K.COMMUNITY_GARDEN, 'Taman Pangan Margonda', '-6.371950', '106.832870', 'Beji, Depok',
     'Cabai, tomat, terong', 'Setiap hari 16.00–18.00',
     'Lahan tidur yang diubah warga menjadi taman pangan. Ada kelas kompos tiap bulan.',
     'Belakang Jl. Margonda Raya (contoh)', '', V.MEMBERS),
    (K.FARMER_GARDEN, 'Kebun Hidroponik Pak Darto', '-6.357310', '106.829900', 'Srengseng Sawah, Jakarta Selatan',
     'Selada romaine, pakcoy, kangkung', 'Senin–Jumat 08.00–15.00',
     'Rak hidroponik NFT di atap rumah. Bisa beli langsung atau titip pesan dulu.',
     'Jl. Moh. Kahfi II (contoh)', '0812-0000-1111 (contoh)', V.MEMBERS),
    (K.FARMER_GARDEN, 'Kebun Atap Bu Ratna', '-6.380540', '106.817160', 'Kukusan, Depok',
     'Kemangi, seledri, daun bawang', 'Sabtu 09.00–11.00',
     'Kebun atap kecil dengan tanaman bumbu dapur.',
     'Perumahan Kukusan Asri Blok C (contoh)', '0813-0000-2222 (contoh)', V.PRIVATE),
    (K.MERCHANT, 'Lapak Sayur Segar Beji', '-6.374420', '106.825760', 'Beji, Depok',
     'Sayuran daun, buah lokal', 'Selasa–Minggu 06.00–12.00',
     'Lapak hasil kebun anggota komunitas, harga langsung dari petani.',
     'Pasar Kemiri Muka Blok A (contoh)', '0857-0000-3333 (contoh)', V.PUBLIC),
    (K.PICKUP_POINT, 'Titik Ambil Kompos Stasiun UI', '-6.360880', '106.831680', 'Pondok Cina, Depok',
     'Kompos daun, pupuk kascing, bibit', 'Rabu & Sabtu 16.00–18.00',
     'Ambil pesanan kompos dan bibit di sini. Bawa wadah sendiri ya.',
     'Dekat pintu keluar Stasiun UI (contoh)', '', V.PUBLIC),
    (K.COMMUNITY_GARDEN, 'Kebun Kota Menteng', '-6.196880', '106.832420', 'Menteng, Jakarta Pusat',
     'Sawi, bayam, jagung', 'Minggu 07.00–10.00',
     'Kebun komunitas di tengah kota, sering dipakai untuk edukasi anak sekolah.',
     'Taman kota Menteng (contoh)', '', V.MEMBERS),
    (K.PICKUP_POINT, 'Titik Ambil Bibit Lenteng Agung', '-6.330530', '106.835120', 'Lenteng Agung, Jakarta Selatan',
     'Bibit cabai, bibit tomat, media tanam', 'Jumat 15.00–17.00',
     'Titik pengambilan bibit untuk anggota yang memesan lewat marketplace.',
     'Jl. Raya Lenteng Agung (contoh)', '', V.PUBLIC),
]


class Command(BaseCommand):
    help = 'Tambahkan lokasi contoh ke Peta Kebun (aman dijalankan berulang).'

    def handle(self, *args, **options):
        created = 0
        for kind, name, lat, lng, area, commodities, schedule, desc, address, contact, visibility in LOCATIONS:
            _, is_new = Location.objects.update_or_create(
                name=name,
                owner=None,
                defaults={
                    'kind': kind,
                    'latitude': Decimal(lat),
                    'longitude': Decimal(lng),
                    'area': area,
                    'commodities': commodities,
                    'schedule': schedule,
                    'description': desc,
                    'address': address,
                    'contact_info': contact,
                    'detail_visibility': visibility,
                    'is_active': True,
                },
            )
            created += is_new
        self.stdout.write(
            self.style.SUCCESS(f'Peta Kebun: {created} lokasi baru, {len(LOCATIONS) - created} diperbarui.')
        )
