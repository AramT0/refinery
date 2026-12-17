# Çok dilli analiz ve güvenli düzenleme tasarımı

**Karar önerisi.** Refinery 3.5.0 yalnızca Python kapsamıyla değerlendirilmeli. Önce mevcut Python kontrollerindeki yanlış kabulleri giderin. Ardından birden çok dili keşfeden ve her dil için neyin gerçekten analiz edildiğini gösteren salt okunur sürümü çıkarın. Düzenleme yetkisini her araç zinciri için ayrı ayrı açın.

16 Aralık 2026 · `173e0c86b0a579864409c9ab3b074f079e75dc80` · Kısa Python dosya yolları `plugins/refinery/engine/` altındadır. Bulgular mevcut sürüme, tasarım ve kabul koşulları gelecek sürümlere aittir. Bu raporla kod veya ayar değişmedi.

## Bugünkü destek ve kanıtın sınırı

[README.md, 301–304](README.md#L301) Python kapsamını açıkça belirtiyor. `tests/test_project_scanner.py:58–61` başka dillerin atlanmasını bekliyor. Yalnızca başka diller içeren bir proje `analysis.scan_project` içinde duruyor. Karma bir projede keşfin verdiği Python alt kümesi taranıyor. Bu bilinçli sınır bir hata olarak sayılmadı. Tam depo puanı isteyen kullanıcı için ilk sürümde bile raporun kapsamını belirtmek yararlı.

Aşağıdaki yedi bulgu **Windows, CPython 3.12.10** üzerinde motorun gerçek fonksiyonlarıyla tekrarlanmıştır. `.venv/Scripts/python.exe -B -` çalıştırıldı, `plugins/refinery/engine` o süreçte `sys.path` başına eklendi. Her proje ayrı `TemporaryDirectory` altında UTF-8 dosyalar ile oluşturuldu. Varsayılan test çağrısı `scan_project(root, {"max_project_files": 200})` idi. LAN-04'te LLM ve sandbox çağrıları kontrollü taklitlerle değiştirildi. Canlı tarama, model çağrısı, gerçek kullanıcı deposuna yazma veya uçtan uca hata gösterimi yapılmadı. Aşağıdaki etkiler oluşma koşullarıyla birlikte değerlendirilmelidir. Karmaşıklık tahminleri tek geliştiricinin kod ve regresyon testi eforudur.

## Doğrulanmış bulgular

<a id="lan-01"></a>

### LAN-01 · High · Kullanılan metodu silmek veya asenkron çağrıyı senkrona çevirmek API kontrolünden geçiyor

- **Yer.** `dependency_graph.py:628–637` (`get_function_signature`, `get_class_signature`), `677–740` (`extract_public_api`, `find_api_breaks`), `improvement.py:434–458` (`check_candidate`), `approval.py:220–233` (`apply_change_set`).
- **Kök neden.** Fonksiyon anahtarı ad ve argüman dizisine indirgeniyor. `async` ayrımı kayboluyor. Sınıfta yalnızca açıkça tanımlanmış `__init__` dikkate alınıyor. Sınıf metotları, özellikleri ve tabanlar imzaya katılmıyor. `docs/DESIGN.md:100–106` dataclass sınırlamasına değiniyor. Aynı sorun sıradan sınıfları da etkiliyor.
- **Senaryo ve etki.** `caller.py`, `from api import Cart, fetch` ile yüklediği `Cart().total()` ve `await fetch(url)` ifadelerini kullanıyor. `Cart.total` yeniden adlandırılınca çağrı kırılır. `fetch` artık düz metin döndürürse bekleme işlemi başarısız olur. Testler bu çağrıları kapsamıyorsa iki değişiklik de statik kontrolden geçip otomatik yazmaya kadar ilerleyebilir. Statik kabul doğrulandı, yazma gerçekleşmedi.
- **Çözüm.** Mevcut imzaya çağrı türünü ekleyin. Tüketilen sınıflar için erişilebilir metotları, property ve static/class method niteliklerini karşılaştırın. Modelin çözemediği dinamik API ve dış tüketici durumunu açıkça işaretleyip incelemeye gönderin.
- **Alternatif ve ödünleşim.** Dışarı aktarılan her sınıfın tüm üyelerini korumak daha kolay, fakat kullanılmayan API temizliğini de durdurur. Tüketici sözleşme testleri daha güçlü davranış kanıtı sağlar ve bakım ister.
- **Regresyon riski.** Orta. Dekoratörler, aşırı yükleme tanımları ve kalıtım geçerli değişikliklerin reddine yol açabilir. Değişmeyen imzalı gövde düzeltmeleri kabul edilmeye devam etmeli.
- **Doğrulama.** `api.py` içinde `class Cart` altında `def total(self): return 1` ve modül düzeyinde `async def fetch(url): return url` kullanıldı. `graph.used_names["api"]` iki adı da içerdi. Birer bağımsız adayda `total` → `sum_all` ve `async def` → `def` için `check_candidate` sonucu `(aday, None)` oldu. Regresyon testi iki adayı ilk öneride ve onayda da reddetmeli. `tests/test_dependency_graph.py:139–166` mevcut imzanın biçimini sabitlediği için beklentiler bilinçli sürümlenmeli.
- **Karmaşıklık.** Orta, temel imza ve üye koruması 3–6 kişi-gün. Kapsamlı tür çıkarımı bu tahmine dahil değil.

<a id="lan-02"></a>

### LAN-02 · Medium · Yerel import takma adları başka fonksiyonların kullanımlarını değiştiriyor

- **Yer.** `dependency_graph.py:320–417` (`collect_file_imports`), `591–594` (`build_dependency_graph`), `721–728` (`find_api_breaks`).
- **Kök neden.** İlk `ast.walk` tüm dosyada tek `module_aliases` sözlüğünü dolduruyor. İkinci dolaşım erişimleri son kaydedilen ada bağlıyor. Leksik kapsam ve yeniden atama bilgisi yok. `docs/DESIGN.md:102` yalnızca gereğinden fazla koruma olasılığını ele alıyor.
- **Senaryo ve etki.** `main.one` içinde `import a as svc` ardından `svc.pay()`, `main.two` içinde `import b as svc` ardından `svc.ship()` kullanılıyor. İki modülün import kenarları doğru kaldığı halde `a.pay` koruması kaybolabiliyor. LLM bağlamı da yanlış yönlendiriliyor.
- **Çözüm.** İsim bağlarını modül, fonksiyon ve sınıf kapsamlarında ayrı çözün. Koşullu bağlama veya yeniden atama çözülemezse olası hedef kümesini ve belirsizliği kaydedin.
- **Alternatif ve ödünleşim.** Aynı takma ada ait tüm olası modülleri korumak ucuzdur, ilgisiz üyeleri de korur.
- **Regresyon riski.** Orta. İç fonksiyonlar, `global`, `nonlocal` ve göreli importlar için ayrı örnekler gerekli.
- **Doğrulama.** `a.py` içinde `def pay(): pass`, `b.py` içinde `def ship(): pass` ile `used_names["a"]` boş, `used_names["b"]` ise `{"pay", "ship"}` çıktı. `pay` yerine `receive` sunan aday kabul edildi. Beklenti, fonksiyon sırası ters çevrilse bile `a → pay`, `b → ship` eşleşmesinin korunması ve silmenin reddedilmesi.
- **Karmaşıklık.** Orta, 3–5 kişi-gün.

<a id="lan-03"></a>

### LAN-03 · Medium · Sözdizimi doğrulayıcısı derlenemeyen Python adayını kabul ediyor

- **Yer.** `validation.py:15–26` (`validate_code`), `56–80` (`validate_test_code`), `dependency_graph.py:476–495` (`parse_project_file`), `improvement.py:440–458` (`check_candidate`).
- **Kök neden.** `ast.parse` ağaç oluşturuyor. Derleyicinin yaptığı kapsam kontrolleri ayrı bir aşama. [CPython 3.12 AST belgeleri](https://docs.python.org/3.12/library/ast.html#ast.parse) bu ayrımı açıklıyor.
- **Senaryo ve etki.** Modül sonuna yanlış girintiyle bir `return` ekleniyor. Statik kabul, gereksiz sandbox çalışmasına ve yanıltıcı geri bildirime yol açabiliyor. Modül yüklenirse Python hatayı yakalar. Test sırasında hiç yüklenmemesi halinde sonucun ne olacağı diğer kontrollerin kapsamına bağlı.
- **Çözüm.** Kaynak ve adayları hedef Python sürümünde, sınırlı kaynakla, çalıştırmadan `compile(source, path, "exec", dont_inherit=True)` ile doğrulayın. Sözdizimi, hedef sürüm uyuşmazlığı ve doğrulayıcı hatası ayrı sonuçlar olsun.
- **Alternatif ve ödünleşim.** Sandbox'ta tüm adayları toplu derlemek sürüm tutarlılığını güçlendirir. İlk geri bildirim için konteyner maliyeti getirir.
- **Regresyon riski.** Düşük–orta. Host yorumlayıcısı ve `Dockerfile.test:1` farklı sürümlerdeyse tek ortamda desteklenen sözdizimi yanlış reddedilebilir.
- **Doğrulama.** LAN-01'in geçerli modülüne dosya düzeyinde `return 1` eklendi. `check_candidate` kabul ederken `compile` ile `SyntaxError: 'return' outside function` alındı. Regresyon testinde aynı satır işlevin içinde geçmeli, dışında reddedilmeli. Benzer karşı örnekler `break` ve yinelenen parametreler.
- **Karmaşıklık.** Düşük, tek sürüm için 1–2 kişi-gün.

<a id="lan-04"></a>

### LAN-04 · Medium · İç içe projede test üretimi geçerli import adını reddedebiliyor

- **Yer.** `dependency_graph.py:71–99` (`get_module_name`), `225–245` (`add_import_names`), `improvement.py:203–242` (`generate_project_tests`), `llm.py:109–124` (`create_test_prompt`), `validation.py:43–78` (`imports_module`, `validate_test_code`), `approval.py:46–65` (`find_test_coverage_problem`).
- **Kök neden.** Dosya yolu tabanlı graf kimliği ile Python'un yükleyebildiği ad aynı kabul ediliyor. Graf daha kısa takma adları buluyor, üretim ve onay doğrulaması bire bir metin eşitliği istiyor.
- **Senaryo ve etki.** `apps/order-service/pyproject.toml` içinde `[tool.pytest.ini_options]` altında `pythonpath=["src"]` ve `apps/order-service/src/shop/price.py` var. `shop.price` çözümlenebilirken `apps.order-service.src.shop.price` içindeki tire doğrudan import sözdiziminde geçersiz. Ayrı bir proje kökü seçilmeden hedef üç denemeyi tüketip `test_generation_failed` ile atlanabilir.
- **Çözüm.** İç kimlik, çalışma kökü ve geçerli import adlarını ayırın. Üretme, doğrulama ve onay aynı çözücüyü kullansın. Kaynakla eşsiz eşleşme belirlenemezse LLM çağrısından önce açıklamalı bir atlama yapın.
- **Alternatif ve ödünleşim.** Alt proje kökünden ayrı çalıştırmak bugün kullanılabilir. Kökler arasındaki bağımlılık görünürlüğü azalır.
- **Regresyon riski.** Orta. İki alt projede aynı `shop.price` varsa birinin testi diğerinin kanıtı sayılmamalı.
- **Doğrulama.** Graf `shop.price` takma adını doğru kaydetti. `from shop.price import cost` ve `def test_a(): assert cost() == 9` döndüren sahte üretici üç kez çağrıldı. Gerçek `generate_project_tests` sonucu `None`, sandbox çağrı sayısı sıfırdı. Uzun ad doğrudan yazıldığında ayrıştırma hatası doğrulandı. Sonraki test aynı kısa adı doğru kökte kabul etmeli ve hedef dosyanın yüklendiğini ayrıca sınamalı. `tests/test_dependency_graph.py:332–366` yalnızca mevcut testlerin bağlantısını kapsıyor.
- **Karmaşıklık.** Orta, 3–5 kişi-gün.

<a id="lan-05"></a>

### LAN-05 · Medium · Uzun import zinciri döngü aramasını durduruyor

- **Yer.** `dependency_graph.py:423–465` (`find_cycles.visit`), `613` (`build_dependency_graph`), `analysis.py:85–94` (`without_file_limit`), `improvement.py:754–759` (`improve_project`), `approval.py:170–176` (`apply_change_set`).
- **Kök neden.** Tarjan algoritmasında her derinlik bir Python çağrı çerçevesi tüketiyor. Tek dosya düzeltmesi ve onay sırasında dosya sayısı sınırı kaldırılıyor, ancak grafın tamamı kuruluyor.
- **Senaryo ve etki.** Birbirini ardışık içe aktaran çok sayıda küçük modülde gerçek döngü bulunmasa bile işlem tarayıcıya ulaşmadan sonlanabiliyor. Bu örneği standart 200 dosyalık proje sınırı durduruyor.
- **Çözüm.** Özyinelemesiz, açık yığınlı Tarjan veya başka bir güçlü bağlı bileşen algoritması kullanın. Dosya, kenar ve bellek bütçelerini düzenleme hedefleri sınırından ayrı tutun.
- **Alternatif ve ödünleşim.** Büyük graf desteği gelene kadar ayrı bir analiz sınırıyla anlaşılır uyarı vermek daha ucuz, fakat büyük depolarda tek dosya işlemlerini kısıtlar.
- **Regresyon riski.** Orta. Bileşenler ve çıktı sırası değişmemeli. Mevcut üç düğümlü çevrim testi `tests/test_dependency_graph.py:103–111` korunmalı.
- **Doğrulama.** Geçici dizinde `m0000.py` ile `m1099.py` arasında 1.100 dosya oluşturuldu. Her biri ardılını içe aktardı, sonda `X=1` vardı. `sys.getrecursionlimit()` 1.000 idi. `scan_project` varsayılan eşikte `ProjectTooLargeError`, `without_file_limit({})` ile `RecursionError` verdi. Beklenti, yeterli bütçede boş çevrim listesi. Son düğüm başa bağlandığında tek bileşen dönmeli.
- **Karmaşıklık.** Orta, 2–4 kişi-gün.

<a id="lan-06"></a>

### LAN-06 · Low · Hatalı pytest ayar tipi proje keşfini sonlandırıyor

- **Yer.** `dependency_graph.py:137–157` (`read_toml_pythonpath`), `159–168` (`read_pytest_pythonpath`), `187–223` (`get_extra_import_roots`).
- **Kök neden.** Sözdizimi bozuk TOML işleniyor. `tool` ve `tool.pytest` düğümlerinin tablo olup olmadığı `.get` çağrılarından önce kontrol edilmiyor.
- **Senaryo ve etki.** TOML açısından geçerli fakat pytest şemasına uymayan bir alt proje tüm deponun graf kurulumunu durdurabiliyor. Hata kullanıcıya hangi alanı düzelteceğini söylemiyor.
- **Çözüm.** Her düzeyde türü doğrulayın. Etkilenen kök ve alanı tanılamaya ekleyin. Salt okumada kısmi sonuç, düzenlemede belirsiz importlar için kısıtlama uygulayın.
- **Alternatif ve ödünleşim.** Yol içeren kontrollü hata ile tüm çalışmayı durdurmak daha basit, diğer kökleri de etkiler.
- **Regresyon riski.** Düşük. `[tool.pytest]` ile `[tool.pytest.ini_options]` biçimlerini birlikte koruyun.
- **Doğrulama.** `app.py` ve `pyproject.toml` içindeki `[tool]` altında `pytest = false` ile `scan_project` çağrısında `AttributeError: 'bool' object has no attribute 'get'` çıktı. `tests/test_dependency_graph.py:386–394` bozuk sözdizimine ek olarak geçersiz tablo tipini de sınamalı.
- **Karmaşıklık.** Düşük, 0,5–1 kişi-gün.

<a id="lan-07"></a>

### LAN-07 · Low · Tek dosya ve proje yolları aynı Python uzantısını farklı yorumluyor

- **Yer.** `validation.py:86–113` (`validate_file_path`), `project_scanner.py:94–122` (`discover_project_files`), `mcp_server.py:115–129,167–176` (`analyze_code`, `improve_code`), `improvement.py:761–768` (`improve_project`).
- **Kök neden.** Tek dosya yolu kontrolü uzantıyı küçük harfe çeviriyor, keşif bire bir `.py` istiyor.
- **Senaryo ve etki.** `OTHER.PY` tek dosya kontrolünü geçiyor ancak proje listesine girmiyor. İyileştirmede alınabilecek test/dışlama uyarısı asıl sebebi açıklamıyor. Sonar'ın bu dosyayı fiilen indekslediği varsayılmadı.
- **Çözüm.** Ortak sınıflandırıcı kullanın. Desteklenen büyük/küçük harf davranışını ilgili çalışma ortamı ve tarayıcıyla sınayın. Desteklenmeyen biçime erken tanı verin.
- **Alternatif ve ödünleşim.** Şimdilik iki girişte de yalnızca `.py` kabul etmek öngörülebilir, daha önce ilk kontrolü geçen bazı yolları engeller.
- **Regresyon riski.** Düşük. Linux'ta `A.py` ve `A.PY` ayrı dosyalar olabileceğinden yol kimliklerini küçük harfe dönüştürmeyin.
- **Doğrulama.** Geçici projede `OTHER.PY`, `api.py`, `caller.py` ve `other.ts` vardı. `validate_file_path` ilkini döndürdü. `discover_project_files` yalnızca iki küçük harfli Python dosyasını buldu. Dosya, proje ve iyileştirme için ortak parametreli test eklenmeli.
- **Karmaşıklık.** Düşük, 0,5–1 kişi-gün.

## Python bağımlılıklarının taşınacağı sınırlar

[Mevcut çoklu dil önerisinin](docs/MULTI_LANGUAGE.md#L3) dayanağı 2.7.0. Python uygulamasını ilk adaptör olarak tutma, ortak sözleşme testleri, kilit dosyaları ve JS/TS pilotu önerileri uygun. Aşağıdaki ayrımlar özellikle önerinin 21–26, 38, 98–104 ve 149. satırlarındaki varsayımları güncelliyor.

| Bugünkü sorumluluk ve kanıt | Önerilen sahip ve neden |
|---|---|
| `bin/refinery-server` ve `.cmd` (eklenti kökü), `bootstrap.py:62–81,165–250`, `launcher.py:36–55,309–337`, `setup_check.py:39–48`, `requirements.txt:1–3` | Kontrol sürecinde Python 3.12+ ve MCP korunabilir. Kullanıcının uygulama dili ayrı bir özelliktir. `pysonar` sürümü Python profiline bağlanır. Windows ve POSIX başlatıcıları kalır. |
| `project_scanner.py:9–19,40–70,94–145`, `analysis.py:96–115`, `validation.py:86–113` | Ortak dosya envanteri bağlantı ve kapsam denetimini korur. Dil adaptörü uzantı, özel dosya adı, rol ve proje belirteçlerini tanır. Mevcut gizli dizin filtresi `.github/workflows` için dar bir istisna ister. `.git`, `.env` ve `.refinery` kapalı kalır. |
| `file_manager.py:22–80,92–103,116–141,256–282` | Python kodlama bildirimi `tokenize` ile Python adaptöründe kalır. Ortak dosya katmanı ham bayt, kodlama, BOM, satır sonu ve izinleri saklar. Yedek ve onay için ham bayt özeti, LLM için çözülen metin kullanılır. Bilinmeyen kodlamada düzenleme kapatılır. |
| `dependency_graph.py:14–58,64–245,271–417,497–622,628–740` | `src`, pytest kökleri, `__init__.py`, göreli import, `ast`, imza ve yeniden dışa aktarım Python'a özgüdür. Ortak katman düğüm kimlikleri, kenarlar, ters erişim ve çevrimlerdir. |
| `sonar.py:49–160`, `analysis.py:157–211`, `setup_check.py:108–146` | Tarayıcı seçimi derleme sistemi ve sürüme bağlıdır. Geçici dosya seçimi korunur. Mevcut boş `pyproject.toml`, açık kaynak/test listesi ve `pysonar` çağrısı bir profildir. Sunucu bağlantısı ve görev takibi ortak kalır. |
| `validation.py:13–80`, `improvement.py:57–112,178–260,398–458`, `llm.py:14–24,54–127` | Üretim dili, test çatısı, import örneği, API özeti, yorum belirteçleri, `python:S125` ve sözdizimi geri bildirimi adaptöre geçer. Tekil satır eşleşmesi yapan `edits.apply_edits` ortak kalabilir. |
| `sandbox.py:32–75,89–115,179–219,249–289,321–362,489–541`, `sandbox_image.py:33–163,246–289`, `Dockerfile.test:1–9`, `config.json:19–27` | Pytest komutu, dönüş kodları, çıktı, `PYTHONPATH`, requirements, pip ve temel imaj Python araç zinciri profilidir. Kaynak sınırları, ağ ve disk politikası ortak süreçte uygulanır. |
| `approval.py:46–125,193–241`, `improvement.py:188–201,686–734` | Oluşturulan testin adı, uzantısı, çalıştırma kökü, hangi kaynağı gerçekten yüklediği ve kaydedildiğinde toplanabilirliği test koşucusunun sorumluluğudur. Onay kimliği ve doğrulanmış değişiklik kümesi ortak kalır. |
| `scoring.py:16–120`, `reporting.py:12–66`, `analysis.py:117–155` | Puan matematiğini uyumlu tutun. Raporun tekil modül ve dosya varsayımlarını değiştirin. Ayrıştırma, kapsam, dil ve profil durumları puandan bağımsız raporlanmalı. |
| `mcp_server.py:34,91–250`, `launcher.py:37`, `config.py:36–48,204–287`, `plugins/refinery/skills/{analyze,improve}/SKILL.md:3–56`, eklenti ve pazar yeri tanımları | Sunucu adı, araç açıklamaları, yalnızca Python yönergeleri ve proje kökü belirteçleri destek matrisiyle uyumlu olmalı. Eski istemciler için komut adları ve varsayılan Python davranışı korunmalı. |
| `pytest.ini`, `tests/integration/` betikleri, `examples/shop-project/` ve `.github/workflows/tests.yml` | Kontrol sürecini sınayan Python testleri sürer. Destek açıklanacak her profil için ayrı gerçek tarama ve koşucu örneği eklenir. `plugins/refinery/.claude-plugin/make_icon.py` eklenti görseli üretir, kaynak dil desteğine bağlanması gerekmez. |

## SonarQube dil ve araç zinciri matrisi

**Sürüm sınırı.** 16 Aralık 2026'da erişilen [SonarQube Server 2026.6 karşılaştırması](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/overview) 48 satır içeriyor. Bunlara yatay bir denetim olan Secrets da dahil. [Dil dizininde](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages) ve [PostgreSQL sayfasında](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/postgres) ayrıca PostgreSQL var. Bu yüzden aşağıdaki tasarım 49 başlığı kapsıyor. `compose.yaml:23–24` değişken `sonarqube:community` etiketini kullanıyor. Yerel sunucu sürümü ve eklentileri bu incelemede doğrulanmadı.

**Sürüm kodları.** C, Community Build tablosunda bulunan yerleşik analizörü gösterir. P, Community Build 26.11 ve sonrasında ayrı topluluk eklentisi gerektiren dili gösterir. Bu üç dil için Server tablosundaki genel işaretler yerine [Community Build'in açık sürüm notu](https://docs.sonarsource.com/sonarqube-community-build/analyzing-source-code/languages/overview) esas alındı. S, genel Server tablosunda ticari sürümlerde yer alan başlığı, E, Server Enterprise ve üzerini gösterir. Cloud planları ayrıca doğrulanmalıdır. PostgreSQL için başvuru yapılan ayrıntı sayfası 2026.5 Developer ve üzerini belirtiyor. Ürün adları değiştikçe sunucu envanteri ve pilot tarama sonucu önceliklidir.

**Önerilen aşamalar.** 0 mevcut Python temelini sınar. 1 salt okunur ilk genişletmedir. 2 ayrı derleme ve test profillerini kapsar. 3 özel araç zinciri ve lisans doğrulaması ister. Tablodaki son sütun yazma özelliği değerlendirilmeden önce istenecek kanıttır. Python dışındaki tüm satırlar bugün plan durumundadır.

| Başlık ve sürüm kodu | Aşama | Analiz hazırlığı | Düzenleme için ek kanıt |
|---|---:|---|---|
| Python (C) | 0 | Mevcut pysonar, kök ve sürüm çözümü | Derleme, API koruması, pytest ile ilgili testlerin çalışması |
| JavaScript (C), TypeScript (C) | 1 | Node çalışma ortamı, ESM/CJS, TSConfig ve çalışma alanı eşleme | TS derleyicisi, dışa aktarımlar, Jest/Vitest, paketler arası testler |
| HTML (C), CSS (C) | 1 | Gömülü betik ve stil konumları | DOM, erişilebilirlik ve görsel regresyon testleri olan projede incelemeli öneri |
| XML (C), JSON (S), YAML (S) | 1 | Şema ve dosya rolü, kural profili | Şema ve tüketici testi, varsayılan salt okuma |
| Docker (C), Terraform (C), Azure Resource Manager (C), CloudFormation (C), Kubernetes/Helm (C), Ansible (S) | 1 | Dosya adı, içerik ve şablon bağlamı | Yerel doğrulama ve insan incelemesi, hiçbir canlı altyapı işlemi yok |
| GitHub Actions (S), Azure Pipelines (S) | 1 | Sabit iş akışı konumları ve YAML rolleri | Salt okuma, CI yetkisi taşıyan dosyalar için ayrı sahip onayı |
| Secrets (C) | 1 | Mevcut analizle örtüşen ayrı bulgu türü | Maskeli bildirim, ham içeriği modele göndermeme, otomatik düzenleme kapalı |
| Go (C) | 2 | Modül ve çalışma alanı kökleri | Derleme etiketleri, dışa açık API ve paket testleri |
| Java (C), Kotlin (C), Scala (P), Groovy (S) | 2 | JVM sürümü, derleme grafı ve gereken sınıf dosyaları | Maven/Gradle veya ilgili araç, modüller arası derleme, ikili uyum ve testler |
| C# (C), VB.NET (C) | 2 | SonarScanner for .NET ve çözüm kökü | Hedef çerçeve başına derleme, genel yüzey ve test raporu |
| PHP (C), Ruby (P) | 2 | Paket, otomatik yükleme ve çalışma sürümü | Ayrı araç zincirleri, PHPUnit veya RSpec, dinamik API için inceleme |
| Rust (P) | 2 | Cargo çalışma alanı ve özellikleri | Derleyici, genel API ve özellik kombinasyonlarının testleri |
| Shell (S), PowerShell (S) | 2 | Yorumlayıcı ve lehçe | Sözdizimi ve izole test, işletim ortamına etkili değişikliklerde inceleme |
| C (S), C++ (S), Objective-C (S) | 3 | CFamily analiz modu, araç ve platform tanımları | Tam derleme, başlık ilişkileri, ABI ve hedef platform testleri |
| Swift (S), Dart (S) | 3 | Ayrı SDK ve paket kökleri | Uyumlu çalıştırıcı, derleme ve test, gerekli Apple SDK'sı yoksa düzenleme kapalı |
| PL/SQL (S), T-SQL (S), PostgreSQL (S) | 3 | SQL lehçesi ve şema bağlamı | Sadece geçici veritabanında göç ve geri alma testi, insan onayı |
| ABAP (S), Apex (E), Gosu (E), MuleSoft DataWeave (E) | 3 | Ürüne özgü kaynak dışa aktarımı ve uygun analizör | Doğrulanmış platform testi bulunana kadar salt okuma |
| COBOL (E), JCL (E), PL/I (E), RPG (E) | 3 | Kayıt biçimi, kod sayfası, copybook ve iş tanımları | Kuruma ait izole doğrulama ortamı sağlanana kadar salt okuma |
| Flex (C), Delphi (E), VB6 (E), R (E) | 3 | Her biri için ayrı araç sürümü ve örnek proje | İlgili derleyici veya yorumlayıcı ve test kanıtı bulunana kadar salt okuma |

### Tarayıcı seçiminde bağlayıcı ayrımlar

- Birden çok Java kaynağı içeren projede `.class` çıktıları gerekir. Geçici kopyaya yalnızca kaynakları taşımak eksik kalır. [Java analiz gereksinimleri](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/java)
- .NET akışı `begin → build → end` sırasını izler. Mevcut `sonar.sources` ve `sonar.tests` argümanları bu tarayıcıda desteklenmiyor. [SonarScanner for .NET](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/scanners/dotnet/using)
- C ve C++ için uygun durumda AutoConfig seçilebilir. Objective-C için Compilation Database gerekir. Derleme yolları tarayıcı ortamıyla eşleşmeli. [CFamily modları](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/c-family/analysis-modes) ve [tarama ayarları](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/c-family/running-the-analysis)
- JS/TS analizinde Node çalışma zamanı ve TSConfig çözümü önemlidir. Üretilen geçici TSConfig tüm dosyaları tek programda birleştirebilir. Kullanıcı projesinden dışarı çıkan yolları kabul etmeden her kök için doğrulanmış yapılandırma üretin. [JS/TS/CSS belgeleri](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/javascript-typescript-css)
- `Dockerfile` uzantısız olabilir. `.sql` için sunucuda seçilmiş lehçeyi doğrulayın. Dosya son eki tek başına her iki ayrımı da çözmez. [Docker dosya kuralları](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/docker) ve [SQL uzantı ayarları](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/languages/postgres)

## Language Adapter sözleşmesi

Mevcut önerideki `Language` arayüzünü üç küçük sözleşme ve ortak bir yürütücü üzerinden uygulamak yeterli. Tek bir Python projesi hem pytest hem farklı bir koşucu kullanabilir. Aynı Maven derlemesi birden fazla JVM dilini üretebilir. Bu nedenle dil, derleme ve koşucu eşlemesini ayırmak tekrarı azaltır. Tüm adlar ve alanlar tasarım önerisidir.

| Sözleşme | Girdi ve çıktı | Hata halinde karar |
|---|---|---|
| `LanguageAdapter` | `classify(path, hints) → FileRole`, `decode(bytes) → SourceText`, `inspect(unit) → GraphFragment`, `check(before, after, usages) → Verdict`. Ek olarak yorum, API özeti ve prompt için izin verilen alanları verir. | `unsupported`, `ambiguous`, `invalid`, `unknown` ayrı durumlar. Ayrıştırıcı mevcut değilse graf eksik, boş bir graf gibi gösterilmez. |
| `ScannerProfile` | `plan(workspace, serverCapabilities, inventory) → ScanPlan`. Gerekli derlemeler, izinli girdiler, amaçlanan kaynak/test listesi, proje anahtarı ve yol eşlemesi. `reconcile(task, evidence) → Coverage`. | Dil, profil, analiz görevi ya da dosya eşlemesi doğrulanamadığında kısmi analiz. Sayısal puan eksik alanları temsil etmez. |
| `TestProfile` | `resolve(workspace, lockfiles) → RuntimePlan`, `collect(snapshot) → TestIds`, `run(snapshot, selected) → TestEvidence`. Üretim yolu ve hangi importun kaynağa ait olduğunu da döndürür. | Sıfır test, yalnızca atlanan test, rapor kaybı, zaman aşımı veya yeni hata ayrı sonuçlar. Bunlardan hiçbiri otomatik yazmaya izin vermez. |
| Ortak yürütücü | Kayıtlı profillerin veri olarak sunduğu planları doğrular. Kapsam, süre, bellek, işlem, ağ, geçici yazma alanı, LLM bütçesi ve dosya değişikliği ona aittir. | Depodan gelen yapılandırma araç komutu, kod yükleme yolu, token, hedef sunucu veya imaj belirleyemez. Yetkiyi ancak daraltır. |

**Veri modeli.** `FileId` çözümlenmiş depo kökü altındaki göreli POSIX yoludur. Dosyanın kimliği ve çalışma anındaki ham bayt özeti ayrıdır. `ModuleId` çalışma kökü, dil ve modülün yerel kimliğinden oluşur. Bir dosya birçok sembole, bir modül birçok dosyaya bağlanabilir. Koşullu derleme ve çoklu hedeflerde her kenar yapılandırma, tür, kaynak konumu ve güven düzeyi taşır. Import, çağrı, yeniden dışa aktarım, test referansı, derleme girdisi ve harici sözleşme ayrı kenarlardır. Çözülemeyen dinamik yüklemeler belirsiz kalır. Ölçülen test kapsamı ayrı veri olarak saklanır.

**Uyumlu yapılandırma.** Eski ayarlar Python profiline eşlenir. Kullanıcının izin verdiği profiller ile proje tercihleri kesiştirilir. Örneğin kullanıcı Python'da incelemeli düzenlemeyi ve TypeScript'te yalnızca analizi açtıysa `.refinery.json` bu listeyi daraltabilir. Eklenti dil tanımı çalıştırılabilir proje kodundan yüklenmez. `check_setup` her kök için sunucu sürümü, etkin analizör ve kalite profili, tarayıcı, derleyici, test ve düzenleme uygunluğunu gerekçesiyle verir. Sürüm veya izin nedeniyle erişilemeyen envanter `unknown` kalır.

**Yetki basamakları.** Keşif → doğrulanmış analiz → standartlaştırılmış öneri → onaylı yazma → isteğe bağlı otomatik yazma. Sözdizimi veya API kanıtının eksik olduğu profiller ancak salt okunur öneri sunar. İnsanın öneriyi görmesi çalışmayan aracı telafi etmez. Davranışları doğrulanmış profillerde üretilmiş teste dayanan değişiklikler en az kullanıcı incelemesi ister. İlgili testin gerçekten çalıştığı ölçülmeden otomatik yazma kapalı kalır. Ayrıntılar için [TX-05 ve TX-09](BUG_REPORT.md) ile [güvenlik incelemesine](SECURITY_AUDIT.md) bakın.

**Yürütme ortamı.** Gereken derleyici ve koşucular güvenilen, sürümü ve içerik özeti sabitlenmiş imajlarda çalışır. Bağımlılık önbelleğinin anahtarına kilit dosyası, mimari, temel imaj özeti, profil sürümü ve politika girer. Bağımlılık hazırlama, proje derlemesi, test ve tarayıcı yetkileri ayrılır. Proje kodu çalıştıran aşamaya Sonar ve LLM kimlik bilgisi verilmez. Tarayıcı derlemeyle bütünleştiğinde bu ayrım garanti edilemiyorsa o profil yalnızca yetkilendirilmiş CI ortamından doğrulanmış sonuç alır. JUnit veya yerel JSON raporu boyut sınırlı ve şema kontrollü okunur. Test kodunun ürettiği rapora tek başına güvenilmez. Çıkış kodu ve toplanan testlerle uyuşması aranır.

## Karma depoda bir çalışmanın akışı

1. **Envanteri dondur.** `services/api` altında Python, `web` altında TypeScript, `billing` altında C# ve `contracts` altında ortak bir şema düşünün. Etkin yapılandırmaları, kilit dosyalarını, kaynakları ve testleri aynı anlık görüntüyle ilişkilendirin. Dışlanan, üretilmiş, belirsiz ve yalnızca veri olarak gereken dosyaları ayrı tutun. Başka dizinlere giden sembolik bağlantı ve junction koruması sürsün.
2. **Çalışma köklerini çöz.** `pyproject.toml`, `package.json`, çalışma alanı tanımları, `.sln`, `.csproj` gibi belirteçlerden sahiplik çıkarın. Aynı adlı `utils` modülleri kökleriyle ayrılır. Birden fazla yapı tarafından kullanılan dosya tek kanonik kimlikle saklanır. `.NET` taramasının web dosyalarını da kapsayabildiği durumda hangi analizin puana esas olduğu önceden seçilir.
3. **Tarama planını kur.** Uyumlu kökleri aynı taramada birleştirin. Farklı derleme gerektiren birimlere ayrı kararlı Sonar proje anahtarları verin. Aynı anahtara ardışık kısmi taramalar göndermeyin. Anahtar, dal, görev, analiz ve yerel anlık görüntü eşleşmesini doğrulayın. Dosya/konum eşleşmesi kanıtlanamayan konuları etki alanı dışında saklayın.
4. **Puan ile kapsamı birlikte bildir.** Her profil için beklenen, gözlenen, kapsam dışı, çözülemeyen dosya sayıları ve gerekçeleri bulunmalı. Kapsamı doğrulanan dosyaları tekilleştirip mevcut dosya puanlarıyla ortalamayı hesaplayın. Kök puanlarının ortalaması, dosya sayısı farklı köklere eşit ağırlık verir. Örneğin iki Python dosyası 100 ve 90, tek TS dosyası 60 ise tam kapsamda sonuç `floor(250/3)=83` olur. TS analiz edilemiyorsa yalnızca Python alt kümesi 95 olarak gösterilir. Tüm depo durumu `partial`, tüm depo puanı ve geçme kararı boş kalır. Kullanıcının açıkça seçtiği alt kapsam ayrı etiketlenir.
5. **Değişikliğin etkisini izle.** Python servisindeki yanıt şeması değiştiğinde TS istemci ve C# tüketici sözleşmeleri de etkilenebilir. OpenAPI, protobuf, SQL şeması veya FFI gibi ilişkileri ayrı kanıtlarla ekleyin. Bağ çözülemediyse kapsamı genişletin veya otomatik uygulamayı kapatın. Her profilin başlangıç ve aday testleri aynı ortamda çalışmalı.
6. **Bütün öneriyi doğrula.** Adayları önce özel kopyada birleştirip ilgili derleme, statik analiz ve testleri yeniden çalıştırın. Bir profil başarısızsa tüm öneriyi durdurun. Bir dosya inceleme gerektiriyorsa tüm küme onay bekler. Onay anlık görüntü, politika, araç sürümleri, testler ve aday özetlerini kapsar. Harici bir değişiklik varsa yeniden doğrulayın. Yerel yazımdan önce tek kilit, doğrulanmış yedek ve kurtarma günlüğü gerekir. Birden çok Sonar sunucu işleminin atomik olarak geri alınabildiği varsayılmamalı.

## Geçiş ve sürüm kapıları

| Aşama | Teslim | Geçiş için ölçülebilir koşul |
|---|---|---|
| 0 | LAN regresyon örnekleri ve Python adaptörü | Mevcut yeşil testler korunur, yedi karşı örnek beklenen güvenli sonuca döner. Eski raporlar ve ayarlar okunur. Aynı sürüm ve profilde makul farklar açıklanır. |
| 1 | Keşif, kapsam ve JS/TS salt okuma pilotu | Örnek Python + TS deposunda beklenen her dosyanın rolü ve akıbeti açıklanır. Eksik analizör, eksik TSConfig, çakışan yol ve toplanmayan test olumlu karar üretemez. Önce/sonra gerçek sunucu örneği saklanır. |
| 2 | JS/TS için incelemeli düzenleme, ardından çoklu derleme profilleri | En az bir başarısız derleme, API kırılması, yeni test hatası, yetkisiz dosya ve onay sonrası değişiklik senaryosunda çalışma ağacı değişmez. Başarılı öneride gerçek derleme ve test kimlikleri rapordadır. |
| 3 | Özel dil ve araç zincirleri | Destek açıklanan her dil ve hedef sürüm için küçük olumlu/olumsuz örnek depo, lisanslı çalıştırıcı gerektiğinde onun kanıtı, tarayıcı dizini ve hata örneği bulunur. Kanıt olmayan hücre açıkça deneysel veya desteklenmiyor olarak görünür. |

Örnekler Windows, Linux ve macOS üzerinde yollar, büyük/küçük harf, CRLF, Unicode ve platforma özel çalıştırıcılarla sınanmalı. Her platformda aynı araçların çalıştığı varsayılmamalı. Gerçek tarayıcı ve konteyner işleri yalnızca güvenilen CI bağlamında, maliyet sınırlarıyla yapılmalı. Performans için ayrıştırma sonuçları dosya özeti ve çözücü ayarlarına göre önbelleğe alınabilir. Değişen kök ve ters bağımlılarını geçersiz kılın. LLM isteklerinde önce korunan adlara ve sorun satırlarına bütçe ayırın. Çok dilli geçişin başarı ölçütü, her profilin destek beyanını yeniden üretilebilir kanıtla sınırlamasıdır.
