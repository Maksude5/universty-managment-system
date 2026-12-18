# University Management System (UMS - CEN317)

Python 3.10+ / Django tabanlı, rol bazlı yetkilendirme (RBAC), DAG tabanlı ders ön koşul doğrulaması ve PostgreSQL satır kilitleme (`select_for_update`) destekli Üniversite Yönetim Sistemi.

## Kurulum ve Çalıştırma

1. Proje dizinine geçin:
   ```bash
   cd universty-managment-system
   ```

2. Gerekli paketleri yükleyin:
   ```bash
   python -m pip install -r requirements.txt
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

4. İlk kurulumda boş bir geliştirme veritabanında çalıştırın. Tam `seed_data` komutu mevcut örnek hesapların parolalarını ve bazı notlarını yeniden yazar.
   ```bash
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

## Mevcut kurulumu güncelleme

Projeyi güncelledikten sonra aynı Python ortamını ve veritabanını kullanın.

```powershell
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py check
python manage.py runserver
```

Mevcut örnek verilerin sadece ders saatleri eksikse sunucuyu başlatmadan önce
`python manage.py seed_data --meetings-only` çalıştırın. Yeni bir kurulumda
`seed_data` zaten bu saatleri ekler. Yukarıdaki komutları Windows'ta sanal ortam
etkin değilse `python` yerine `.\.venv\Scripts\python.exe` ile çalıştırabilirsiniz.

Beklenmedik şekilde boş ekran veya eksik kullanıcı görürseniz kullanılan veritabanını kontrol edin.
PostgreSQL bağlantısı kurulamadığında SQLite devreye girebilir.

```powershell
python manage.py shell -c "from django.db import connection; print(connection.vendor, connection.settings_dict['NAME'])"
```

## Kayıt ve yetki kuralları

- Bekleyen ve onaylı kayıtlar kontenjanı kullanır. Reddedilen veya çıkarılan başvuru yer açar.
- Tek tek başvuruları öğrenci ayrıntısında reddedebilirsiniz. Onay işlemi öğrencinin bekleyen derslerini birlikte işler.
- Bölüm yöneticileri kendi bölümlerinin öğrencilerini yönetir. Genel takvimi yönetmek için merkezi yönetici gerekir.
- Öğrencinin haftalık programında aktif dönemin onaylı dersleri bulunur. Bekleyen dersler de çakışma kontrolüne dahildir.
- Yoklama ve not formlarında bir giriş geçersizse o formun değişiklikleri kaydedilmez.

## Testleri Çalıştırma

Eşzamanlılık (ThreadPoolExecutor), DAG döngü engelleme, ön koşul doğrulama ve RBAC testlerini çalıştırmak için:

```bash
python manage.py test
```

## Örnek Test Kullanıcıları (`seed_data`)

Tüm kullanıcıların şifresi: **`Test1234!`**

Öğrenciler **öğrenci numarası**, **üniversite e-postası** (`<ogrenci_no>@ums.edu.tr`) veya **kullanıcı adı** ile giriş yapabilir. Girişte öğrenci numarasındaki bölüm kodu (`2023555064` → `555` CEN, `2023556001` → `556` EEE) veritabanındaki kayıtlı bölümle doğrulanır ve ilgili bölümün ders/yönetici ekranı açılır.

| Rol | Kullanıcı Adı | Öğrenci No / E-posta | Bölüm / Bilgi |
| :--- | :--- | :--- | :--- |
| Merkezi Yönetici | `admin1` | `admin1@ums.edu.tr` | Tüm bölümler (`is_superuser=True`) |
| Bölüm Yöneticisi | `admin_cen` | `admin.cen@ums.edu.tr` | **CEN (555)** — Bilgisayar Mühendisliği |
| Bölüm Yöneticisi | `admin_eee` | `admin.eee@ums.edu.tr` | **EEE (556)** — Elektrik-Elektronik Mühendisliği |
| Akademisyen | `hoca1` | `hoca1@ums.edu.tr` | **CEN (555)** — Dr. Öğr. Üyesi Ahmet Yılmaz |
| Akademisyen | `hoca_eee` | `hoca.eee@ums.edu.tr` | **EEE (556)** — Doç. Dr. Zeynep Kaya |
| Öğrenci | `ogr1` | `2023555064` / `2023555064@ums.edu.tr` | **CEN (555)** — Maksude Meydanoğulları (GANO 3.50, 45 AKTS) |
| Öğrenci | `ogr2` | `2023555066` / `2023555066@ums.edu.tr` | **CEN (555)** — Alperen Özcan (35 AKTS) |
| Öğrenci | `ogr3` | `2023555065` / `2023555065@ums.edu.tr` | **CEN (555)** — Doğan Murt (GANO 1.50, 35 AKTS) |
| Öğrenci | `ogr_eee` | `2023556001` / `2023556001@ums.edu.tr` | **EEE (556)** — Elif Demir (GANO 3.50, 45 AKTS) |

### Örnek Dersler (`2026-2027 Güz`)
- **CEN (555):** `CEN101`, `CEN201` (ön koşul `CEN101`), `CEN203` (kontenjan 1), `MAT101`, `FIZ101`, `CEN205`, `CEN207`, `CEN209`, `SEC201`, `SEC202` (saat çakışma demosu)
- **EEE (556):** `EEE101`, `EEE201` (ön koşul `EEE101`), `EEE203`, `EEE205`, `EEE207`, `EEE209`, `EEE211`, `EEE_SEC1`, `EEE_SEC2`

## Canlıya Alma (Render — Ücretsiz Django + PostgreSQL)

Proje `render.yaml` Blueprint ve `build.sh` ile Render'a tek tıkla deploy edilmeye hazırdır:
1. [render.com](https://render.com) üzerinde GitHub hesabınızla oturum açın.
2. **New → Blueprint** seçeneğine tıklayıp `Maksude5/universty-managment-system` reposunu bağlayın.
3. Render `render.yaml` dosyasını okuyup otomatik olarak `ums-db` (PostgreSQL) ve `ums-cen317` (Django / Gunicorn + WhiteNoise) servislerini oluşturur; ilk kurulumda `collectstatic`, `migrate` ve `seed_data` otomatik çalışır.
