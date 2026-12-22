# Refinery 3.5.0 — Hata ve karar kuralı raporu

16 Aralık 2026 · `173e0c8` · [Ana denetim](PRODUCTION_READINESS_AUDIT.md) · [Test kanıtı](TEST_GAP_ANALYSIS.md)

İlk öncelik kullanıcı dosyalarını korumak ve testlerin gerçekten çalıştığını göstermek. TX kayıtları yazma, doğrulama ve kurtarmayı, BUG kayıtları analiz, edit ve işletim davranışlarını kapsar. AST ve dil keşfi deneyleri [dil raporunda](MULTILANGUAGE_DESIGN.md), güven sınırları [güvenlik raporunda](SECURITY_AUDIT.md) yer alır. Aynı neden bir kez sayıldı.

**Kanıt sınırı.** Doğrulama, belirtilen girdide yerel kodun o sonucu verdiğini ifade eder. Bir servis yanıtı taklit edilmişse gerçek sunucunun bu yanıtı hangi sürümde ve sıklıkta ürettiği ayrıca doğrulanmalıdır. Kasıtlı politikaların ürün vaadiyle uyuşmadığı durumlar ayrıca işaretlendi. Her kayıtta önce etki ve kanıt, ardından öneri ve geri uyumluluk maliyeti verilmiştir. Düşük karmaşıklık yerel bir değişikliği, orta birden fazla birimin birlikte değişmesini, yüksek veri biçimi, süreçler arası koordinasyon veya taşıma gerektiren işi ifade eder.

## Yazma, onay, geri yükleme ve test kararı

TX-01–TX-10 geçici dizinlerde tekrarlandı. Bu bölümdeki göreli motor dosyaları `plugins/refinery/engine/` altındadır. Windows üzerinde Python 3.12.10 ile `-B -I` kullanıldı. Proje ve `REFINERY_HOME` geçiciydi. SonarQube, Claude ve imaj hazırlama çağrıları gerektiğinde test ikameleriyle değiştirildi. TX-05, TX-06 ve TX-09 için motorun kopyalama, pytest argümanları ve karar mantığı korundu. Yalnızca `execute_container` yerine geçici kopyada, eklenti otomatik yüklemesi kapalı yerel pytest 9.2.0 ile denetim için yazılan küçük örnekler çalıştırıldı. Docker davranışı bu deneylerle doğrulanmadı. Eşzamanlılık ve kesinti deneylerinde olay sırası kontrollü olarak oluşturuldu. Bu, hatanın mümkün olduğunu gösterir, sahadaki sıklığını ölçmez.

<a id="tx-01"></a>

### TX-01 — İki işlem aynı proje kilidini alabiliyor

**High · Doğrulandı** — `run_lock.py:30–45,48–81` (`read_lock`, `try_create_lock`, `project_lock`). MCP araçları bu kilide `mcp_server.py:53–84` üzerinden güveniyor.

- **Kök neden.** Tekil dosya oluşturma atomik olsa da eski sahip okunduktan sonra kilit yolu yeniden doğrulanmadan siliniyor. Çıkışta da sahip denetlenmiyor.
- **Senaryo ve etki.** Çökmeden kalan kaydı iki oturum okuyor. B gecikince A yeni kilitle giriyor. B, A’nın kilidini silip aynı bölgeye giriyor. Yedekler, yazmalar ve analizler çakışabilir.
- **Doğrulama.** `tests/test_run_lock.py:34–41` örneğindeki eski kaydı oluştur. B’yi `read_lock` dosyayı okuduktan sonra bir olayla beklet. A kilidi aldıktan sonra B’yi serbest bırak. İki iş parçacığı da içeri girdi ve B çıkınca A hâlâ içerideyken kilit dosyası kayboldu. Kabul ölçütü aynı anda en fazla bir sahip olmasıdır.
- **Çözüm.** Sabit bir dosya tanıtıcısında işletim sistemi kilidi tut. PID ve işlem bilgisini tanılama amacıyla sakla. **Alternatif.** Otomatik devralmayı kapatıp doğrulanmış elle kurtarma sağlamak daha basit, çökme sonrası kesinti daha uzun olur.
- **Regresyon riski yüksek.** Windows ve POSIX üzerinde süreç ölümü, boş veya yarım kayıt ve ayrı projelerin paralelliği sınanmalı. **Karmaşıklık orta.**

<a id="tx-02"></a>

### TX-02 — Son kontrolden sonra gelen kullanıcı düzenlemesi kaybolabiliyor

**High · Doğrulandı, iki zamanlama** — `improvement.py:523–596` (`apply_project_changes`), `file_manager.py:220–247,256–280` (`restore_backup_set`, `write_project_files`).

- **Kök neden.** Aday özeti yedek öncesinde karşılaştırılıyor. Son yazma ve geri alma sırasında hedefin hâlâ beklenen sürüm olduğu denetlenmiyor. Bir editör proje kilidine katılmıyor.
- **Senaryo ve etki.** Kullanıcı yedek alındıktan sonra veya yeni analiz sürerken dosyayı kaydediyor. Uygulama ya da hata sonrası geri yükleme bu kaydı üzerine yazarak kaybedebiliyor.
- **Doğrulama.** `tests/test_project_improvement.py:342–368` düzeneğinde `create_backup_set` gerçek kopyayı oluşturduktan hemen sonra `shop/cart.py` dosyasına ayırt edici bir yorum yaz. İkinci koşuda aynı yazmayı yeni analiz ikamesi içinde yapıp `RuntimeError` üret. İlk koşu `completed` döndü, ikincisi hata verdi. Her ikisinde de yorum çalışma ağacında ve yedeklerde yoktu.
- **Çözüm.** Önceki ve hedef bayt özetlerini kaydet. Yazmadan hemen önce tekrar denetle. Geri alırken sadece motorun yazdığı sürüm hâlâ mevcutsa değiştir. Çatışmada iki sürümü de koru. Son okuma ile değiştirme arasındaki yarış tamamen kapanmaz. **Alternatif.** Ayrı kopyada yama üreterek kullanıcıya birleştirme bırakmak daha güvenli, ek adım gerektirir.
- **Regresyon riski yüksek.** Formatlayıcı, editör ve satır sonu dönüşümleri ek çatışmalar doğurabilir. **Karmaşıklık yüksek.**

<a id="tx-03"></a>

### TX-03 — Bozuk yedek doğrulanmadan çalışma ağacına yazılıyor

**High · Doğrulandı, üç bozulma biçimi** — `backups.py:65–84` (`restore_backup`), `file_manager.py:36–44,100–103,116–142,220–248` (`read_source_code`, `calculate_code_hash`, `create_manifest`, `find_changed_files`, `restore_backup_set`).

- **Kök neden.** Dosyalar sırayla değiştiriliyor, doğrulama en sonda yapılıyor. Mevcut dosyalar için güvenlik yedeği alınıyor ancak hata yolunda otomatik kullanılmıyor. Metin üzerinden hesaplanan özet UTF-8 BOM değişimini ayırt etmiyor.
- **Senaryo ve etki.** Kısmen kopyalanmış veya bozulmuş bir yedek, geçerli dosyaların yerine karışık sürümler ya da bozuk içerik bırakabilir. Elle kurtarma gerekebilir.
- **Doğrulama.** İki dosyada `x = 1` yedeği alıp kaynakları `x = 2` yap. Ayrı koşularda ikinci yedeği sil, `x = 9` ile değiştir veya sadece BOM ekle. Sonuçlar sırasıyla `FileNotFoundError` ve (1,2), `RuntimeError` ve (1,9), `restored` ve BOM eklenmiş içerik oldu. Kabul ölçütü hasarlı sette hiçbir hedefin değişmemesidir.
- **Çözüm.** Sürümlü manifestte ham bayt özeti kullan. Tüm yolları ve kopyaları geçici alanda önceden doğrula. Yazma hatasında güvenlik yedeğiyle çatışma denetimli kurtarma yap. **Alternatif.** Ön doğrulama ve açık kurtarma kimliği daha ucuzdur, disk hatasında elle müdahale gerekir. Özet tek başına yedeğin kökenini kanıtlamaz.
- **Regresyon riski yüksek.** Eski metin özetleri için geriye uyumlu okuma, BOM ve farklı kodlamalar gerekir. **Karmaşıklık yüksek.**

<a id="tx-04"></a>

### TX-04 — İsteğe bağlı test kaydı hata verdiğinde uygulanan öneri yeniden kullanılabiliyor

**High · Doğrulandı** — `approval.py:73–135,137–160,253–283` (`save_generated_tests`, `apply_approved_changes`, `apply_change_set`), `pending_reviews.py:42–65` (`load_review`, `delete_review`).

- **Kök neden.** Kaynak değişikliği tamamlandıktan sonra testler kaydediliyor. Altyapı kaynaklı `RuntimeError`, `OSError` ve `ValueError` yakalama bloğunun dışında kalıyor. Temizlik ve onay kaydını silme adımları atlanıyor.
- **Senaryo ve etki.** Varsayılanı kapalı `save_generated_tests` etkinse ikinci test toplama sırasında altyapı hatası, kaynağı ve doğrulanmamış testi diskte bırakıp çağrıyı başarısız gösterebiliyor. Dosyalar eski hâline dönerse aynı kimlik yeniden uygulanabiliyor.
- **Doğrulama.** `tests/test_approval.py:41–80,96–114` düzeneğinde ilk toplamada test listesi döndür, ikincide `RuntimeError` üret. Kaynak ve test yazıldı, `load_review` hâlâ öneriyi buldu. Kaynak yedeğini geri yükleyip aynı kimlikle başarılı kontrolleri tekrarlayınca `completed` döndü ve `test_shop_report_1.py` oluştu. Değişmiş kaynakta normal özet denetimi yine geçerlidir.
- **Çözüm.** Kaynak uygulama durumunu kalıcı kaydet, sonuç ve yedek kimliğiyle aynı çağrıyı tekrar yazmadan yanıtla. İsteğe bağlı test kaydını ayrı ve hata halinde temizlenebilir bir adım yap. **Alternatif.** Testleri ayrı bir onaylı işlemle kaydetmek arayüzü genişletir.
- **Regresyon riski yüksek.** Yazma öncesi geçici hatalarda yeniden deneme hakkı korunmalı. **Karmaşıklık yüksek.**

<a id="tx-05"></a>

### TX-05 — Sıfır test çalışmasına rağmen değişiklik otomatik yazılabiliyor

**High · Doğrulandı, mevcut ve üretilen testler ayrı sınandı** — `dependency_graph.py:529–603` (`build_dependency_graph`), `improvement.py:178–186,938–967` (`get_test_origin`, `improve_project`), `sandbox.py:179–196,489–539` (`judge_run`, `check_project_tests`), `validation.py:56–80` (`validate_test_code`).

- **Kök neden.** Test sayılan dosyadaki import, modülün test edildiği varsayımına dönüşüyor. Proje testlerinde pytest çıkış kodu 5, her iki test türünde çıkış 0 kabul ediliyor. Fiilen geçen ilgili bir vaka aranmıyor.
- **Senaryo ve etki.** Sadece import içeren bir dosya, varsayılan ayarda hem test üretimini hem kullanıcı incelemesini devre dışı bırakabilir. Üretilen testlerin tamamı atlandığında da doğrulama başarılı görünebilir. Bu ikinci yol inceleme şartını tek başına kaldırmaz.
- **Doğrulama.** `cart.py` içindeki `total()` 1 döndürsün. `test_cart.py` yalnızca `from cart import total` içersin. LLM ikamesi 2 döndüren aday, analiz ikamesi 80 ve 100 puan versin. İki pytest koşusu da 5 döndürdü. Motor `existing` ve `completed` bildirdi, 2 diske yazıldı. Ayrı koşuda tek üretilen vaka `pytest.mark.skip` ile atlandı. Hem kod doğrulama hem test kararı olumlu oldu.
- **Çözüm.** Testi olmayan projelerde üretime izin ver. Otomatik yazma için hedefle ilişkili çalışan ve geçen vaka kanıtı iste. Belirsizlikte incelemeye yönlendir. Üretilen her modül için geçen test ara. **Alternatif.** Salt toplam geçen test sayısı ucuzdur ancak alakasız testleri ayıramaz.
- **Regresyon riski orta.** Koşullu testlerde daha fazla inceleme gerekebilir. `tests/test_sandbox.py:35–45` ile korunan testsiz başlangıç davranışı sürmeli. **Karmaşıklık yüksek.**

<a id="tx-06"></a>

### TX-06 — Parametreli testlerde yeni hata bilinen hatayla karışabiliyor

**High · Doğrulandı, iki aday** — `sandbox.py:89–112,179–208,375–434` (`parse_failed_line`, `parse_pytest_output`, `judge_run`, `run_project_baseline`).

- **Kök neden.** pytest özetindeki ilk ` - ` ayıracında kimlik kesiliyor. Aynı önekle başlayan vakalar kümede tek elemana düşüyor. Varsayılan `allow_known_test_failures=true` ile alt küme denetimi bu kaybı fark etmiyor.
- **Senaryo ve etki.** Başlangıçta bir vaka başarısız, diğer vaka başarılı. Aday ikincisini bozsa da test kapısından geçebilir.
- **Doğrulama.** `test_total(value)` içinde `assert total() == value` kullan. Değerler 0 ve 1, pytest kimlikleri `price - case0` ve `price - case1` olsun. Başlangıçta `total()` 1 döndürürken bir vaka başarısız oldu. 2 döndüren adayda iki vaka, 0 döndüren adayda yalnızca diğer vaka başarısız oldu. İkisi de kabul edildi. Ayrıştırılan tek kimlik `test_cart.py::test_total[price` idi. Sayı karşılaştırması tek başına yetmez.
- **Çözüm.** pytest kancasından tam vaka kimliği, aşama ve sonuç al. Eksik veya tutarsız kayıtta yeni hataları kabul etme. **Alternatif.** Bilinen hataları kabul etmeyi kapatmak hemen uygulanabilir, önceden sorunlu projeleri engeller.
- **Regresyon riski orta.** Parametreler, Unicode, eklentiler, kurulum ve temizlik hataları kapsanmalı. **Karmaşıklık orta.**

<a id="tx-07"></a>

### TX-07 — Geri alma, önceden bulunmayan dosyaları koruyor

**Medium · Doğrulandı, iki oluşturma yolu** — `backups.py:65–84` (`restore_backup`), `file_manager.py:144–179,220–243` (`create_backup_set`, `restore_backup_set`), `approval.py:266–283` (`apply_change_set`).

- **Kök neden.** Güvenlik yedeği yalnızca mevcut dosyaları temsil ediyor. Başlangıçtaki yokluk ve onay sonrası eklenen testler ilk yedekte yer almıyor.
- **Senaryo ve etki.** Bir geri yüklemeyi geri almak silinmiş dosyayı tekrar kaldırmıyor. Kaynak değişikliğini geri almak yeni testleri bırakıyor. Bu testler sonraki inceleme kararını etkileyebilir.
- **Doğrulama.** A ve B’yi yedekle. A’yı değiştir, B’yi sil. Yedeği, sonra `safety_backup_id` ile güvenlik yedeğini yükle. Sonuç `restored` olmasına rağmen B kaldı. Tüm dosyalar eksikken güvenlik kimliği `None` oldu. TX-04 deneyinde kaynak geri alındığında oluşturulan test de kaldı.
- **Çözüm.** Önceki yokluğu ve yeni dosyanın özetini işlem kaydına ekle. Yalnızca aynı içeriği taşıyan oluşturulmuş dosyanın kaldırılmasını kullanıcıya onaylat. **Alternatif.** Geri alma kapsamını mevcut kaynaklarla sınırlandırıp kalan yolları açıkça bildir. Elle temizlik gerekir.
- **Regresyon riski yüksek.** Sonradan kullanıcı tarafından değiştirilmiş dosyalar silinmemeli. **Karmaşıklık orta.**

<a id="tx-08"></a>

### TX-08 — Test üretimi başarısız olunca sıradaki uygun dosyalar atlanıyor

**Medium · Doğrulandı** — `improvement.py:139–176,686–734,846–865` (`select_target_files`, `prepare_attempt_targets`, `improve_project`).

- **Kök neden.** Dosya kotası, test üretimi başarısız olabilecek hedefler elenmeden uygulanıyor. Hazır hedef kalmazsa listenin geri kalanı incelenmeden işlem bitiyor.
- **Senaryo ve etki.** En düşük puanlı dosya için test üretilemediğinde mevcut testleri olan sonraki dosyalar da hiçbir öneri alamıyor. Sonraki çalıştırma aynı sıralamayı tekrarlayabilir.
- **Doğrulama.** `tests/test_project_improvement.py:430–461` yardımcısında `INITIAL_SCORES` içindeki `shop/report.py` puanını 70, kotayı 1 yap. İki üretim yanıtında da import bulunmasın. `no_eligible_files`, sıfır düzeltme denemesi, iki test üretimi ve sıfır düzeltme çağrısı gözlendi. `cart.py` ve `pricing.py` kota yüzünden atlandı.
- **Çözüm.** Denenip elenen hedefleri sonraki seçimden çıkar. Kullanıcının çağrı ve dosya sınırını aşmadan sıradaki adayları değerlendir. **Alternatif.** Kota kesin olarak bittiyse kalan hedefleri devam bilgisiyle bildir. Kullanıcı yeni çalıştırma başlatır.
- **Regresyon riski orta.** Harcama üst sınırı ve deterministik sıralama korunmalı. **Karmaşıklık düşük–orta.**

<a id="tx-09"></a>

### TX-09 — Üretilen testler, aynı klasördeki mevcut proje testlerini gizliyor

**High · Doğrulandı** — `sandbox.py:36–38,489–539` (`GENERATED_TESTS_DIR`, `check_project_tests`), `improvement.py:188–201` (`get_generated_test_path`).

- **Kök neden.** Benzersiz dosya adı seçiliyor ancak üretilen test varsa proje koşusu tüm `tests_generated/` klasörünü dışlıyor. İkinci koşu sadece açıkça verilen üretilmiş yolları çalıştırıyor.
- **Senaryo ve etki.** Bu klasörü zaten kullanan bir projede başka bir modül için test üretildiğinde, mevcut regresyon testi her iki koşudan da kaybolabiliyor. TX-05’ten farklı olarak başka proje testleri geçse bile bu vaka dışarıda kalır.
- **Doğrulama.** `tests_generated/test_cart.py` içinde `total() == 1` denetle. Başlangıçta bir test geçti. Sonucu 2 yapan adayı, ilgisiz ve geçen `tests_generated/test_stock.py` ile birlikte ver. Proje koşusu 5, üretim koşusu 0 döndürdü ve aday kabul edildi. Aynı aday ek test olmadan doğru biçimde reddedildi.
- **Çözüm.** Proje testlerini üretilmiş dosyaları eklemeden çalıştır. Sonra sadece gereken dosyaları ayrı koşuya ekle. **Alternatif.** Yalnızca yeni yolları `--ignore` ile dışlamak daha ucuzdur, ad çakışması ve özel toplama davranışları sınanmalıdır.
- **Regresyon riski orta.** Projenin pytest ayarları ve üretilmiş testlerin bağımsız koşusu korunmalı. **Karmaşıklık düşük–orta.**

<a id="tx-10"></a>

### TX-10 — Kesinti, çok dosyalı değişikliği yarım bırakabiliyor

**High · Kontrollü kesintide doğrulandı** — `file_manager.py:189–218,256–280` (`replace_file`, `write_project_files`), `improvement.py:549–574` (`apply_project_changes`), `run_lock.py:76–82` (`project_lock`).

- **Kök neden.** `os.replace` tek dosya için kullanılıyor. Çoklu yazma adımları kalıcı kaydedilmiyor. `except Exception` normal analiz hatalarını geri alıyor ancak `KeyboardInterrupt` bu yola girmiyor.
- **Senaryo ve etki.** İki ilişkili dosyanın ilki değiştikten sonra işlem kesilirse sonraki çalışma karma sürümü devralabiliyor. Tam yedek varsa elle kurtarma mümkün.
- **Doğrulama.** Geçici örnek projede kilit altında `cart.py` ve `pricing.py` değişikliklerini uygula. İlk `replace_file` çağrısını gerçek işlevle tamamla, ikinciden önce `KeyboardInterrupt` üret. Yalnızca `shop/cart.py` değişti. Bir yedek vardı ve kilit kalkmıştı. Gerçek süreç öldürme ve elektrik kesintisi sınanmadı.
- **Çözüm.** Yazmadan önce dayanıklı işlem kaydına yedek kimliğini ve hedef özetlerini yaz. Yeniden girişte yarım işlemi saptayıp TX-02 çatışma kurallarıyla kurtar veya açık müdahale iste. **Alternatif.** Yakalanabilir kesintilerde geri alma kapsamını genişletmek ucuzdur, süreç aniden kapanırsa yetersiz kalır.
- **Regresyon riski yüksek.** Kurtarmanın tekrar çalışması ve kurtarma sırasında ikinci hata sınanmalı. **Karmaşıklık yüksek.**

## Analiz ve puanlama

<a id="bug-01"></a>

### BUG-01 — Eksik issue sayfaları geçerli tam sonuç sayılıyor

**High · Yerel karar doğrulandı, API yanıtları sentetik.** `sonar.py:298–341 get_sonar_issues`, `analysis.py:117–155,192–211 group_issues_by_file / run_project_analysis`, `improvement.py:576–596 apply_project_changes`.

- **Neden ve senaryo.** Sayfa boşsa, `paging.total` yoksa veya motorun 10.000 sınırına gelinirse fonksiyon yalnız liste döndürüyor. Sınırdaki log uyarısı rapora ulaşmıyor. 10.001’inci kayıt tek gerçek kaynak hatası olabilir.
- **Etki.** Eksik rapor geçebilir. Önceki ve sonraki taramalar farklı oranlarda eksikse geri alma kararı da güvenilmez.
- **Doğrulama.** `sonar_get` yerine toplamı 10.001 gösteren 20 × 500 test dosyası kaydı, ayrı koşuda toplamı 501 gösteren 500 kayıt ve boş ikinci sayfa verildi. Motor 10.000 ve 500 kayıtla durdu. `a.py` için iki durumda da 100 ve `True` çıktı. Sayfalama hatası için hedef sonuç `incomplete`, yazma izni kapalı olmalı.
- **Çözüm.** Beklenen sayı, benzersiz issue anahtarları, sayfa ilerlemesi ve tamamlık taşıyan sonuç nesnesi kullan. Tamamlanamayan taramanın puanını karar dışı bırak. **Alternatif.** Sunucu destekliyorsa dosya bazında böl, yinelenenleri anahtarla ayıkla. İstek sayısı ve arada değişen veri riski artar.
- **Regresyon riski orta.** Küçük projelerde mevcut normal sayfalamayı koru. 499, 500, 501, 10.000, 10.001, eksik metadata ve tekrar eden sayfa sınanmalı. **Karmaşıklık orta.**

<a id="bug-02"></a>

### BUG-02 — Tek dosya analizi hatalı kaynağa geçer puan verebiliyor

**High · Doğrulandı, tarayıcı ve API taklit edildi.** `analysis.py:30–79 run_analysis` ve `138–155 score_project_files`, `tests/test_analysis.py:115–134`.

- **Neden ve senaryo.** Proje yolu grafikteki ayrıştırma hatasını zorunlu başarısızlık sayıyor. Tek dosya yolu bu kontrolü yapmadan boş issue listesini puanlıyor.
- **Etki.** Aynı girdinin analiz ve iyileştirme önkoşulları çelişiyor. Kullanıcı çalışmayan bir modülü temiz sanabilir.
- **Doğrulama.** Geçici `a.py` içine `def bad(:` yazıldı. Başarılı görev ve `[]` ile `run_analysis` 100/True, `run_project_analysis` 100/False ve `parse_error` verdi. Gerçek kurulumda tarayıcı tüm işi reddederse bu örnek geçer puan üretmez.
- **Çözüm.** Ortak bir dosya geçerlilik kaydı üret. Ayrıştırma veya kodlama başarısızsa raporun neden alanını doldur ve `passed=false` döndür. **Alternatif.** Taramadan önce dosyayı reddetmek daha ucuzdur, servis tanıları kaybedilir.
- **Regresyon riski orta.** Kullanılan Python sürümünün tanımadığı yeni sözdizimini “desteklenmeyen sürüm” olarak ayır. **Karmaşıklık düşük–orta.**

<a id="bug-03"></a>

### BUG-03 — Aynı SonarQube anahtarında görev ve sonuçlar karışabiliyor

**High · Yerel yarış ve yanlış eşleme doğrulandı. Sunucu geçmişi üzerindeki etki koşullu.** `sonar.py:109–126,143–175 run_sonar_scan`, `178–203 scan_lock`, `272–318 wait_for_analysis / get_sonar_issues`, `analysis.py:40–62 run_analysis`, `plugins/refinery/skills/analyze/SKILL.md:56–72`.

- **Neden ve senaryo.** Kök kilitleri farklı iki çalışma kopyası aynı proje anahtarını kullanabiliyor. Metadata yolu sadece anahtardan türetiliyor. Silme ve okuma, tarayıcı kilidinin dışında. Görev bekleme yalnız durum döndürüyor. Sonraki sorgu anahtar düzeyinde, tek dosya puanlaması tüm listeyi kabul ediyor. Skill aynı proje için tek dosya ve tam taramada aynı anahtarı öneriyor.
- **Etki.** Başka görevi bekleme, başka dosyaya ceza yazma veya tam tarama yerine dar kapsamlı bir anlık görüntüye göre karar verme. Üretim CI anahtarıyla paylaşım özellikle sakıncalı. Geçmişteki issue durumlarının değişimi canlı sunucuda sınanmadı. [Sonar analiz kapsamı](https://docs.sonarsource.com/sonarqube-server/project-administration/adjusting-analysis/setting-analysis-scope/setting-initial-scope) ve [10.4 sürümündeki geçmiş davranış](https://docs.sonarsource.com/sonarqube-server/10.4/user-guide/issues) bu riski değerlendirmek için kaynaklardır.
- **Doğrulama.** İki geçici kökte aynı `q` anahtarıyla sahte tarayıcıya iki farklı görev yazdırıldı. A kilidi bıraktıktan sonra `get_task_url` okumadan B taraması tamamlatıldı. İkisi de B’nin `id=3` adresini aldı. Ayrı kontrolde `q:other.py` için tek BLOCKER verildiğinde `a.py` 80 oldu. Proje yolunda aynı kayıt puan dışıydı.
- **Çözüm.** Her taramaya özel çalışma ve metadata dizini ayır. Sunucu, anahtar ve dal bazında iş sonuçlanıp sayfalar alınana dek koordinasyon sağla. Sonucun beklenen analizle bağını desteklenen sunucu olanaklarıyla teyit et. Doğrulanamıyorsa belirsiz say. Tek dosyada yalnız ilgili bileşeni puanla ve CI anahtarına kısmi yayın yapma.
- **Alternatif.** Refinery için ayrı proje anahtarıyla tam kapsam tara, istenen dosyayı yerel olarak süz. Daha fazla kod aktarır, kullanıcıya önceden bildirmek gerekir. Ayrı makinelerin yazmasını yerel kilit engellemez.
- **Regresyon riski yüksek.** Mevcut anahtar geçmişi, token izinleri ve bekleme süreleri değişebilir. Teste iki sunucu, iki kök, farklı anahtarlar ve eşzamanlı CI ekle. **Karmaşıklık yüksek.**

<a id="bug-04"></a>

### BUG-04 — Toplam ceza düşerken proje puanı düşebiliyor

**High · Kabul politikası farkı doğrulandı.** `scoring.py:79–120 calculate_score / calculate_project_score`, `reporting.py:42–53 create_project_report`, `improvement.py:523–596 apply_project_changes`, `README.md:6–7,23–26`, `docs/DESIGN.md:121–127`.

- **Neden.** Tek dosya puanı sıfırda sınırlı. Ham toplam ceza sınırsız. Geri alma yalnız ham ceza büyüdüğünde çalışıyor. Eşit ceza, yeni başarısız dosya veya yeni BLOCKER için bağımsız koşul yok.
- **Senaryo ve etki.** İki dosyada sırasıyla 15 ve 0 HIGH varken puanlar 0/100. Sonra 9 ve 5 HIGH olursa puanlar 10/50. Ham ceza 150→140, proje 50→30, başarısız dosya 1→2. Daha önce geçen dosya kaybedilebilir. Dört MEDIUM yerine bir BLOCKER da aynı 20 puana mal olur.
- **Doğrulama.** Yukarıdaki diziler gerçek `score_file` ve `create_project_report` ile üretildi. Son rapor analiz ikamesinden döndürüldü. Geçici yazma `completed` oldu. Ayrı 10→10, 20→20, 100→100 koşularında da değişiklik kaldı. Bu, tasarımdaki toplam ceza kuralını uygular. README’nin yalnız daha iyi sonucu tutma iddiası daha kuvvetlidir.
- **Çözüm.** Mevcut ham cezayı koru. Otomatik yazmada tam ve karşılaştırılabilir rapor, gerilemeyen dosya geçiş durumu, yeni ağır bulgu olmaması ve tanımlı bir iyileşme ara. Eşitlik veya metrik çatışmasını incelemeye taşı.
- **Alternatif.** Sadece mevcut kuralı belgeleyip dosya bazlı farkı açıkça göster. Geriye uyumlu kalır, sessiz otomatik gerileme sürer.
- **Regresyon riski orta.** Önceden kabul edilen çapraz dosya düzenlemeleri inceleme gerektirebilir. **Karmaşıklık orta.**

<a id="bug-05"></a>

### BUG-05 — Tek dosya analizinde dışlama ayarı atlanıyor

**High · Araçtan tarayıcı hazırlığına kadar doğrulandı, dış aktarım yapılmadı.** `mcp_server.py:91–131 analyze_code`, `analysis.py:30–58 run_analysis`, `project_scanner.py:72–92,114–122 is_excluded_file / discover_project_files`, `README.md:225–238`.

- **Neden ve senaryo.** Tek dosya aracı birleştirilmiş yapılandırmayı okuyor fakat dışlama desenini uygulamıyor. `exclude` kapsamındaki kaynağı analiz etmek isteyen bir kullanıcı veya istemci aracı doğrudan çağırabiliyor.
- **Etki.** Taranmayacağı belgelenmiş bir dosya, yapılandırılan SonarQube sunucusuna gönderilecek kopyaya girebilir. Dışlama bugün sandbox kopyası için de gizlilik garantisi sağlamaz.
- **Doğrulama.** Geçici kökte `{"exclude":["a.py"]}` ile `analyze_code` çağrıldı. Sahte süreç `--sonar-sources a.py` aldı, rapor 100 döndü. Düzeltilmiş durumda tarayıcı hiç başlamamalı. Aynı kullanıcı ve proje desenlerini, iç içe dizinleri ve açıkça istenen test dosyalarını ayrı sına.
- **Çözüm.** Göreli yolu ortak kapsam kararından geçir. İstisna isteniyorsa kullanıcıya açık bir yetki olarak sun. **Alternatif.** Tekil talebin dışlamaya üstün geldiğini belgelemek daha az iş gerektirir ancak otomatik çağrılardaki aktarım riskini bırakır.
- **Regresyon riski orta.** Hariç tutulan dosyayı elle analiz edenlerin davranışı değişir. **Karmaşıklık düşük.**

## LLM yanıtları ve hata yönetimi

<a id="bug-06"></a>

### BUG-06 — Tek bir S125 kaydı bütün yorum korumasını kaldırıyor

**High · Koruma davranışı doğrulandı, modelin fiilen sileceği varsayılmadı.** `improvement.py:387–396,398–432 create_candidate / find_removed_comments`, `approval.py:220–233 apply_change_set`, `CHANGELOG.md:31–34`.

- **Neden ve senaryo.** Yorumlanmış kod çok satırlı olabildiği için `python:S125` bulununca tüm dosya için erken `[]` dönüyor. Diğer kurallarda da ±1 satır istisnası konuyla ilgisiz başlığa uygulanabiliyor. Onay aşamasındaki `check_candidate` yorum kontrolünü içermiyor.
- **Etki.** İşlev testleri değişmeden telif, lisans veya gerekçe kaybolabilir. LLM istemindeki koruma talimatı tek başına yeterli güvence sağlamaz.
- **Doğrulama.** İlk satıra `# Copyright example`, altıncıya yorumlanmış atama ve S125 koyuldu. Başlığı ve atamayı silen aday için `find_removed_comments` boş liste verdi. Beklenen sonuç ilgisiz başlığı korumaktır.
- **Çözüm.** Başlıkları her zaman koru veya kaldırmayı ayrı onaya bağla. S125 istisnasını doğrulanmış satır aralığıyla sınırla, aynı denetimi onayda uygula. **Alternatif.** Yorum kaybeden her adayı incelemeye göndermek kolaydır, bilerek silinen eski kodda ek iş yaratır.
- **Regresyon riski orta.** Çok satırlı ve yinelenen yorumları, shebang ve kodlama bildirimlerini sına. **Karmaşıklık orta.**

<a id="bug-07"></a>

### BUG-07 — Çelişkili veya kısmen bozuk edit yanıtı kısmen uygulanabiliyor

**Medium · Yanıt ayrıştırıcısında doğrulandı.** `edits.py:28–98,105–143 parse_edits / apply_edits`, `llm.py:89–105 create_project_fix_prompt`, `improvement.py:373–396 create_candidate`, `tests/test_edits.py:55–98`.

- **Neden ve senaryo.** Blok dışı açıklamalara ve isteğe bağlı sarmalayıcılara bilerek izin veriliyor. `NO_CHANGES` yalnız başına olmalı kuralı, geçerli blok da varsa denetlenmiyor. Bozuk ikinci bloğun her iki etiketi de tanınmazsa metin olarak atılabiliyor.
- **Etki.** Birbiriyle ilişkili iki değişiklikten ilki aday olur. Sonraki sözdizimi ve test kapıları hâlâ çalışır, ancak eksik niyeti her zaman yakalamaz.
- **Doğrulama.** `x=1` ve `y=1` içeren kaynakta ilk blok x’i 2 yapsın. İkinci bloğun iki etiketini `serch` ve `replce` yaz. Sonuç `x=2, y=1` ve hata `None` oldu. `NO_CHANGES` ardından geçerli x bloğu da uygulandı. Tek başına `NO_CHANGES` kontrolü değişiklik üretmedi.
- **Çözüm.** Yanıt kiplerini birbirini dışlar kıl. Başlatılan her edit için eksiksiz bir çift zorunlu olsun. Bozuk çift varsa tümünü reddet. **Alternatif.** Sürümlü JSON dizi şeması daha kolay doğrulanır, kaçış karakteri ve model çıktı maliyeti artabilir.
- **Regresyon riski orta.** Aynı satırda kapanış etiketleri, CRLF, dosya sonu ve yinelenen arama kontrolleri korunmalı. **Karmaşıklık orta.**

<a id="bug-08"></a>

### BUG-08 — pytest başlangıç hatası tüm aday grubunu durduruyor

**Medium · Yerel pytest 9.2.0 ve süreç ikamesiyle doğrulandı.** `sandbox.py:21–30,130–177 execute_container`, `improvement.py:481–517 select_passing_candidates`, `tests/test_sandbox.py:267–284`.

- **Neden ve senaryo.** Bir modülün başlatılmasındaki isim hatası onu içe aktaran `conftest.py` yüklemesini bozabiliyor. pytest 4 döndürüyor. Motor 0, 1, 2 ve 5 dışındaki sonuçları doğrudan altyapı hatasına çeviriyor. Mevcut test 1 döndürüyor.
- **Etki.** Başlangıçta `baseline_failed` yerine istisna, aday koşusunda tek tek sınama yerine erken durma görülebilir. Aday bu yolla onaylanmaz.
- **Doğrulama.** Geçici `conftest.py`, tanımsız isim atayan küçük bir modülü import etti. Gerçek `python -B -m pytest -q -p no:cacheprovider` çıkışı 4 oldu. Bu sonuç ve başarılı temizlik ikamesiyle `RuntimeError: Unexpected sandbox return code: 4` alındı. Yerel eski denetim notundaki örnek bu sürümde yeniden sınandı.
- **Çözüm.** Başlangıç ve aday çalışmasını ayır. Önceden çalışan konfigürasyonda aday kaynaklı yükleme hatasını reddet. [pytest çıkış kodu 4](https://docs.pytest.org/en/stable/reference/exit-codes.html) komut kullanım hatasını da kapsar. Bütün 4 sonuçlarını körlemesine aday hatası sayma.
- **Alternatif.** Aynı parametrelerle özgün örneği bir kez tekrar çalıştırmak daha güvenilir ayrım sağlar, ek koşu gerektirir. **Regresyon riski orta.** Geçersiz seçenek, 125 ve gerçek Docker arızası tanıları korunmalı. **Karmaşıklık orta.**

<a id="bug-09"></a>

### BUG-09 — Okunamayan komşu dosya tek hedefli iyileştirmeyi de durduruyor

**Medium · Doğrulandı, başlangıç testleri başarılı varsayıldı.** `dependency_graph.py:476–495 parse_project_file`, `file_manager.py:36–48,116–127 read_source_code / create_manifest`, `improvement.py:754–806 improve_project`.

- **Neden ve senaryo.** Grafik okuma sorununu kaydedip devam ediyor. Başlangıç manifesti istenen dosyadan bağımsız bütün kaynakları metin olarak yeniden okuyor. UTF-8 dışı, kodlama bildirimi olmayan başka kaynak burada istisna üretiyor.
- **Etki.** Uygun hedef için dahi sandbox hazırlığı ve başlangıç testi yapıldıktan sonra akış kesiliyor. Gerekçe mevcut, fakat kısmi analiz veya erken önkoşul kararı yok.
- **Doğrulama.** `a.py` geçerli, `z.py` içinde tek başına `0x81` bulunan metinle `only=["a.py"]` çağrıldı. Grafik z’yi okunamayanlar listesine ekledi. `SourceEncodingError` oluştu, ilk Sonar çağrısı sayısı sıfırdı.
- **Çözüm.** Ön kontrolde ham bayt manifesti kur. Okunamayan dosyanın kapsama etkisi belirsizse otomatik yazmayı açık gerekçeyle durdur. **Alternatif.** Tüm projeyi erken reddetmek daha basittir, bağımsız dosyalarda kısmi sonuç vermez.
- **Regresyon riski orta.** Eski yedek özetleri ve geçerli Latin-1/BOM dosyaları korunmalı. **Karmaşıklık orta.**

<a id="bug-10"></a>

### BUG-10 — Geçerli dosya listesi tarayıcı komutuna sığmayabiliyor

**Medium · Windows ve kurulu pysonar ayrıştırıcısı ile doğrulandı.** `sonar.py:117–153 run_sonar_scan`, `analysis.py:85–94 without_file_limit`, `project_scanner.py:94–145 discover_project_files`.

- **Neden ve senaryo.** Kaynak/test yollarının hepsi virgülle tek argümana katılıyor. Windows toplam komut sınırı, ilk karakteri tire olan yollar ve virgüllü adlar için ön kontrol yok. `improve_code` ve onayda dosya sayısı sınırı da kaldırılıyor.
- **Etki.** Tarama başlayamaz veya kapsam yanlış yorumlanabilir. [Windows CreateProcessW sınırı](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw) sonlandırıcı dahil 32.767 karakterdir. [Sonar kapsam biçimi](https://docs.sonarsource.com/sonarqube-server/project-administration/adjusting-analysis/setting-analysis-scope/setting-initial-scope) virgülle ayrılır.
- **Doğrulama.** `lib_000_`…`lib_199_` + 160 adet a + `.py` adlarıyla liste 34.399, gözlenen komut 34.889 karakter oldu. Aynı listeyi alan zararsız boş Python alt süreci WinError 206 verdi. Gerçek `ConfigurationLoader.load` normal kaynak/test seçeneklerini kabul etti, `-first.py` için çıkış 2 verdi. `part,b.py` aynen aktarıldı, Java tarafındaki yorum sınanmadı.
- **Çözüm.** İzole kopyaya motorun ürettiği desteklenen ayar dosyası veya kısa kapsam kökleri ver. Kaynak ve testlerin ayrık kaldığını kanıtla. Temsil edilemeyen yollar için işlem öncesi tanı döndür. **Alternatif.** Komut uzunluğu ön kontrolü düşük maliyetlidir, büyük proje desteğini açmaz.
- **Regresyon riski orta.** Kopyadaki göreli bileşen kimlikleri ve kullanıcı ayarlarından izolasyon korunmalı. **Karmaşıklık orta.**

<a id="bug-11"></a>

### BUG-11 — Yapılandırma katmanları farklı kurallar uyguluyor

**Medium · Üç farklı davranış doğrulandı.** `config.py:114–164,204–221,253–285,287–311 read_plugin_score_settings / is_valid_project_setting / get_config`, `mcp_server.py:370–381`, `improvement.py:244–250,481–488,777–784`, `approval.py:84–85,199–205,235–241`, `README.md:190–217`.

- **Neden.** Kullanıcı JSON'u birleştirildikten sonra genel şema denetimi yok. Eklenti puan seçenekleri ise sunucu hazır olmadan doğrulanıyor. `test_timeout` saklanıp sınırlandırılıyor fakat üretim çağrıları `project_test_timeout` kullanıyor.
- **Senaryo ve etki.** Kullanıcı dosyasında HIGH ağırlığı −10, tek HIGH için 110 puan verdi. `REFINERY_THRESHOLD=96.5` ile gerçek MCP başlatması günlük ayarından önce hata kodu 1 ile sonlandı, `check_setup` erişilemedi. `test_timeout` değerleri 1 ve 30 iken tek hedefte de başlangıca 120 saniye iletildi. Proje dosyası negatif ağırlığı kabul etmiyor.
- **Doğrulama.** Geçici `REFINERY_HOME/config.json` ile `get_config` sonucunu `score_file` işlevine ver. Ayrı temiz ortamda kesirli ayarla `mcp_server.py` sürecinin başlangıcını izle. Üçüncü deneyde `run_project_baseline` ikamesine geçen dördüncü argümanı ölç. Kabulde puan 0–100 aralığında, tanılama erişilebilir ve etkin süre kullanıcıya bildirilmiş olmalı.
- **Çözüm.** Her katmanın izinli alanlarını ve son yapılandırmayı doğrula. Hatalı ayarda yazmayı kapat, tanılama aracını kullanılabilir bırak. Tek dosya akışının proje testleri kullandığını belgeleyip kullanılmayan seçeneği geçiş uyarısıyla kaldır veya anlamını tanımla.
- **Alternatif.** Sadece başlangıçta ayrıntılı tanı sunmak basittir, istemci araçlarına erişim sorununu bırakır. **Regresyon riski orta.** Eski JSON, sıfır ağırlık, `96.0` ve proje önceliğini koru. **Karmaşıklık orta.**

<a id="bug-12"></a>

### BUG-12 — Bozuk kurulum hazır sanılıyor

**Medium · Hazırlık kararında doğrulandı.** `bootstrap.py:72–81,167–194,228–251 is_ready / is_working_venv / prepare`, `launcher.py:309–341 run_directly / main`, `tests/test_launcher.py:202–214,239–243`.

- **Neden ve senaryo.** Damga özeti ve dosya varlığı yeterli. Temel yorumlayıcı kaldırılınca veya sunucu çalıştırıcısı bozulunca `is_working_venv` çağrılmadan hızlı yola giriliyor.
- **Etki.** MCP açılamayabilir. İlk kurulumdaki açıklayıcı geçici `check_setup` yolu da atlanır.
- **Doğrulama.** Yalnız geçici bir sanal ortam dizininde doğru damga ve sıfır baytlık sunucu dosyası oluşturuldu. `is_ready=True` ve `prepare` aynı yolu verdi. Bozuk dosya yürütülmedi. Eksik dosya kontrolü ayrı ve çalışıyor.
- **Çözüm.** Sunucu başlatma hatasında güvenilir ortamda kısa sağlık kontrolü yap. Kurulum kilidi altında yeni sürümlü ortam oluştur veya açık onarım tanısı döndür. **Alternatif.** Her başlangıçta doğrulama daha basit, açılış süresini artırır.
- **Regresyon riski orta.** Aynı ortamı kullanan ikinci Windows oturumuna ve çevrimdışı çalışan kuruluma zarar verilmemeli. **Karmaşıklık orta.**

<a id="bug-13"></a>

### BUG-13 — Docker temizleme hatası asıl sonucu gölgeleyebiliyor

**Medium · Alt süreç ikamesiyle doğrulandı.** `sandbox.py:130–177 execute_container`, `mcp_server.py:36–51 user_errors`, `tests/test_sandbox.py:42–61`.

- **Neden ve senaryo.** `finally` içinde ikinci `subprocess.run` çağrısı kendi zaman aşımını yönetmiyor. Başarısız temizlikte yalnız belirli bir İngilizce çıktı tolere ediliyor. `subprocess.TimeoutExpired`, `TimeoutError` sınıfından türemiyor.
- **Etki.** Test sonucu kaybedilebilir. İlk hata gölgelenebilir ve kullanıcı kalan konteynerin durumu hakkında yeterli tanı alamaz. Gerçek konteynerin kaldığı gösterilmedi.
- **Doğrulama.** Sırayla başarılı süreç ve temizlikte `TimeoutExpired(...,10)` üretildi. Fonksiyon `TestRun` yerine `TimeoutExpired` verdi. Aynı senaryoyu başarısız test ve ilk zaman aşımıyla tekrarla.
- **Çözüm.** İlk kararı ve temizlik durumunu ayrı kaydet. Temizlik belirsizken yeni yazma başlatma. Yalnız o çalışmanın kimliğine ait konteynerin yokluğunu sınırlı süreyle kontrol et. **Alternatif.** Temizlik sorununu tek bir eyleme dönük altyapı hatasıyla bildir, ilk nedeni koru. Daha az durum ayrıntısı sunar.
- **Regresyon riski orta.** `--rm` ile bitmiş kapsayıcı, erişilemeyen daemon ve zaman aşımı ayrılmalı. **Karmaşıklık düşük–orta.**

## Karşı örneklerle korunan davranışlar

Varsayılan beş önem derecesinin her biri için 0–200 adet eş etkili issue ile 1.005 kombinasyonda ham ceza, sıfır tabanı ve 96 eşiği doğrulandı. Gerçek testler çok etkili issue başına tek ceza, çakışan aramalar, eski biçim önem dönüşümü, tekil yedek adları ve normal istisnada geri alma davranışlarını da kapsıyor. Bu mekanizmaların kaldırılmasını gerektiren kanıt yok. Karşılaştırılabilirlik ve güven düzeyi [mimari incelemede](ARCHITECTURE_REVIEW.md) ele alınıyor.
