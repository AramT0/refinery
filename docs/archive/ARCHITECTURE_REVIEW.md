# Refinery mimari incelemesi

16 Aralık 2026 · v3.5.0 · `173e0c8` · [Karar ve kapsam](PRODUCTION_READINESS_AUDIT.md)

**Öneri.** Tek yerel Python sürecini ve sekiz MCP aracını koruyun. Birinci öncelik test, Sonar ve dosya kanıtlarını aynı çalışma sürümüne bağlamak. Dilleri ayırma çalışması bu karar noktaları kararlı hale geldikten sonra daha düşük risk taşır. Ayrı ağ servislerine geçmeyi gerektiren yük veya organizasyon kanıtı yok.

## Çalışan sistem

İzlenen 24 motor modülünde AST ile 61 farklı yönlü yerel import bağlantısı çıkarıldı. Bu dosyalar arasındaki doğrudan import grafında çevrim bulunmadı. Dinamik yükleme, subprocess ve dolaylı fonksiyon çağrıları bu sayıya dahil değil. `approval` → `improvement` bağlantısı tek yönlü. Bu bağımlılık doğrulama ve yazma kurallarının paylaşılmasını sağlıyor.

```mermaid
flowchart TD
    Client[Claude Code ve iki Skill] --> Start[Başlatıcı ve bootstrap]
    Start --> MCP[stdio MCP sunucusu]
    MCP --> Check[Kurulum denetimi]
    MCP --> Gate[Kök doğrulama, proje kilidi ve ilerleme]
    Gate --> Analyze[Dosya veya proje analizi]
    Gate --> Improve[İyileştirme]
    Gate --> Approval[Onay]
    Gate --> Restore[Yedekten geri yükleme]
    MCP --> List[Yedek listesi]
    Improve --> Analyze
    Approval --> Analyze
    Analyze --> Graph[Keşif ve AST grafı]
    Analyze --> SQ[Geçici kopya, pysonar, CE ve issue API]
    SQ --> Score[Puanlama ve JSON rapor]
    Improve --> LLM[Claude CLI, edit ve aday denetimi]
    Improve --> Tests[İmaj hazırlama ve pytest]
    Approval --> Tests
    Improve --> Review[Öneri deposu]
    Review --> Approval
    Approval --> Write[Yedek, yazma ve yeniden analiz]
    Improve --> Write
    Write --> Analyze
    Write --> Restore
    List --> Storage[Proje verisi]
    Restore --> Storage
    Score --> Storage
```

Şema iş akışını gösteriyor. Her okun ayrı bir modül importuna karşılık gelmesi gerekmiyor. Tek dosya analizinde graf kurulmaz. İyileştirmede `only` yalnızca değiştirilebilecek dosyaları daraltır. Yapılandırma, günlük ve ilerleme katmanları diğer akışlarla ortaktır.

| Sorumluluk ve iz | Korunacak nitelik | Doğrulanacak sınır |
|---|---|---|
| `plugins/refinery/bin/refinery-server{,.cmd}` → `launcher.py:189–341` → `bootstrap.py:184–252` | İlk bağlantıda beklerken geçici araç, kurulu ortamda doğrudan başlatma | Temiz kurulum, sürüm geçişi, kopan istemci, güvenilir çalışma dizini. BUG-12, SEC-01 |
| `mcp_server.py:36–85,88–367` → `config.py:287–311`, `validation.py:86–142`, `run_lock.py:47–82` | Beklenen hatalar için açık iletiler, mutlak yol doğrulaması, proje kilidi | Yetkili kök, kopan bağlantıda yazma durumu, eski kilit. SEC-02, TX-01 |
| `logger_config.py:5–11`, `progress.py:26–78` | stderr ile protokol ayrımı, ContextVar, kalp atışı, gönderim hatalarında akışın devamı | Aynı anda farklı projeler, istemci iptali, çıktı kotası. SEC-04/10 |
| `analysis.py:30–79,96–230`, `project_scanner.py:94–145`, `dependency_graph.py:529–622` | Deterministik keşif, göreli yollar, testlerin ve dışlanan kaynakların ayrımı | Tekil seçim, eksik graf ve gerçek test çalışması. BUG-02/05, TX-05, LAN-01…07 |
| `sonar.py:75–203,214–353` → `scoring.py:16–120` → `reporting.py:12–133` | Ayrı kopya ve boş TOML, aynı sunucu görev kontrolü, çoklu etki başına tek ceza | CE görevi, bileşenler, sayfa bütünlüğü, tarama çıktısının kimliği. BUG-01/03/04/10 |
| `improvement.py:139–260,344–521,670–989` → `llm.py:54–128,193–247` ve `edits.py:28–143` | Tekil tam satır eşlemesi, adayın tamamına denetim, düzenli sonuç sırası, sınırlı tekrar | Eksik edit, yorum koruması, maliyet, aday kaynağı. BUG-06/07, TX-08 |
| `sandbox_image.py:153–295` → `sandbox.py:47–219,375–539` | İzole geçici kopya, ayrı test koşuları, başlangıç ve aday karşılaştırması | Kurulum güveni, test kimlikleri, çıktı ve temizlik. SEC-05/10, TX-05/06/09, BUG-08/13 |
| `pending_reviews.py:30–65` → `approval.py:137–283` → `improvement.py:523–596` | İçerik kullanıcıdan tekrar alınmıyor. Yeniden kontrol, kaynak değişimi tespiti ve yeniden analiz var. | Onay ile kalıcı sonucun bağlanması. TX-02/04, SEC-02/08 |
| `file_manager.py:116–282`, `backups.py:34–84` | Kodlamayı önceden denetleme, tek dosyada geçici yazma, güvenlik yedeği | Kesintide kurtarma, ham baytlar, yedek kökeni. TX-03/07/10, SEC-06 |

### Yerel ve uzaktaki durum

- `<proje>/.refinery/` kilit, JSON raporlar ve yedekleri tutar. `list_backups` salt listeleme niyetiyle çağrılsa da dizin oluşturabilir. Salt okunur kaynak bağlama ile gerçek bir yazmasız çalışma farklı özelliklerdir.
- `REFINERY_HOME`, sonra `CLAUDE_PLUGIN_DATA`, sonra `~/.refinery` sırasıyla ayarlar, bekleyen öneriler ve tarayıcı iş alanı belirlenir. Başlatıcının sanal ortamı doğrudan eklenti verisindedir. `REFINERY_HOME` tek başına sanal ortamın yerini değiştirmez.
- Her Sonar taraması dış sistemde bir kayıt oluşturabilir. Çalışma ağacını geri yüklemek uzak durumu geri almaz. Artan cezada telafi taraması var. `improvement.py:571–574` istisna yolunda yalnız dosyalar geri konur. İstemciye son bilinen analiz ile geri yüklenen yerel sürümün eşleşme durumu ayrıca gösterilmeli.
- Üretilmiş testler varsayılan olarak projeye yazılmaz. `review_required` yalnız o anki öneri kümesini bekletir. Önceki denemelerde uygulanmış dosyalar bulunabilir. Tek bir kullanıcı komutu birden fazla yedek üretebilir.

## Mimari bulgular

<a id="arc-01"></a>

### ARC-01 — Sayfaları tam bir rapor da analiz kapsamını kanıtlamıyor

**High · Yerel puanlama doğrulandı, sunucu senaryosu koşullu.** `analysis.py:117–155 group_issues_by_file / score_project_files`, `scoring.py:16–77 get_impacts / get_scored_severity / analyze_issues`, `reporting.py:42–65 create_project_report`, `tests/test_scoring.py:20–24`.

- **Kök neden.** Keşfedilen her kaynak için boş bir kayıt oluşuyor. İndekslenme kanıtı yok. Hiç issue bulunmaması, bilinmeyen önem seviyesi ve tanınmayan bileşen farklı durumlar. İlk ikisi puana sıfır ceza olarak yansıyabiliyor. BUG-01 sayfa eksikliği ile ilgilidir. Burada bütün sayfaların gelmesi de yeterli olmaz.
- **Senaryo ve etki.** Sunucu kapsamı yerel envanterden dar olabilir. [SonarQube kapsam doğrulaması](https://docs.sonarsource.com/sonarqube-server/2026.1/project-administration/adjusting-analysis/setting-analysis-scope/verifying-analysis-scope) zorunlu dışlamaları da dikkate alır. Ek olarak yeni bir API önem kodu bilinenlerin dışında kalabilir. Otomasyon bu durumda gerçek kapsamın üzerinde güven bildirir.
- **Doğrulama.** `impacts=[{"severity":"UNKNOWN"}]` ile eski `severity=BLOCKER` alanını birlikte içeren tek sentetik kayıt 1 issue, 0 ceza, 100/True verdi. Test ve ilgisiz bileşenler aynı `unscored_issue_count` içinde toplanıyor. Gerçek sunucuda tek bir global dışlama ve temiz kontrol dosyasıyla beklenen/işlenmiş farkını sına.
- **Çözüm.** İşlenmiş dosyaları, testleri, sunucu dışlamalarını, proje düzeyini, eşlenmeyen kayıtları ve puanlanamayan etkileri ayrı raporla. Kapsam veya önem belirsizse otomatik kararı askıya al. **Alternatif.** Kullanıcıya sözlü uyarı daha ucuzdur, MCP tüketicilerinin `passed` kullanmasını durdurmaz.
- **Regresyon riski yüksek.** Mevcut istemcilerin yeni durum alanını görmezden gelmesi ve INFO ağırlığı sıfır olan geçerli bulgularla belirsizliğin karışması önlenmeli. **Karmaşıklık yüksek.**

<a id="arc-02"></a>

### ARC-02 — Adayın dayandığı proje sürümü ve onay kapsamı eksik

**Medium · Statik tasarım riski.** `improvement.py:736–805,874–875,918–966 improve_project`, `643–668 create_review_payload`, `approval.py:162–261 apply_change_set`, `reporting.py:12–66 create_project_report`.

- **Kök neden.** Değiştirilen dosyanın özeti saklanıyor. Testlerin, bağımlılıkların, etkili politikanın, Sonar profilinin, modelin ve ilişkilendirilmiş analiz kimliğinin birlikte sürümlendiği çalışma kaydı yok. Onayda güncel koşullar tekrar okunuyor.
- **Senaryo ve etki.** Öneri beklerken test kapsamı daralır veya kabul eşiği değişir. Kaynak özeti aynı kaldığında yeni koşullar altında yeniden sınanan değişiklik önceki kararla uygulanabilir. Yeni koşullar gerçekten güvenliyse bu meşru olabilir. Kullanıcının neyi gördüğünü ve farkı sonradan belirlemek zorlaşır.
- **Doğrulama.** Öneri ve rapor alanlarını incele. İki farklı test ağacı ve aynı kaynakla onay tekrarında değişen doğrulama kapsamını raporlayan sözleşme testi ekle. TX-02 yazma anındaki editör yarışını ayrı ele alır.
- **Çözüm.** İlgili dosyalar ve politika için sürümlü bir çalışma kaydı tut. Etkili bir değişiklikte ilk öneriyi koru, değişen kanıtı göster, yeniden yetkilendirme iste. Raporlara hassas olmayan profil ve araç sürümlerini ekle. **Alternatif.** Tüm ağacı tek özetle bağlamak kolaydır, ilgisiz doküman değişikliklerinde gereksiz ret üretir.
- **Regresyon riski orta.** Önceki sürüm önerilerinin yeniden üretilmesi gerekebilir. **Karmaşıklık yüksek.**

<a id="arc-03"></a>

### ARC-03 — Çalışma başına toplam maliyet ve süre bütçesi yok

**Medium · Boyut ve çağrı sayısı doğrulandı, gerçek token, ücret ve süre riski koşullu.** `config.json:2–6,15–35`, `analysis.py:85–94 without_file_limit`, `improvement.py:57–118 build_file_context / is_too_large`, `203–261 generate_project_tests`, `460–521 select_passing_candidates`, `670–734 run_parallel / prepare_attempt_targets`, `llm.py:54–128 create_project_fix_prompt / create_test_prompt`.

- **Kök neden.** Dosya, deneme, paralellik ve bağlantı bağlamı için ayrı sınırlar var. Kaynak, issue JSON'u, hata geri bildirimi, model çıktısı ve MCP'ye dönen tam dosyalar ortak kotaya sayılmıyor. Dosya başına sınır yalnız iyileştirme hedefi seçerken kullanılıyor.
- **Senaryo ve etki.** Çok sayıda test gerektiren büyük depoda aynı dosyalar tekrar kopyalanır. Eşzamanlı üretim sırasında birden fazla konteyner hazırlanabilir. Tekil çağrılar sınırlıyken toplam kullanıcı tüketimi ve disk/CPU süresi bekleneni aşabilir.
- **Doğrulama.** 524.288 ASCII kaynak karakteri, 100 küçük sentetik issue, 8.000 bağlam karakteri ile `create_project_fix_prompt` 555.735 karakter üretti. Model çağrısı yapılmadı. On aday toplu halde başarısız, tek tek başarılı olduğunda gerçek seçim algoritması 12 test değerlendirmesi yaptı ve hiçbirini tutmadı.
- **Çözüm.** İlk istekte tahmini üst sınırı göster. Çalışma boyunca çağrı, girdi/çıktı, süre, eşzamanlı imaj ve geçici disk tüketimini ayrı izle. Kotada kontrollü dur, daha önce yazılmış dosyaları ve devam edilebilecek adımı bildir. Korunan API adlarına ve zorunlu kurallara öncelik ver. Bağlam eksildiyse raporla.
- **Alternatif.** Sadece `max_files_per_run` azaltmak anlık yükü düşürür. Uzun tekil girdiyi ve yinelenen çalıştırmaları sınırlamaz.
- **Regresyon riski orta.** Gereksiz erken durma ve eksik bağlam daha az çözüm üretebilir. **Karmaşıklık orta–yüksek.**

<a id="arc-04"></a>

### ARC-04 — Kurulum kontrolü gerçek analiz yetkisini ölçmüyor

**Medium · Statik ve ortama bağlı.** `setup_check.py:108–155,176–205 check_sonarqube / check_scanner / check_setup`, `sonar.py:94–105,233–237,272–318`, `README.md:79,111–113,285`.

- **Kök neden.** `UP` ve token doğrulama, tarayıcı dosyasının varlığı ve Docker erişimi ölçülüyor. Araç proje anahtarı almıyor. Hedefe analiz gönderme, görev ve issue okuma izinlerini deneyemiyor. Hem 401 hem 403 aynı token tavsiyesine dönüşüyor.
- **Senaryo ve etki.** Sınırlı yetkili kurumsal bir kullanıcı geçerli tokenla kurulum kontrolünü geçip özel proje sonuçlarını okuyamayabilir. Sadece analiz yapan kullanıcının da kullanmayacağı araçlar eksikse genel `ready` olumsuz görünebilir. [Sonar Web API belgeleri](https://docs.sonarsource.com/sonarqube-server/2026.1/extension-guide/web-api) yetki ve sürüm farklılıklarını açıklar. Kesin endpoint sözleşmesi hedef sunucunun kendi Web API yardımında teyit edilmeli.
- **Doğrulama.** `tests/test_setup_check.py:52–67` başarılı kimlik örneğini kapsıyor. Aynı yanıtın ardından özel projede sonuç okuma için 403, sonrasında izinli hesap için 200 senaryolarını ekle. Sunucuda yetki değişikliği bu denetimde yapılmadı.
- **Çözüm.** `analysis_ready`, `improvement_ready` ve doğrulanmamış yetkileri ayrı sun. Opsiyonel proje anahtarıyla yan etkisiz okunabilirlik kontrolü yap. Yetkilendirme ve kimlik hatasını ayır. **Alternatif.** İlk gerçek işlemde ayrıntılı kılavuz vermek ek istek gerektirmez, kurulum aşamasında güvence vermez.
- **Regresyon riski düşük–orta.** Henüz oluşturulmamış proje ve sürüme göre desteklenmeyen kontroller yazmayı tetiklememeli. **Karmaşıklık orta.**

## Kaynak kullanımının hesabı

| Boyut | Mevcut davranış ve üst sınır |
|---|---|
| LLM | A deneme, F hedef/deneme, U benzersiz test üretim hedefi ve G üretim denemesi için düzeltme ≤ A×F, üretim ≤ U×G. Varsayılan A=3, F=10, G=3. Aynı 10 hedefte kaba tavan 60, tamamen değişen hedeflerle U≤30 alınırsa gevşek tavan 120. Bunlar tek `improve_project` için yapısal sınırlar. İnceleme, erken bitiş ve aday seçimi gerçek sayıyı azaltabilir. `check_setup` oturum kontrolü ayrıca bir çağrı yapabilir. |
| Testler | n>1 aday ve birleşim hatasında en çok n+2 değerlendirme. Proje ve üretilmiş testler varsa değerlendirme başına iki pytest süreci olabilir. n=10 için bu aşamada 24’e kadar. Başlangıç, bilinen başarısızlık tekrarı, test üretimi ve onay ayrıca sayılır. |
| Sonar | Başlangıç taraması, her uygulama girişiminde tekrar, ceza artınca geri yükleme sonrası bir tarama daha. Üç geri almada 1+2×3=7 tarama mümkün. Onay ayrı çağrıdır. 1.800 s tarayıcı kilidi bekleme ile 1.800 s süreç sınırı farklıdır. 60 s görev bekleme kontrolü istek öncesindedir. 10 s istek veya 2 s uyku kesin bitişi aşabilir. |
| Bellek ve disk | Grafik tüm kaynak/test/dışlanan Python dosyalarını okur. Test kopyasındaki 1 MiB tekil ve 100 MiB toplam sınırlar yalnız ek veri dosyaları içindir. Her çalıştırmada kopya yenilenir. Üretilen tam öneri, çıktı tamponları ve kalıcı yedekler bağımsız tüketim yaratır. SEC-08 ve SEC-10. |
| CPU | `dependency_graph.py:225–245,327–328` modül × kök taraması ve her dosya için modül eşlemesi oluşturuyor. `module_for_path:47–52` doğrusal. `build_file_context` ithal modülleri her aday için yeniden ayrıştırıyor. Çok sayıda küçük dosyada karesel bileşenler oluşabilir. Ölçülmüş üretim darboğazı iddiası yok. |

Puanlama sözleşmesi `max(0, 100 − Σ ağırlık × adet)`, proje için aşağı yuvarlanmış dosya ortalaması ve bütün dosyaların geçmesi. Sıralamada en ağır bilinen etki önce gelir, kullanıcı ağırlığının büyüklüğü önem sırasını değiştirmez. INFO=0 nedeniyle sorun varken 100 mümkündür. Ayrıştırılamayan kaynak proje modunda 100/False görünebilir. Bu sayı SonarQube Quality Gate sonucunu, güvenlik kapsamını, test kapsamını veya bakım maliyetini ölçmez. Geçiş kararında sayısal puan tek başına kullanılmamalı.

## Önerilen sınırlar ve geri dönüş

1. **Kapsam ve kanıt.** Kök, dosya rolleri, içerik özetleri, etkin ayarlar, sürüm ve süre bütçesini tek çalışma kaydında tutun. `ScanResult` eksik sayfayı, eşleşmeyen dosyayı ve görev kimliğini açıkça taşısın. `TestEvidence` gerçek vaka kimliği, sonuç ve yürütme bağını taşısın.
2. **Ortak karar.** İyileştirme ve onay aynı aday denetiminden geçsin. Değişiklik yapılmadı, tekrar denenebilir, reddedildi, insan incelemesi gerekli ve kabul edildi sonuçları nedenleriyle ayrılsın. Dolaylı model çıktısı kullanıcı onayı yerine geçmesin.
3. **Kalıcı işlem.** Öneri → doğrulandı → onay bekliyor veya politika izinli → yedek doğrulandı → yazılıyor → yeniden analiz → tamamlandı / geri alındı / kurtarma gerekiyor. Her kritik geçişte amaçlanan ve gerçekleşen bayt özetlerini tutun. Kilit alınırken bitmemiş işlem kontrolü yapın. Hedefi motor dışı bir yazıcı değiştirdiyse otomatik üzerine yazmayın. Başarılı kaynağın test kaydı hatasını ayrı bildirin.
4. **Uyumluluk.** Yeni alanları sürümleyin. Mevcut araç isimleri ve Python raporundaki eski alanlar korunabilir. Eski istemcide eksik kanıtın başarı sayılmaması için açık hata veya `passed=false` ile uyumlu eşleme gerekli. Eski yedekleri salt okunur önizleme ile içe alın.
5. **Diller.** Bu sınırlar oluştuktan sonra [dil, tarayıcı ve test profillerini](MULTILANGUAGE_DESIGN.md) ayırın. AST tabanlı Python yolunu mevcut sözleşme testleriyle karşılaştırın. Profili kapatmak için çalışma anı seçimi yeterli olmalı. Veri geri dönüşü gerektiren değişiklikler profil denemesinden ayrılmalı.
