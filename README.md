# University Management System (UMS - CEN317)

Python 3.10+ / Django tabanlı, rol bazlı yetkilendirme (RBAC), DAG tabanlı ders ön koşul doğrulaması ve PostgreSQL satır kilitleme (`select_for_update`) destekli Üniversite Yönetim Sistemi.

## Kurulum ve Çalıştırma

1. Proje dizinine geçin:
   ```bash
   cd university_management_system
   ```

2. Gerekli paketleri yükleyin:
   ```bash
   pip install -r requirements.txt
   ```

3. Veritabanı yapılandırması (PostgreSQL 16):
   - `.env.example` dosyasını `.env` olarak kopyalayıp kendi PostgreSQL bilgilerinizi girin (`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`).
   - Docker ile PostgreSQL 16 başlatmak için:
     ```bash
     docker compose up -d
     ```
   - Yerel PostgreSQL 16 kullanıyorsanız `ums_db` veritabanını oluşturun:
     ```sql
     CREATE DATABASE ums_db;
     ```
   - Yerel PostgreSQL 16 (kurulu `ums_pgdata` kümesi) kapalıysa başlatmak için:
     ```powershell
     .\start_postgres.ps1
     ```
   - PostgreSQL sunucusu yoksa veya `USE_SQLITE=1` ayarlanırsa otomatik olarak `db.sqlite3` fallback kullanılır.

4. Migrasyonları ve örnek verileri çalıştırın:
   ```bash
   python manage.py makemigrations
   python manage.py migrate
   python manage.py seed_data
   ```

   İlk kurulumda 10 örnek dersin saatleri de yüklenir. SEC201 ve SEC202 çakışma kontrolünü denemek için aynı saattedir.
   Daha önce örnek verileri yüklediyseniz, `python manage.py migrate` sonrasında yalnızca
   `python manage.py seed_data --meetings-only` çalıştırın. Bu seçenek 2026-2027 Güz dönemindeki
   saati olmayan örnek dersleri tamamlar. Mevcut saatleri, şifreleri, kayıtları ve notları değiştirmez.

5. Geliştirme sunucusunu başlatın:
   ```bash
   python manage.py runserver
   ```
   Tarayıcıdan `http://127.0.0.1:8000/login/` adresine gidin.

## Testleri Çalıştırma

Eşzamanlılık (ThreadPoolExecutor), DAG döngü engelleme, ön koşul doğrulama ve RBAC testlerini çalıştırmak için:

```bash
python manage.py test
```

## Örnek Test Kullanıcıları (`seed_data`)

Tüm kullanıcıların şifresi: **`Test1234!`**

| Rol | Kullanıcı Adı | Ad Soyad / Bilgi | Panel Yönlendirmesi |
| :--- | :--- | :--- | :--- |
| Yönetici (`ADMIN`) | `admin1` | Sistem Yöneticisi (`is_superuser=True`) | `/dashboard/admin/` |
| Akademisyen (`ACADEMIC`) | `hoca1` | Dr. Öğr. Üyesi Ahmet Yılmaz | `/dashboard/staff/` |
| Öğrenci (`STUDENT`) | `ogr1` | Maksude Meydanoğulları (`2023555064`) — `CEN101` notu `85 (BA)` | `/dashboard/student/` |
| Öğrenci (`STUDENT`) | `ogr2` | Alperen Özcan (`2023555066`) — Ön koşul yok (`CEN201` engelli) | `/dashboard/student/` |
| Öğrenci (`STUDENT`) | `ogr3` | Doğan Murt (`2023555065`) | `/dashboard/student/` |

### Örnek Dersler (`2026-2027 Güz`)
- **CEN101 - Programlama I** (Kontenjan: 30)
- **CEN201 - Veri Yapıları** (Kontenjan: 30, Ön Koşul: `CEN101`)
- **CEN203 - Sayısal Tasarım** (Kontenjan: 1 — Son kontenjan ve eşzamanlılık testi için)
