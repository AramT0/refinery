# v2.0 Tasarım Belgesi — Bağlantılı Çoklu Dosya Analizi

**Durum:** Taslak, onay bekliyor
**Tarih:** 4 Aralık 2026
**Temel:** v1.0 (commit `2db0061`)

## 1. Amaç

v1.0 tek bir Python dosyasını analiz eder ve iyileştirir. v2.0 ise bir proje dizinindeki tüm Python dosyalarını **birbiriyle bağlantılı** olarak ele alır:

- Proje dizinindeki tüm kaynak ve test dosyaları otomatik bulunur.
- Dosyalar arasındaki `import` ilişkileri bir bağımlılık grafiğine dönüştürülür.
- Bir dosya iyileştirilirken LLM, o dosyanın kullandığı ve onu kullanan dosyaları da bağlam olarak görür.
- Başka dosyaların kullandığı fonksiyon ve sınıfların imzası korunur. Bu, motor tarafından AST ile denetlenir.
- Değişiklikler **hepsi ya da hiçbiri** ilkesiyle uygulanır. Tüm projenin test paketi birlikte çalıştırılır. Herhangi bir sorun çıkarsa tüm dosyalar geri alınır.

v1.0 araçları (`analyze_code`, `improve_code`, `apply_approved_code`) aynen kalır. v2.0 yanlarına üç yeni proje aracı ekler.

## 2. Verilen kararlar

| Konu | Karar |
|---|---|
| Kapsam | `project_root` altındaki tüm `.py` dosyaları (dışlanan dizinler hariç) |
| Uygulama | Hepsi ya da hiçbiri: tek hash manifesti, tek backup seti, toplu geri alma |
| Tempo | Aşama aşama, her aşama ayrı commit ve onay |

## 3. Akış

```text
improve_project(project_root, project_key)
│
├─ 1. Keşif        project_scanner     → kaynak dosyalar, test dosyaları
├─ 2. Grafik       dependency_graph    → import ilişkileri, public API
├─ 3. Baseline     sandbox (proje)     → tüm test paketi orijinal kodla geçmeli
├─ 4. Analiz       sonar + scoring     → dosya bazında skor, proje skoru
│
├─ 5. Deneme döngüsü (max_attempts)
│   ├─ Eşiğin altındaki dosyaları seç (en fazla max_files_per_run)
│   ├─ Her dosya için: bağlamlı prompt → LLM → syntax → API uyumluluğu
│   ├─ Tüm adayları birlikte sandbox'ta test et
│   │   └─ Başarısızsa: her adayı tek tek test et, bozanları çıkar, kalanları tekrar test et
│   ├─ Test edilmemiş modül değiştiyse → review_required (onay gerekir)
│   └─ Aksi halde → manifest kontrolü → backup seti → yaz → yeniden analiz
│       └─ Toplam ceza arttıysa veya hata olduysa → tümünü geri al (rolled_back)
│
└─ 6. Sonuç        proje raporu + dosya bazında özet
```

## 4. Bileşenler

**Modül düzeni (v2.2 sonrası birleştirme):**

| Modül | Sorumluluk |
|---|---|
| `analysis.py` | Tek dosya ve proje SonarQube analizi (eski `workflow.run_analysis` + `project_workflow`). Dosya değiştirmez. |
| `improvement.py` | İyileştirme akışı: test hazırlama, LLM denemeleri, aday doğrulama, uygulama ve geri alma (eski `main.py` + `workflow` adımları). Proje iyileştirmesi de buraya eklenecek. |
| `approval.py` | Onaylanmış önerilerin uygulanması. |
| `validation.py` | Tüm doğrulamalar: MCP argümanları (yol, key) ile LLM kodu ve testleri (eski `config` doğrulayıcıları dahil). |
| `config.py` | Yalnızca ortam ve ayar dosyası yükleme. |

### 4.1 Proje keşfi — `project_scanner.py` (yeni)

```python
discover_project_files(project_root) -> ProjectFiles
# ProjectFiles: source_files, test_files (project_root'a göreli Path listeleri)
```

- **Dışlanan dizinler:** `.venv`, `venv`, `env`, `.git`, `__pycache__`, `.scannerwork`, `backups`, `reports`, `build`, `dist`, `node_modules`, `site-packages` ve `.` ile başlayan tüm dizinler.
- **Test dosyası sayılanlar:** `test_*.py`, `*_test.py`, `conftest.py` ve `tests/` ya da `test/` dizini altındaki tüm dosyalar.
- **Sınırlar:**
  - `max_project_files` (varsayılan 200). Aşılırsa `project_too_large` hatası döner.
  - Sembolik bağlantılar (symlink/junction) izlenmez. Böylece kök dışına çıkılamaz.

### 4.2 Bağımlılık grafiği — `dependency_graph.py` (yeni)

```python
build_dependency_graph(project_root, project_files) -> DependencyGraph
# graph.imports[module]    → bu modülün import ettiği proje modülleri
# graph.dependents[module] → bu modülü import eden proje modülleri
# graph.tests_for[module]  → bu modülü doğrudan import eden test dosyaları

extract_public_api(source_code) -> dict[str, str]
# Üst düzey public fonksiyon/sınıf adı → imza metni, örn. "calculate_total(prices)"

find_api_breaks(original_code, candidate_code, used_names) -> list[str]
```

- **Modül adı çözümleme:** Dosya yolundan modül adı üretilir, örn. `shop/cart.py` → `shop.cart`. Arama kökleri `project_root` ve varsa `project_root/src` olur.
- **Desteklenen importlar:** `import a.b`, `from a.b import c`, göreli importlar (`from . import x`, `from ..pkg import y`).
- **Dış kütüphaneler:** Proje dışındaki modüller (standart kütüphane, `requests` vb.) grafiğe girmez.
- **Dinamik importlar:** `importlib`, `__import__` desteklenmez. Rapora uyarı olarak yazılır.
- **Döngüsel importlar:** Hata sayılmaz, rapora bilgi olarak eklenir.
- **Kullanılan adlar:** `used_names`, bağımlı modüllerin bu modülden import ettiği veya `module.name` biçiminde eriştiği adlardır.

**Bilinen sınırlar (2.1 incelemesi):**

- **İmza karşılaştırması katıdır.** Yalnızca bir tip anotasyonu ya da varsayılan değer değişse bile "changed" sayılır. Bu koruyucu yönde bir hatadır.
- **Dataclass alanları denetlenmez.** `@dataclass` alanlarından üretilen `__init__` görmezden gelinir. Alan değişikliklerini sandbox testlerinin yakalaması gerekir.
- **Yerel değişkenler yanlış eşleşebilir.** Bir yerel değişken, import edilmiş bir modülle aynı adı taşıyorsa (`cart = Cart()`, ardından `cart.total`), `total` yanlışlıkla "kullanılan ad" sayılabilir. Bu da yalnızca korumayı sıkılaştırır.
- **Modül adı çakışmaları raporlanır.** `app.py` ile `src/app.py` gibi aynı modül adını alan dosyalarda ilki tutulur, diğeri `duplicate_modules` listesine yazılır. Kökteki `__init__.py` gibi import adı olmayan dosyalar `unnamed_files` listesine yazılır.
- **Sözdizimi hatası olan orijinal dosya.** Orijinal dosya parse edilemiyorsa `extract_public_api` `SyntaxError` verir. Çağıran taraf (Aşama 2.4) bu dosyaları iyileştirme dışında bırakmalıdır. Bu dosyalar `parse_errors` listesindedir.

**API uyumluluğu kuralı:** Başka bir proje dosyasının kullandığı bir ad aday kodda silinmişse ya da imzası değişmişse, o dosyanın adayı reddedilir. Kullanılmayan public adlar serbesttir.

### 4.3 SonarQube — `sonar.py` (genişletilir)

- `run_sonar_scan` yeni `test_paths` parametresi alır. Kaynaklar `--sonar-sources`, testler `--sonar-tests` ile verilir (virgülle ayrılmış göreli yollar). Böylece test dosyaları kaynak kuralıyla cezalandırılmaz.
- `get_sonar_issues` sayfalama yapar (`ps=500`, `p=1..n`), tüm issue'ları toplar.
- Her issue'nun `component` alanı (`project_key:shop/cart.py`) dosya yoluna çevrilir.
- v1.0 tek dosya çağrısı aynı fonksiyonları değişmeden kullanır (`tests=None`).
- **Uyarı:** Aynı `project_key` ile önce proje, sonra tek dosya analizi yapılırsa SonarQube projenin içeriğini son taramayla değiştirir. Analiz sonuçları doğru kalır, ancak SonarQube arayüzündeki geçmiş karışık görünür. Proje ve tek dosya analizleri için farklı key kullanmak önerilir.
- Sözdizimi hatası olan dosyalar SonarQube tarafından analiz edilemez ve issue'suz görünür. Bu yüzden skorları 100 olsa da `passed: false` ve `parse_error: true` olarak işaretlenir.

### 4.4 Puanlama — `scoring.py` (genişletilir)

- **Dosya skoru:** v1.0 formülü aynen kullanılır, yani `100 - ceza` (en düşük 0). Bir issue'nun birden fazla etkisi varsa (örn. HIGH güvenilirlik + HIGH bakım) her etki ayrı cezalandırılır.
- **Eşik: 96** (önceden 99). Anlamı: MEDIUM veya daha ağır sorun yok, en fazla 2 LOW. 99'da tek bir LOW issue bile LLM çağrısı başlatıyordu; proje modunda bu, önemsiz sorunlar için çok sayıda çağrı demek.
- **Proje skoru:** Kaynak dosya skorlarının ortalaması, aşağı yuvarlanmış. Böylece herhangi bir dosyada sorun varsa proje skoru 100 görünmez (100, 100, 100, 98 → 99,5 → 99).
- **Proje geçti mi:** Tüm kaynak dosyalar eşiğin üzerindeyse geçer. Ortalama, tek bir kötü dosyayı gizleyebileceği için tek başına yeterli sayılmaz.
- **Geri alma kriteri:** Projenin **toplam cezası** artarsa geri alınır. Bu, v1.0'daki "skor düştü" kuralının proje karşılığıdır.

### 4.5 Sandbox — `sandbox.py` (genişletilir)

```python
run_project_tests(project_root, project_files, overrides, test_timeout, sandbox_config) -> bool
# overrides: {relative_path: code} — aday kodlar ve üretilmiş testler
```

- Kaynak ve test dosyaları dizin yapısı korunarak geçici bir dizine kopyalanır. `overrides` içindeki dosyalar aday içerikle yazılır.
- Container'da `PYTHONPATH=/app` ile `python -m pytest` çalıştırılır.
- Mevcut güvenlik ayarları korunur: ağ kapalı, read-only, yetkiler düşürülmüş, root olmayan kullanıcı.
- Çıkış kodu yorumu v1.0 düzeltmesiyle aynıdır.
- Yeni ayar `project_test_timeout` (varsayılan 120 saniye).

**Uygulama notları (2.3):**

- Sandbox'a yalnızca `.py` dosyaları ve kökteki pytest ayar dosyaları (`pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`) kopyalanır. Testlerin okuduğu JSON/CSV gibi veri dosyaları kopyalanmaz; bu tür projelerde baseline başarısız olur.
- `overrides` yolları sandbox dizininin dışına çıkamaz (`../` reddedilir).
- Örnek projede bir tam test paketi çalıştırması yaklaşık 1 saniye sürer.

**Bilinen sınır:** Sandbox'ta yalnızca standart kütüphane ve pytest vardır. Üçüncü parti bağımlılığı olan projelerde baseline başarısız olur ve `baseline_failed` açıklamasında belirtilir. Kullanıcı `sandbox.image` ayarıyla bağımlılıkları içeren kendi image'ını verebilir. Otomatik `pip install` ağ gerektirdiği için kapsam dışıdır.

### 4.6 LLM — `llm.py` (genişletilir)

```python
create_project_fix_prompt(file_path, source_code, issues, context) -> str
```

Prompt şu bölümleri içerir:

1. Düzeltilecek dosya ve issue'ları.
2. **Kullandığı modüller:** Import edilen proje modüllerinin public API imzaları. Tam kaynak değil, token tasarrufu için.
3. **Onu kullananlar:** Bağımlı dosyaların bu modülden kullandığı adlar, yani "bu adların imzası değişmemeli" listesi.
4. Bağlam metni `max_context_chars` (varsayılan 8000) ile sınırlanır.

Her dosya için ayrı bir LLM çağrısı yapılır. v1.0'daki izolasyon ayarları aynen kullanılır.

### 4.7 Dosya yönetimi — `file_manager.py` (genişletilir)

```python
create_manifest(project_root, relative_paths) -> dict[str, str]   # yol → sha256
find_changed_files(project_root, manifest) -> list[str]
create_backup_set(project_root, project_key, relative_paths, score) -> str
restore_backup_set(backup_set_path, project_root) -> None
```

- **Backup seti yeri:** `ENGINE_ROOT/backups/<project_folder>/score_<n>.<timestamp>/` altında, dizin yapısı korunarak ve bir `manifest.json` ile. v2.0 backup'ları kullanıcının projesine yazılmaz. v1.0 davranışı değişmez.
- **Geri yükleme:** Her dosya önce geçici bir adla yazılır, sonra yerine taşınır (`os.replace`). Yarıda kalan yazma işlemlerinin bozuk dosya bırakma riski azalır.
- Geri yüklemeden sonra her dosyanın hash'i manifestle karşılaştırılır; uyuşmazlık varsa hata verilir ve backup seti diskte kalır.
- `write_project_files` yalnızca var olan dosyaları değiştirir. Yeni dosya oluşturmaz, çünkü backup seti önceden var olmayan bir dosyayı geri alarak silemez.
- Manifest ve payload yolları proje kökünün dışına çıkamaz (`resolve_project_path`).

### 4.8 Raporlama — `reporting.py` (genişletilir)

Proje raporu `reports/<project_folder>/_project/score_<n>.<timestamp>.json` yoluna yazılır. İçeriği:

- proje skoru, eşik, geçti mi, toplam ceza,
- dosya bazında skor, ceza ve issue listesi,
- grafik özeti: modül sayısı, import kenarları, döngüler, test edilmemiş modüller, dinamik import uyarıları.

v1.0'daki tekrar kullanım (aynı içerik → aynı rapor) korunur.

### 4.9 Test kaynağı ve onay kuralı

Test kaynağı her değişen modül için ayrı belirlenir:

- Modülü doğrudan import eden mevcut bir test varsa → `existing`.
- Yoksa LLM o modül için test üretir → `generated`. Testler geçici dizinde `tests_generated/test_<module>.py` olarak durur.

Uygulama kuralı:

- Değişen dosyaların **hepsi** `existing` ise, değişiklikler doğrulandıktan sonra otomatik uygulanır (v1.0 ile aynı).
- **En az bir** dosya `generated` ise sonuç `review_required` olur ve hiçbir dosya yazılmaz. Hepsi ya da hiçbiri ilkesi gereği onay tüm değişiklik setini kapsar.

### 4.9.1 Aşama 2.4 uygulaması (mevcut testlerle)

- **Dosya seçimi:** Her denemede yalnızca başarısız dosyalar seçilir; en düşük skorlu dosya önce gelir ve en fazla `max_files_per_run` dosya alınır.
- **Atlanan dosyalar:** Sözdizimi hatası olan (`parse_error`) ve import adı olmayan (`no_module_name`) dosyalar atlanır. (2.4'te testsiz dosyalar da `untested_file` olarak atlanıyordu; 2.5'ten itibaren bunlar için test üretilir.)
- **Yeni durum `no_eligible_files`:** Kalan başarısız dosyaların hiçbiri otomatik iyileştirilemiyorsa bu durum döner. O ana kadar uygulanmış değişiklikler korunur ve `files[].changed` alanında görünür.
- **Aday reddi nedenleri:** `llm_failed`, `invalid_syntax`, `unchanged`, `api_break: ...`, `tests_failed`, `tests_failed_in_combination`.
- **Proje yeniden taranır:** Her uygulamadan sonra bağımlılık grafiği yeniden oluşturulur, çünkü kaldırılan bir import grafiği değiştirebilir.
- **Gerçek uçtan uca sonuç:** `external-multi-project` örneğinde 85 → 100. Tek denemede 4 dosya birlikte uygulandı, geri alma olmadı. Toplam süre ~71 saniye; bunun ~27 saniyesi 4 sıralı LLM çağrısı, ~40 saniyesi iki SonarQube analizi, ~2 saniyesi sandbox.

### 4.9.2 Aşama 2.5 uygulaması (üretilen testler ve onay)

- **Test üretimi:** Testsiz bir hedef dosya için LLM, modülü paket yoluyla (`shop.receipt`) import eden testler üretir. Test `validate_test_code` ile kontrol edilir, ardından mevcut kodda sandbox'ta çalıştırılır (baseline). Geçemeyen test en fazla `test_generation_max_attempts` kez yeniden üretilir.
- **Bir kez dene:** Üretim başarısız olursa dosya o çalıştırma boyunca `test_generation_failed` nedeniyle atlanır; sonraki denemelerde tekrar denenmez.
- **Testler projeye yazılmaz:** Üretilen testler yalnızca sandbox'ta override olarak kullanılır. Proje dizininde `tests_generated/` oluşmaz.
- **Onay:** Adaylardan biri bile `generated` ise sonuç `review_required` olur ve hiçbir dosya yazılmaz. Yanıtta `changes`, `generated_tests`, `project_key` ve `project_root` döner.
- **`apply_approved_changes` girdisi dış veri sayılır:** Yük Claude üzerinden geçtiği için yolu, alan tipleri ve tekrarları kontrol edilir. Üretilen test yolları yalnızca `tests_generated/test_*.py` olabilir. Değişiklik yolları projenin kaynak dosyalarından biri olmalıdır.
- **Yeni durumlar:** `invalid_payload`, `invalid_tests`, `invalid_proposal` (ör. API kırılması), `candidate_failed`. Bunların hepsinde hiçbir dosya yazılmaz.
- **Gerçek uçtan uca sonuç:** `external-multi-project`'e testsiz `shop/receipt.py` eklendi. `improve_project` → `review_required` (5 dosya, 1 üretilen test dosyası) → `apply_approved_changes` → `completed`, proje skoru 85 → 100. Toplam ~2 dakika. Diff'ler minimal ve doğruydu.

### 4.10 Yeni MCP araçları — `mcp_server.py`

```python
analyze_project(project_root, project_key) -> dict

improve_project(project_root, project_key) -> dict

apply_approved_changes(
    changes,            # [{"path", "proposed_code", "original_hash"}]
    generated_tests,    # [{"path", "code"}]
    project_key,
    project_root
) -> dict
```

**`improve_project` yanıtı:**

```json
{
    "status": "completed | already_passed | review_required | max_attempts_reached | no_eligible_files | source_changed | baseline_failed",
    "initial_project_score": 92,
    "final_project_score": 100,
    "passed": true,
    "attempts": 1,
    "max_attempts": 3,
    "rollbacks": 0,
    "files": [
        {"path": "shop/cart.py", "initial_score": 96, "final_score": 100, "changed": true, "test_origin": "existing"}
    ],
    "rejected_candidates": [
        {"path": "shop/pricing.py", "reason": "api_break: apply_discount(price, rate)"}
    ],
    "report_path": "...",
    "backup_path": "..."
}
```

`review_required` durumunda ek olarak `changes` ve `generated_tests` döner. Bu yükü Claude değiştirmeden `apply_approved_changes`'a aktarır.

**`apply_approved_changes` şu sırayla çalışır:**

1. Yük kontrolü → `invalid_payload`.
2. Manifest kontrolü. Herhangi bir dosya değiştiyse `source_changed` döner.
3. Üretilen test doğrulaması → `invalid_tests`.
4. Baseline testleri (üretilen testlerle) → `baseline_failed`.
5. Aday kontrolü (sözdizimi, API kırılması) → `invalid_proposal`.
6. Aday testleri → `candidate_failed`.
7. Mevcut analiz, backup seti, dosyaları yazma.
8. Yeniden analiz. Ceza arttıysa tümü geri alınır → `rolled_back`.

### 4.11 Yeni ayarlar — `config.json`

```json
"max_project_files": 200,
"max_files_per_run": 10,
"max_context_chars": 8000,
"project_test_timeout": 120
```

## 5. Kapsam dışı (v2.0)

- Python dışı dosyalar.
- Sandbox içinde otomatik bağımlılık kurulumu.
- Dinamik importların çözümlenmesi.
- Birden fazla dosyayı tek LLM çağrısında yeniden yazma. Her dosya ayrı ele alınır, bağlam olarak diğerlerini görür.
- Proje key'inin kalıcı eşlenmesi. Ayrı bir iş olarak kalır.
- Eşzamanlı iki `improve_project` çağrısına karşı kilit mekanizması. Belgeye risk olarak yazılır.

## 6. Uygulama aşamaları

Her aşama ayrı commit olur. Her aşamanın sonunda unit testler çalıştırılır.

| Aşama | İçerik | Doğrulama |
|---|---|---|
| 2.1 | `project_scanner`, `dependency_graph` | Unit test (saf Python, dış bağımlılık yok) |
| 2.2 | Sonar çoklu dosya + sayfalama, dosya bazlı puanlama, proje raporu, `analyze_project` | Unit test + örnek çoklu dosya projesinde gerçek Sonar analizi |
| 2.3 | Proje sandbox'ı, manifest, backup seti | Unit test + gerçek Docker testi |
| 2.4 | `improve_project` (mevcut testlerle, otomatik uygulama, toplu geri alma) | Unit test + gerçek uçtan uca test |
| 2.5 | Üretilen testler, `review_required`, `apply_approved_changes` | Unit test + gerçek onay testi |
| 2.6 | Skill güncellemeleri, örnek proje, README | Claude Code davranış testleri |

**Örnek test projesi:** `external-multi-project/` adında, birbirini import eden 3–4 modülden oluşan küçük bir paket olacak. Örneğin `shop/pricing.py` ← `shop/cart.py` ← `shop/checkout.py`. İçine bilinçli Sonar issue'ları ve bir modül için eksik test eklenecek.

## 7. Kararlar (önceden açık sorular)

1. **Proje skoru:** Dosya skorlarının ortalaması, aşağı yuvarlanarak (`math.floor`). Proje yalnızca bütün dosyalar eşiği geçerse geçer. Böylece 99.5 ortalama, başarısız bir dosya varken 100 olarak görünmez.
2. **Skill yapısı:** Ayrı Skill'ler yazılmadı. Mevcut `analyze` ve `improve` Skill'lerine dosya modu / proje modu seçimi eklendi. Skill'ler artık repoda `skills/` altında sürümleniyor.
3. **v1.0 araçları:** Aynen korundu. `integration_external_project.py` bunları geçici bir örnek projeyle gerçek ortamda test ediyor.

## 8. Aşama 2.6 notları

- `analyze` Skill'i: istek proje, dizin ya da bağımlılık sorusuysa `analyze_project`, tek dosyaysa `analyze_code`. Proje çıktısında başarısız dosyalar, import ilişkileri, testsiz dosyalar ve döngüler.
- `improve` Skill'i: proje modu için bütün durumlar, reddedilen adayların nedenleri, geri almalar. `review_required` akışında değişiklik seti bütün olarak onaylanır; kısmi onay yok, yük değiştirilmeden `apply_approved_changes`'a geçirilir.
- Kök dizinde `README.md`, `python-analysis-demo/requirements.txt` ve `requirements-dev.txt`.
- **Claude Code davranış testleri:** Her istem, yalnızca code-quality sunucusu yüklü yeni bir `claude -p` sürecinde, `external-multi-project` üzerinde çalıştırıldı.
  1. "Bu projeyi analiz et" → `analyze` Skill'i, `analyze_project`. Proje skoru 85, dosya tablosu, import ilişkileri, testsiz dosyalar. ~40 sn.
  2. "cart.py dosyasını analiz et" → `analyze_code`, aynı proje anahtarı, dosyada değişiklik yok.
  3. "Bu projeyi iyileştir" → `improve_project` → `review_required`. 5 dosyanın diff'i gösterildi, hiçbir dosya yazılmadı, bütün set için onay istendi. Model, `rate == 0.0` → `not rate` değişikliğinin `None` için davranışı değiştirdiğini kendiliğinden belirtti. ~2 dk.
  4. "Evet, onaylıyorum" (aynı oturum) → tek `apply_approved_changes` çağrısı, `completed`, 85 → 100. Gönderilen yük, `improve_project`'in döndürdüğüyle birebir aynıydı.
- **Testlerle düzeltilen Skill ifadeleri:**
  - Proje kökü: Git kökü yerine, koda en yakın proje işaretçisi olan dizin (pyproject.toml, setup.py, setup.cfg, sonar-project.properties). Bir repo birden çok proje barındırabilir.
  - Üretilen testler: Model uzun testleri özetleyip kodu göstermemişti. Kural netleştirildi: kodun tamamı gösterilir, özet yalnızca kodun önüne eklenebilir. 3. test yeniden çalıştırıldı, 26 testin tamamı gösterildi.
- **Sonraya kalan küçük motor notları:**
  - İçi boş `__init__.py` dosyaları "testsiz" listesinde görünüyor.
  - İçeriği aynı olan rapor yeniden yazılmadığı için dönen rapor yolu eski bir zaman damgası taşıyabiliyor.


## 9. Stage 2.7 notes (release preparation)

Written in English from here on. The full list of changes is in `CHANGELOG.md`; this section records the design decisions.

- **Data folder instead of the engine folder.** An installed engine may live in a read-only place, and several checkouts may share one user. Everything the engine writes goes to `CODE_QUALITY_HOME` or the OS data folder. Old `backups/` and `reports/` in the engine folder are not migrated.
- **Settings trust levels.** Engine defaults < user files in the data folder < project `.code-quality.json`. A project is untrusted input (it may be a cloned repository), so it can only set scoring keys and lower limits. Anything that runs or installs code stays with the user.
- **Scanner isolation.** pysonar reads `pyproject.toml [tool.sonar]`, `sonar-project.properties` and `.coveragerc` from its base directory, including the Java path. The scan therefore runs on a temporary copy that holds only the `.py` files, with `--toml-path` pointing at an empty `pyproject.toml`.
- **Dependency images.** The sandbox has no network, so project dependencies are installed while building a cached image `python-test-sandbox-deps:<hash of the requirement lines>`. Only that build has network access.
- **Two test runs per check.** The project's suite runs as configured (its `testpaths` and `addopts` are respected). Generated tests run separately with `addopts` cleared and explicit paths, and must collect at least one test (exit code 5 fails). Without this, a project's `testpaths` could silently skip the generated tests.
- **Review ids.** The approval payload passes through the conversation. An HMAC over a canonical form of the payload (key in `<data>/review.key`) makes the apply tools refuse anything that is not the reviewed proposal. This protects against drift in transit, not against someone who can read the data folder.
- **Errors for the user.** The MCP library only passes `ToolError` messages to the client. Setup, validation, lock and backup errors are converted to `ToolError`; any other exception stays generic, so internals do not leak.
- **Long runs.** Claude Code stops a tool call after 30 minutes without a response or progress notification. The workflows report their steps, and a heartbeat repeats the last step every 5 minutes.
- **Encodings.** Python's own rules (`tokenize.detect_encoding`) decide how a file is read; it is written back in the same encoding, keeping a BOM. Changes are encoded before any file is written, so an encoding problem in one file stops the run before the first write.
- **Claude Code plugin.** The engine ships as a plugin from a marketplace in the same repository, so one install brings the server, the Skills and the settings. Claude Code installs no Python dependencies for plugins, so `engine/bootstrap.py` (standard library only) creates a venv in `CLAUDE_PLUGIN_DATA`, keyed by a hash of `requirements.txt`; on Windows `bin\python.exe` is a copy of `Scripts\python.exe`, and the scanner is looked up through `sysconfig` instead of next to the executable. The token is a `sensitive` user setting passed to the server as `SONAR_TOKEN`; unset settings arrive empty or as an unreplaced `${...}` and are treated as missing.
- **Launcher instead of a SessionStart hook.** The first version installed the venv from a SessionStart hook. Claude Code starts plugin MCP servers in parallel with that hook, gives them 30 s and does not retry a failed stdio server for 15 minutes, so the first session never had the tools. Now `.mcp.json` starts `bin/code-quality-server` (a shell script, or the `.cmd` next to it, which Windows picks for the extensionless command). It finds Python 3.12+ and runs `engine/launcher.py`, passing the data folder as an argument (a `CLAUDE_PLUGIN_DATA` entry in `env` arrives unreplaced; arguments are replaced). With a ready venv the launcher runs the server directly. Otherwise it answers `initialize` itself at once, with `tools.listChanged`, lists only a `check_setup` that reports the progress or the failure, installs in a thread, initializes the real server with the client's own parameters, and then passes every line through after sending `notifications/tools/list_changed`. Claude Code then loads the real tools in the same session. The handshake uses the client's protocol version, so a first session runs on the older protocol Claude Code falls back to; later sessions talk to the server directly.
- **Folder name.** The engine moved from `python-analysis-demo` to `plugins/code-quality/engine` with the plugin packaging.
- **Verification.** The unit tests run on Windows and on Linux (Python 3.12 container, non-root user); `.github/workflows/tests.yml` runs them on Windows, Linux and macOS. End-to-end runs with SonarQube, Docker and Claude were done on Windows.
