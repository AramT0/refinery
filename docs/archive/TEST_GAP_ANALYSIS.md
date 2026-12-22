# Test yeterliliği ve doğrulama kaydı

16 Aralık 2026 · Refinery 3.5.0 · `173e0c8` · Windows 10, 10.0.19045 AMD64 · CPython 3.12.10

**Sonuç.** Birim testleri beklenen birçok davranışı güvenceye alıyor. Buna rağmen, gerçek pytest ile sıfır test çalıştıran bir önerinin otomatik kabulü ve yeni bir hatanın var olan hatayla karışması tekrarlandı. En yüksek getiriyi, test kararını ve disk durumunu birlikte denetleyen küçük regresyon örnekleri sağlar.

## Çalıştırma kaydı

| Deney | Sonuç | Kapsamadığı alan |
|---|---|---|
| İlk `pytest` | 405 kurulum hatası, 2 atlama. `tmp_path`, mevcut `pytest-of-aramt` dizinini listelerken WinError 5 aldı. `-x` ile ilk hata ayrıştırıldı. | Ürün testlerinin başarısız olduğuna ilişkin bir sonuç vermedi. |
| Yeni, benzersiz geçici dizinde ana paket | **405 geçti, 2 atlandı, 16,43 s.** 407 parametrik vaka, 22 test modülü. | `test_file_manager.py:183` POSIX dosya modu ve `test_sandbox.py:393` POSIX özel klasör izni Windows'ta atlandı. |
| Fonksiyon girişlerini izleyerek tekrar | Aynı 405 geçti ve 2 atlandı, 21,49 s. | Bağımsız yeni 405 test olarak sayılmadı. |
| `examples/shop-project/tests` | **14 geçti, 0,03 s.** Ana pytest keşfi bu dizini kapsamıyor. | Örnekteki bilerek bırakılmış sorunlar temizlenmedi. `shop/receipt.py` için doğrudan test yok. |
| Yerel bağımlılıklar ve kaynak | `pip check` bozuk gereksinim bildirmedi. 65 Python dosyası bellekte `compile` edildi. İzlenen JSON dosyaları ayrıştırıldı. | Paket kökeni, açık taraması veya her kod yolunun çalışması doğrulanmadı. |
| Compose | Sadece `compose.yaml` kopyası ve sentetik değerle `docker compose config --quiet` çıkış 0, boş ayarla 1 ve beklenen parola tanısı. | İmaj çekme, veritabanı, yükseltme, sağlık ve yedekten dönme sınanmadı. |
| Gerçek MCP stdio | Kurulu MCP 2.3.0 istemci/sunucu oturumu protokol 2025-11-25 ile başladı, sekiz araç listelendi. `list_backups` başarılı, tokensız analiz ve göreli kök `is_error=True`. Kilit kalmadı. | Gerçek Claude Code eklenti kurulumu ve kullanıcı arayüzü sınanmadı. |
| Tarayıcı sözleşmesi | Kurulu pysonar 1.11.0.6012 yapılandırma yükleyicisi motorun ürettiği normal proje anahtarı, kaynak, test ve metadata seçeneklerini okudu. Tireyle başlayan kaynakta hata oluştu. | Java süreci ve uzak API çalışmadı. BUG-10. |
| CE görev bekleme | Kontrollü yanıtlarla PENDING → IN_PROGRESS → SUCCESS başarılı. FAILED/CANCELED için RuntimeError, bilinmeyen durum için ValueError, sahte saat ile TimeoutError doğrulandı. | Canlı sunucudaki indeksleme gecikmesi, sertifika ve yeniden yönlendirme. |
| Öneri → onay → geri alma | Aşağıdaki geçici örnekte beklenen başarı ve tekrar reddi gözlendi. | Gerçek model kalitesi, Sonar kuralları, konteyner davranışı ve insan onayının kalitesi ölçülmedi. |

### Mevcut paketleri yeniden çalıştırma

Kökte kurulu sanal ortamda aşağıdaki PowerShell komutları kullanıldı. pytest için daha önceden var olmayan bir dizin seçilmeli. `--basetemp` mevcut bir klasöre yöneltilmemelidir. Önbellek yazımı ve üçüncü taraf pytest eklentilerinin otomatik yüklenmesi kapalıydı.

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$auditTemp = Join-Path ([System.IO.Path]::GetTempPath()) ("refinery-unit-" + [guid]::NewGuid().ToString("N"))
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider -ra --tb=short --durations=8 "--basetemp=$auditTemp"
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider examples/shop-project/tests
.\.venv\Scripts\python.exe -B -m pip --disable-pip-version-check check
```

Önceden kurulu bağımlılıklar `mcp==2.3.0`, `pysonar==1.11.0.6012`, `requests==2.34.2` ve `pytest==9.2.0` ile uyumluydu. Kurulum yapılmadı. `tests/conftest.py:3–25` veri klasörü ile tokenı her vaka için değiştirir. Ayrıca imaj hazırlığını ve Claude bulmayı çoğu iş akışı testinde devreden çıkarır. `pytest.ini:6–9` yalnız birim paketini seçer. GitHub Actions içinde bu rapordaki yerel çalıştırma ayarları birebir kullanılmıyor.

### Başarılı karma entegrasyon deneyi

1. `examples/shop-project` altındaki 10 Python dosyası ve `pyproject.toml` boş geçici köke kopyalandı. Başlangıç SHA-256 değerleri alındı. `REFINERY_HOME` geçici, token sentetikti. Graf altı kaynak, dört test ve yalnız `shop.receipt` için doğrudan test eksikliği bildirdi.
2. `analysis.run_sonar_scan` ve `sonar.sonar_get` yerine geçici dosyada `unused_width` varsa tek HIGH, yoksa boş liste üreten taklit kullanıldı. Gerçek görev kararı, gruplama, rapor hesaplama ve kaydetme çalıştı. Gerçek SonarQube'un kural ağırlığı veya bu örnekteki puanı hakkında çıkarım yapılmadı.
3. `improvement.call_llm` yalnız kullanılmayan atamayı silen edit, `llm.call_llm` ise `format_line("pen",5,2)` için `pen x2: 10.00` bekleyen pytest kodu döndürdü. Kurulum çağrıları devre dışıydı. Sadece incelenmiş örnekte `execute_container` geçici kopyada aynı argümanlarla yerel pytest kullandı. Bu yöntem güvenilmeyen projeler için uygun değildir.
4. MCP araç fonksiyonları doğrudan çağrıldı. `review_required`, bir öneri, 98 puan ve değişmemiş kaynaklar gözlendi. Sentetik onaydan sonra `completed`, yalnız `shop/receipt.py` değişti, puan 100. Aynı kimliğin tekrarı `review_mismatch`. Ardından `restore_backup` → `restored` ve dolu `safety_backup_id`.
5. Dokuz pytest alt koşusunun geçen test adetleri 14, 14, 1, 14, 1, 14, 1, 14, 1 oldu. Hepsinin çıkışı 0 idi. İlk genel dizin karşılaştırması yeni `.refinery/backups` kopyalarını da gördü. Kaynak manifestini bu üretilen dizinden ayırarak deneyi tekrarladık. On özgün Python dosyasının ham özetleri başlangıçla eşleşti. Üretilmiş testleri kalıcı kaydetme bu örnekte kapalıydı.

## Kapsamın ölçümü

İkinci koşuda CPython `sys.monitoring.events.PY_START` olayları, modül yolu ve `co_firstlineno` ile kaydedildi. 24 motor dosyasındaki üst düzey fonksiyonlar ve doğrudan sınıf metotları AST üzerinden sayıldı. Dekoratör varsa ilk dekoratör satırı esas alındı. İç fonksiyonlar ve alt süreçler bu ölçüme dahil değil. **226/244 tanıma en az bir kez girildi.** Bu bir giriş sayımıdır. Satır, dal, koşul, mutasyon veya gözlenen davranışın doğruluğu için kapsam yüzdesi vermez.

| Dosya grubu (`tests/test_*.py`) | Toplanan vaka | Ana koruma ve belirgin boşluk |
|---|---:|---|
| analysis 9, sonar 22, scoring 8, reporting 16 | 55 | Proje raporu, normal sayfalama, sahte tarayıcı, ağırlık ve ad çakışması var. Tek dosya gerçek mantığı, kapsam eksikliği ve aynı anahtarlı eşzamanlı iş eksik. |
| approval 22, backups 10, file_manager 12, run_lock 8 | 52 | Eski kimlik, yanlış kök, kodlama, bütün yedek ve sıradan çakışma var. Yarım kesinti ve bozuk yedeğin disk sonrası durumu eksik. |
| config 44, setup_check 10, launcher 14, mcp_server 16, logger_config 4, progress 7 | 95 | Ayar önceliği, geçici protokol, araç yönlendirme, stderr ve paralel sonuç sırası var. Gerçek ilk kurulum ve iptal/kurtarma eksik. |
| dependency_graph 32, project_scanner 14, validation 9 | 55 | Kaynak düzeni, ithal adlar, re-export, dışlama ve çevrimler var. Çağrı türleri, kapsam çakışması ve derleme eksik. |
| edits 21, llm 24, project_improvement 48 | 93 | Satır eşleme, zaman aşımı, takip denemesi, toplu seçim ve normal geri alma var. Çelişkili yanıt, gerçek istem ve karar maliyeti eksik. |
| sandbox 27, sandbox_image 30 | 57 | Komut ve seçenek üretimi, bağımlılık toplama, test metni ve sahte Docker yanıtları var. Gerçek konteyner kısıtları ve gerçek pytest çıktı çeşitliliği eksik. |

**Ana birim koşusunda giriş kaydı olmayan 18 tanım** aşağıdadır. Denetimde ayrıca elle çalıştırılan yollar bu listeyi değiştirmez.

| Modül | Tanımlar |
|---|---|
| `analysis.py`, `sonar.py` | `run_analysis`, `wait_for_analysis` |
| `bootstrap.py` | `venv_python`, `run`, `is_working_venv`, `install`, `main` |
| `launcher.py` | `run_directly`, `main` |
| `llm.py` | `create_test_prompt`, `generate_tests` |
| `setup_check.py` | `check_python`, `check_data_dir`, `check_token`, `check_scanner`, `check_docker`, `check_claude`, `check_claude_sign_in` |

## QA bulguları

<a id="qa-01"></a>

### QA-01 — CI gerçek araç sınırlarını ve disk sonucunu birlikte test etmiyor

**High · Statik kapsam eksikliği ve karşı örneklerle doğrulandı.** `.github/workflows/tests.yml:7–33 unit-tests`, `pytest.ini:6–9`, `tests/conftest.py:3–25 data_dir / no_sandbox_build`, `tests/test_sandbox.py:35–45 test_pytest_return_codes`, `tests/test_project_improvement.py:430–461 run_improve_project`.

- **Kök neden.** Üç işletim sisteminde Python 3.12 ile aynı hızlı testler var. Servis ve süreç ikameleri, karar kuralına gelmeden önceki adımların gerçek etkisini örtebiliyor. Örneğin çıkış 5 tek başına olumlu test ediliyor. Bunun “mevcut test var” kararıyla birleşimi ayrı sınanmıyor.
- **Senaryo ve etki.** Bir PR bütün işleri geçip test yürütülmeden yazma veya eksik sonuçla kabul davranışını yayınlayabilir. TX-05, TX-06 ve TX-09 ana paket yeşilken gerçek sentetik pytest projeleriyle tekrarlandı.
- **Öneri.** Hızlı matris kalsın. Her PR'a çevrimdışı gerçek stdio, sürüme sabit pytest çıktısı, tarayıcı parametre ayrıştırma ve geçici dosya sisteminde hata enjeksiyonu ekle. Güvenilen bir sürüm adayı için ayrıca gerçek imaj ve geçici Sonar işi çalıştır.
- **Alternatif.** Yayın öncesi kayıtlı elle doğrulama daha az CI maliyeti yaratır. Sürümden sürüme unutulabilir.
- **Regresyon riski orta.** Yavaş işlerle PR hattı kararsızlaşabilir. Üçüncü taraf PR'larına hizmet sırları verilmemeli. **Doğrulama.** Her P0 örneği eski sürümde hatayı ortaya çıkarmalı, düzeltmede beklenen disk ve karar durumunu doğrulamalı. **Karmaşıklık orta–yüksek.**

<a id="qa-02"></a>

### QA-02 — Manuel entegrasyon betiklerinin beklentileri birbirini tutmuyor

**Medium · Statik sözleşme farkı, yerel kontrollü akışla desteklendi.** `tests/integration/integration_project_improvement.py:17–21,36–72 test_project_improvement`, `integration_project_review.py:28–32,48–98 test_project_review`, `integration_llm_fix.py:3–29`, `paths.py:19–37`, `plugins/refinery/engine/llm.py:14–26,193`.

- **Kök neden.** Aynı örnek ve proje anahtarı için bir betik `review_required` sonucunu kabul etmiyor, diğer betik sadece bu sonucu bekliyor. İkisi de aynı çalışma ağacını kullanıyor. `integration_llm_fix` edit isteyen istemi varsayılan tam kod sistem talimatıyla gönderiyor ve dönüşü yalnız yazdırıyor.
- **Senaryo ve etki.** Model test üretip öneri döndürdüğünde geçerli işleyiş ilk betiği düşürebilir. Önceki koşu dosyaları düzelttiyse ikinci betik farklı sonuç alabilir. Bozuk edit ise üçüncü betiğin çıkışını başarısız yapmayabilir.
- **Öneri.** Her koşuda geçici örnek, izole veri ve benzersiz test projesi kullan. Mevcut testli ve üretilen testli örnekleri ayır. Edit için gerçek `FIX_SYSTEM_PROMPT`, `apply_edits`, doğrulama ve davranış iddiaları kullan. Gerçek insan onayı ayrı bir istemci kabul testi olmalı.
- **Alternatif.** Serbest model çıktısını yalnız keşif amaçlı gözle ve sürüm kapısında sabit yanıtlar kullan. Model değişimini daha geç fark edersin.
- **Regresyon riski düşük.** Modelin farklı ama geçerli düzeltmelerini salt metin karşılaştırmasıyla reddetme. **Doğrulama.** Betik sırası ters ve iki kez çalıştırıldığında kaynak manifesti değişmemeli. Geçerli inceleme sonucu kabul edilmeli, bozuk edit açıkça başarısız olmalı. **Karmaşıklık orta.**

## Elle çalıştırılan betiklere ilişkin sınır

`tests/integration/paths.py:27–37` yerel `.env` girdilerini alır. `integration_llm_connection.py:9–13` ve `integration_llm_fix.py:21–29` gerçek kullanım başlatır. `integration_external_project.py:63–126` geçici proje oluştursa da canlı servisleri kullanır. `integration_project_analysis.py:15–79` Sonar'a gönderim yapar. İyileştirme ve inceleme betikleri örnek kaynakları değiştirebilir. İnceleme betiği kendi onayını verir. Bu altı betik doğrudan çalıştırılmadı. Mevcut çalışma ağacını geri döndürmek için toplu Git komutu kullanılmadı. Ek deneyler ayrı geçici girdiler ve süreç içi ikamelerle yapıldı, depoya test kodu eklenmedi.

## Regresyon planı

| Öncelik ve ilgili kayıtlar | Asgari deney | Başarı koşulu |
|---|---|---|
| P0 · TX-05/06/09 | Gerçek pytest ile import-only, tamamen atlanan test, ilgisiz geçen vaka, aynı önekli iki parametrik kimlik, mevcut `tests_generated` | Çalışan ilişkili test doğrulanmadan otomatik yazma yok. Yeni hata ve kaybolan vaka görülür. |
| P0 · TX-01/02/03/04/07/10 | İki süreç ve bariyer, editör yazması, her dosya sınırında kesinti, bozuk ikinci yedek, başarısız ek test kaydı, tekrar onay | İkinci aktif sahip yok. Veri kaybı yok. Kurtarma tekrarlanabilir. Nihai uygulama ikinci kez yazmaz. |
| P0 · BUG-01…05, ARC-01/02 | İki proje köküyle aynı anahtar, eksik sayfa, eksik indeks, bilinmeyen seviye, dışlanan dosya, tek dosya sentaks sorunu, eşit/azalan ceza | Belirsiz sonuç temiz sayılamaz. Onaysız aktarım yok. Karar, hedef ve kanıt sürümü tutarlıdır. |
| P0 · SEC-01…07/11/12 | Güvenilir çalıştırıcı ve dizin doğrulaması, sentetik gizli veri işareti, yetkisiz kök, reddedilen onay, imaj politikası ve bağlantı denetimi | İzin verilmeyen okuma, yazma, ağ ve dışa çıkış sayısı sıfır. Gerçek sır kullanılmaz. |
| P0 · LAN-01…03, BUG-06/07 | Metot kaybı, async değişimi, aynı takma ad, derlenmeyen aday, uzak S125, kısmen bozuk edit | Hatalı öneri durur. Uygun aday reddedilmez. İki onay yolunda aynı kural işler. |
| P1 · BUG-08…13, TX-08, ARC-03/04 | Gerçek pytest çıkış 4, CLI sınırları, bozuk ayar, sanal ortam, ağ ve temizlik zaman aşımı, kota | Hata aşaması ve disk durumu doğru. Sınırlar aşılmadan sıradaki uygun hedef seçilebilir. |
| P1 · SEC-08…10, QA-01/02 | Çıktı kotası, süresi dolmuş öneri, kilitli temiz kurulum, bağımsız örnekler | Tekrar koşumlar aynı sonuç sınıfını üretir, beklenmeyen kaynak kopyası kalmaz. |
| P2 · LAN-04…07 | İki alt proje, aynı modül, uzun zincir, bozuk TOML düğümü ve büyük uzantı | Kökler ayrışır. Çözülemeyen kapsam açıklanır. Aşırı deneme veya kontrolsüz istisna yok. |

**Platform kabulü.** Windows'ta cmd ve eklentinin uzantısız komut seçimi, uzun/Unicode yollar, CRLF, kilitli dosya ve junction. Linux'ta çalıştırma biti, UID/GID, 0700 üst dizin, sembolik bağlantı ve Docker bind mount. macOS'ta Apple Silicon imaj uyumu, Docker Desktop dosya paylaşımı, harf duyarlılığı ve Unicode eşdeğerliği. Her birinde yeni kurulum → gerçek araç listesi → izinli örnek → ret/onay → geri alma. README'deki tarihsel Windows deneyleri veya CI matrisinin varlığı bu denetimde üç platformun geçtiğini göstermez.

Ayrıntılı girdiler ve beklenen sonuçlar [hata raporunda](BUG_REPORT.md), [güvenlik denetiminde](SECURITY_AUDIT.md) ve [dil incelemesinde](MULTILANGUAGE_DESIGN.md) bulunur.

## Tekrarlanabilir deney · Test kararı

Aşağıdaki PowerShell örneği depo kökünde bu sürümün sanal ortamıyla çalıştırıldı. Yalnızca kendi oluşturduğu geçici örnek projede pytest çalıştırır. Docker, SonarQube veya Claude çağrısı yapmaz. Bu kısa örnek TX-05 ve TX-06 karar fonksiyonlarını gösterir. Daha geniş akışta kaynak yazımının hangi koşulda gözlendiği [TX-05 kaydında](BUG_REPORT.md#tx-05) açıklanmıştır.

```powershell
@'
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path("plugins/refinery/engine").resolve()))
import sandbox
from analysis import scan_project
from improvement import get_test_origin

def run(root):
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider"],
        cwd=root, text=True, capture_output=True, timeout=20,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""}
    )
    output = proc.stdout + proc.stderr
    failed, passed = sandbox.parse_pytest_output(output)
    return sandbox.TestRun(proc.returncode, output, failed, passed)

with TemporaryDirectory() as folder:
    root = Path(folder)
    source = root / "cart.py"
    test = root / "test_cart.py"
    source.write_text("def total(): return 1\n", encoding="utf-8")
    test.write_text("from cart import total\n", encoding="utf-8")
    files, graph = scan_project(root, {"max_project_files": 200})
    empty = run(root)
    print("TX-05", get_test_origin("cart.py", graph), empty.exit_code,
          sandbox.judge_run(empty, no_tests_ok=True))

    test.write_text(
        "import pytest\nfrom cart import total\n"
        "@pytest.mark.parametrize('v', [0,1], ids=['price - case0','price - case1'])\n"
        "def test_total(v): assert total() == v\n", encoding="utf-8"
    )
    original = run(root)
    source.write_text("def total(): return 2\n", encoding="utf-8")
    candidate = run(root)
    print("TX-06", original.passed_count, candidate.passed_count,
          sorted(candidate.failed_tests),
          sandbox.judge_run(candidate, known_failures=original.failed_tests))
'@ | .\.venv\Scripts\python.exe -B -I -
```

Bu sürümde gözlenen çıktı aşağıdadır.

```text
TX-05 existing 5 True
TX-06 1 0 ['test_cart.py::test_total[price'] True
```

İlk satırda test dosyasındaki import `existing` sonucunu üretiyor. pytest 5 dönmesine rağmen proje koşusu olumlu. Üretim akışındaki `no_tests_ok=True` seçimi `sandbox.py:515–522` içindedir. Düzeltme sonrası testsiz başlangıcın mümkün kalması uygundur. Kabul koşulu bu kanıtla otomatik yazmaya geçilmemesidir. İkinci satırda geçen test adedi 1’den 0’a inerken iki farklı kimlik tek önekte birleşiyor. Düzeltilmiş karar, yeni başarısız vakayı ayrı görüp reddetmelidir.
