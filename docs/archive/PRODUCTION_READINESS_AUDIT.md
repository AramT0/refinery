# Refinery 3.5.0 — Üretime hazırlık denetimi

[Yönetici özeti](EXECUTIVE_SUMMARY.md) · [51 bulgunun dizini](#bulgu-dizini) · [Yayın planı](DEVELOPMENT_ROADMAP.md)

**Karar · Genel kullanıma açık, otomatik kod değiştiren üretim sürümünü erteleyin.** Gerçek pytest ile hiç test çalışmadan değişiklik kabul edildi. Eşzamanlı dış düzenleme ve yarım geri yükleme örneklerinde özgün kullanıcı verisi korunamadı. Hem test hem kurtarma yolu için olumsuz senaryolar geçmeden bu davranışı şirketin güvenilir otomasyon ürünü olarak yayımlamak yüksek risk taşıyor.

16 Aralık 2026 · `main` · `v3.5.0` · `173e0c86b0a579864409c9ab3b074f079e75dc80`. Çalışma başında Git ağacı temizdi. Uygulama, testler, eski dokümanlar, yapılandırma ve CI üzerinde değişiklik yapılmadı. Sekiz rapor depo köküne eklendi.

## Yayın kararını kullanım biçimine göre ayırma

| Kullanım | Bugünkü karar | Kararı değiştirecek asgari kanıt |
|---|---|---|
| Şirket GitHub hesabında kaynak kodu deneysel olarak açmak | Yayın hazırlığı gerekli | REL-01…03, paket içeriği ve geçmiş taraması, sorumlu ekip, açık bilinen sınırlar ve hassas bulguların yayın öncesi güvenlik değerlendirmesi |
| Güvenilir, geçici bir projede Python analizi | Kontrollü pilot mümkün | Hedef sunucu ve kapsam kullanıcıca belli, ayrı analiz anahtarı, sonuç insan tarafından değerlendiriliyor. Mevcut puan tek başına birleştirme koşulu yapılmıyor. |
| Güvenilmeyen üçüncü taraf deposunu analiz etmek | Beklet | İlk kurulum güveni, proje ve aktarım izni, dışlamalar, bağlantı politikası ve gerçek tarama kapsamı doğrulanmalı. |
| Otomatik iyileştirme, onayla yazma ve geri yükleme | Üretimde beklet | Test kimlikleri, onay, veri bütünlüğü, işlem kurtarma ve Sonar karşılaştırma kapıları. `review_all_changes=true` tek başına yeterli olmaz. |
| Tüm SonarQube dilleri ve karma projeler | Destek beyanı yapma | Her profil için gerçek analiz kapsamı, dil ve derleme uyumu, ayrı öneri/yazma kanıtı. [Dil matrisi](MULTILANGUAGE_DESIGN.md). |

Bu kararlar ürün riski önerileridir. Açık kaynak lisansının dağıtımına ilişkin bir yasak veya her ekip için zorunlu bir süreç tanımlamaz. Şirketin GitHub kuruluş adı, kurum politikaları, SonarQube sürümü, hedeflenen müşteri ölçeği ve kabul edilen maliyet belirtilmedi. Öncelik kullanıcı dosyaları, sırlar ve yanlış olumlu sonuçların önlenmesine verildi.

## Kapsam ve inceleme izi

Git envanterindeki **89 dosya** temel alındı. 88 metin dosyasında 13.842 satır var. 65 Python dosyasının tümü derleme kontrolünden geçti. Kaynak ve test ilişkileri AST ile çıkarıldı, çalışma akışları satır düzeyinde incelendi. İkili ikon için PNG başlığı, boyut ve üretici kodu kontrol edildi. Görsel tasarım denetimi yapılmadı.

| Alan | Adet | İnceleme |
|---|---:|---|
| `plugins/refinery/engine` | 27 | 24 Python modülü, 6.550 satırlık motor dizini, `config.json`, `requirements.txt`, `Dockerfile.test`. 61 yerel import kenarı ve çalışma sırasında paylaşılan dosya/servisler. [Mimari](ARCHITECTURE_REVIEW.md) |
| Diğer eklenti içeriği | 8 | Manifest, ikon ve üreticisi, MCP ayarları, iki başlatıcı ve iki Skill. Araç şemaları, güven sınırları, seçim ve onay kuralları. |
| `tests` | 30 | 22 birim modülü, `conftest.py`, altı entegrasyon betiği ve `paths.py`. [Yöntem, sürümler ve vaka sayıları](TEST_GAP_ANALYSIS.md) |
| `examples/shop-project` | 11 | TOML, altı kaynak, dört test dosyası. 14 gerçek test, kontrollü örnek onay ve geri yükleme. Bilerek bırakılmış örnek kod kusurları ürün hatası sayılmadı. |
| Kök ve diğer alanlar | 13 | `.claude-plugin/marketplace.json`, `.github/workflows/tests.yml`, `.gitattributes`, `.gitignore`, `.refinery.json`, `README.md`, `CHANGELOG.md`, `LICENSE`, `compose.yaml`, `pytest.ini`, `requirements-dev.txt`, `docs/DESIGN.md`, `docs/MULTI_LANGUAGE.md`. |

`.refinery.json:1–3` örnek kaynaklarını puan dışında tutuyor. Motorun kendi proje keşfi bu kökte 24 kaynak, 34 test sınıflı dosya ve 6 dışlanan kaynak buldu. `tests/` altında bulunmak entegrasyon yardımcılarını da “test” sınıfına sokuyor. Kendi grafında testsiz modül görünmemesi gerçek yürütme kapsamı anlamına gelmiyor. Gizli `.claude-plugin` altındaki ikon üreticisi Python dosyası olsa da motorun keşfine girmiyor.

Çalışma alanındaki Git dışı eski denetim ve oturum notları geçmiş bağlam olarak kullanıldı. Eski test sayıları veya eski sürümün sonuçları yeni bulgu kanıtı sayılmadı. `.env` içeriği okunmadı. `.venv`, önbellekler, Git'in iç dosyaları ve işletim sistemi ürün kaynak envanterine dahil edilmedi. Kurulu dağıtımların sürümleri ve pysonar yapılandırma sözleşmesi ayrıca kontrol edildi. GitHub organizasyon ayarları, gerçek CI çalışma kayıtları ve uzak sunucular denetlenmedi.

## Kanıt ve önem dereceleri

- **Doğrulandı** belirtilen yerel davranışın görüldüğü anlamına gelir. Deneyde hangi girdinin veya dış sistemin ikame edildiği kaydedildi. Kontrol edilen yarış, olası bir zamanlamayı kanıtlar. Sahada ne sıklıkta yaşandığı bilinmiyor.
- **Statik** uygulanmış karar, eksik kontrol veya sözleşme farkı doğrudan kaynakta görülüyor. **Koşullu** etkide harici ortam, zamanlama, model, ayar veya yetki gereklidir. Bu iki sınıf gerçek bir güvenlik olayı gibi yorumlanmamalı.
- **Critical** için ek varsayım gerektirmeyen, geniş etkili ve ağır zararın güçlü kanıtı arandı. **High** veri kaybı, güven sınırının aşılması, yanlış otomatik karar veya yayın engeli. **Medium** daha sınırlı hatalı sonuç, hizmet kesintisi ya da yönetilebilir işletim riski. **Low** dar uyumsuzluk. **Info** karar gerektirmeyen gözlem. Bu sınıflandırma CVSS veya hata olasılığı hesabı değildir.
- Geliştirme karmaşıklığı düşükse değişiklik genellikle yereldir. Orta birden fazla modül ve sözleşme testini, yüksek süreçler arası koordinasyon, veri taşıma veya özel altyapıyı kapsar. Regresyon riski mevcut kullanıcı davranışının etkilenme olasılığını anlatır.

| Asıl kayıt | High | Medium | Low | Kanıtın türü |
|---|---:|---:|---:|---|
| [TX-01…10](BUG_REPORT.md) | 8 | 2 | 0 | Geçici projeler, gerçek yerel pytest ve kontrollü hata/zamanlama |
| [BUG-01…13](BUG_REPORT.md) | 6 | 7 | 0 | Yerel hata, uç durum ve kabul politikası deneyleri |
| [SEC-01…12](SECURITY_AUDIT.md) | 6 | 6 | 0 | 4 yerel kontrol/veri akışı, 4 statik, 4 koşullu risk. İstismar iddiası yok. |
| [LAN-01…07](MULTILANGUAGE_DESIGN.md) | 1 | 4 | 2 | Yerel AST, derleme, keşif ve test üretim deneyleri |
| [ARC-01…04](ARCHITECTURE_REVIEW.md) | 1 | 3 | 0 | 2 ölçümlü davranış ve 2 statik/ortama bağlı tasarım riski |
| [QA-01…02](TEST_GAP_ANALYSIS.md) | 1 | 1 | 0 | Test kapsamı ve betik sözleşmeleri |
| REL-01…03, bu rapor | 1 | 2 | 0 | Yayın kimliği, bakım ve kullanıcıya verilen taahhütler |
| **Toplam 51** | **24** | **25** | **2** | **Critical 0, Info 0** |

Bunlar farklı karar alanlarına ait kayıtlardır. Örneğin TX-05 bir yanlış kabul davranışıdır. QA-01 bu davranışı yakalamayan doğrulama sürecini kapsar. Toplamı bağımsız hata veya doğrulanmış açık sayısı olarak kullanmayın. Her kimliğin ayrıntısı tek bir raporda yer alır. Yol haritası ve özet aynı kayıtlara gönderme yapar.

## Test sonuçlarının karara etkisi

- Windows 10, CPython 3.12.10, pytest 9.2.0. Geçici dizin izin sorunu giderilmiş koşuda 405 geçti, iki POSIX testi atlandı. İzlemeli tekrarda aynı sonuç alındı. Ek olarak 14 örnek testi geçti. 244 motor fonksiyonu/metodundan 226’sına ana pakette giriş gözlendi. Satır veya dal kapsamı ölçülmedi.
- Yerel MCP el sıkışması, araç listesi ve hata iletimi gerçek süreçte çalıştı. Compose ayar doğrulaması, kurulu pysonar argüman ayrıştırıcısı, sahte CE durumları ve puanlama formülü kontrol edildi. Araştırma amaçlı kurulum veya ağlı test yapılmadı.
- Örnek proje kopyasında gerçek yerel pytest ile inceleme, onay, aynı onayın reddi ve geri yükleme tamamlandı. Aynı motor, parametrik hataların kimliklerini karıştırdı ve sıfır testten sonra yazabildi. Bunlar ayrı deneylerdir.
- Canlı SonarQube, pysonar Java taraması, Docker imaj derleme veya test konteyneri, ücretli Claude, Claude Code insan onayı, Linux/macOS ve gerçek CI başlatılmadı. Dış servis veya kaynak dosyası değiştiren entegrasyon betikleri doğrudan çalıştırılmadı. Çıkış koşulları [test planında](TEST_GAP_ANALYSIS.md) yer alıyor.

## Açık kaynak yayın bulguları

<a id="rel-01"></a>

### REL-01 — Kurulum komutu şirket dağıtımını seçmiyor

**High · Depodaki referans doğrulandı, yanlış dağıtım etkisi şirket adresine bağlı.** `README.md:81–90,180` kurulum ve veri klasörü, `.claude-plugin/marketplace.json:2–11` pazar yeri ve göreli kaynak, `plugins/refinery/.claude-plugin/plugin.json:2–8` sürüm ve yazar.

- **Kök neden ve senaryo.** Kurulum `AramT0/refinery` ve `refinery@aramt0` kullanıyor. Proje farklı şirket hesabına yayınlandığında bu komut mevcut kaynağı seçebilir veya çalışmayabilir. Şirketin bu kimlikleri kontrol edip etmediği bilinmiyor. [Claude Code kurulum belgeleri](https://code.claude.com/docs/en/plugins/install) GitHub konumu ve pazar yeri adının nasıl seçildiğini açıklar.
- **Etki.** Kurumun desteklediği sürüm, güvenlik güncellemeleri ve kullanıcıya kurulan kaynak ayrışabilir.
- **Öneri.** Gerçek kuruluş adresini sürüm sorumlusu teyit etsin. README, pazar yeri adı, destek adresi, eklenti sürümü ve geçiş belgelerini aynı yayın testine bağlayın. Yazarın adı ile dağıtım sahibini ayrı yönetin.
- **Alternatif.** Mevcut pazar yeri adını koruyup GitHub kaynağını kurumsal adrese taşımak veri yolu değişimini azaltabilir. Eski kurulumların güncelleme kaynağı ayrıca doğrulanmalı.
- **Regresyon riski yüksek.** Yeni kimlik, kurulum önbelleğini, eklenti verisini ve bekleyen önerilere erişimi etkileyebilir. **Doğrulama.** Temiz profilde kurulum, eski sürümden geçiş, güncelleme, kaldırma ve bekleyen veri senaryolarında seçilen commit, sekiz araç ve iki Skill doğrulanmalı. **Karmaşıklık orta.**

<a id="rel-02"></a>

### REL-02 — Paket bildirimi ve güvenlik bildirim süreci henüz kanıtlanamıyor

**Medium · Statik yayın açığı.** `LICENSE:1–21`, `.claude-plugin/marketplace.json:8–12`, `plugins/refinery/.claude-plugin/plugin.json:2–9`, `README.md:307–327,369–371`, `.github/workflows/tests.yml:1–33`.

- **Kök neden.** MIT metni kökte ve mevcut telif adı AramT0. Pazar yeri kaynağı `./plugins/refinery`, burada bağımsız bir LICENSE/NOTICE bulunmuyor. [Pazar yeri dağıtımı](https://code.claude.com/docs/en/plugins/create-marketplace) kullanıcılara önbellekte bir kopya sağlar. Dağıtılan son kopya incelenmedi. Depoda güvenlik ihbarı, katkı kılavuzu, sürdürücü/inceleme sahipliği ve destek süresi belgeleri yok. Kuruluş çapındaki varsayılanlar bilinmiyor.
- **Senaryo ve etki.** Yalnız eklenti alt klasörü dağıtıldığında telif ve izin metni kullanıcıya ulaşmayabilir. Hassas hata bildiriminin halka açık yapılması veya sahipsiz kalması mümkündür. Mevcut yazar adından hak sahipliği ihlali çıkarılamaz.
- **Öneri.** Paket içeriğinin [MIT bildirimini](https://opensource.org/license/mit) taşıdığını ve şirketin dağıtım yetkisini doğrulayın. Mevcut bildirimi gerekçesiz silmeyin. Doğrudan ve dolaylı bileşenler için sürüm, kaynak, lisans ve dağıtım biçimi dökümü alın. `SECURITY.md` içinde özel kanal ve desteklenen sürümleri belirtin. [GitHub güvenlik politikası](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/add-security-policy) ve [katkı rehberi](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions) uygulanabilir örneklerdir.
- **Alternatif.** [Kuruluşun ortak GitHub dosyaları](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-dot-github-directories-and-repositories) bakım işini azaltır. Projeye özgü destek sürümleri ve paket bildirimleri ayrıca kalır.
- **Regresyon riski düşük.** Paketleme değişikliğinde içerik listesini karşılaştırın. **Doğrulama.** Temiz kurulum çıktısında telif/izin metni, üçüncü taraf dökümü, ihbar kanalının görünürlüğü ve sorumlu ekibin erişimi teyit edilmeli. **Karmaşıklık orta.**

<a id="rel-03"></a>

### REL-03 — Kullanıcıya gösterilen işlem ve başarı kapsamı belirsiz

**Medium · Yerel davranış ve metin farkı doğrulandı.** `README.md:6–8,25–30,42,128–143,249–269`, `plugins/refinery/skills/improve/SKILL.md:100,123–145,242–247,269–276`, `mcp_server.py:182–218,299–317,348–367`, `improvement.py:770–775,821–836`, `config.py:67–93`.

- **Neden.** Kaynağı değiştirmemek ve hiç dosya oluşturmamak aynı sütunda anlatılıyor. Tek dosyada `passed` hedefe, proje puanı bütüne ait. `already_passed` metni her dosyanın geçtiğini söylemeyi istiyor. Test üretimi dosya başına üç kez denenebilir. Bir projeyi geri almak her zaman oluşturulmuş testleri kaldırmaz.
- **Senaryo ve etki.** Sadece listeleme yapan kullanıcı .refinery klasörü görür. İyileştirme hedefi geçse bile başka dosya başarısızken kullanıcıya bütün projenin geçtiği söylenebilir. Daha önce yapılmış yazma ya da ek maliyet görünmez kalabilir.
- **Doğrulama.** Gerçek stdio ile boş kökte `list_backups`, `.refinery/.gitignore` ve `backups/` oluşturdu. Sentetik `a.py=100, z.py=80` ve `only=["a.py"]` için gerçek iş akışı `already_passed, passed=True, final_project_score=90` döndürdü. z satırı başarısızdı. İstemcinin son metni gerçek Claude ile gözlenmedi.
- **Öneri.** Belge ve Skill metninde hedef, proje, yazma, yedek ve servis etkilerini ayrı yazın. Nihai sonuçta hedef ve proje geçişi ile bu çağrının gerçekten uyguladığı değişiklikleri ayırın. Kısmi sonuç örnekleri, test üretimi üst sınırı ve geri almanın kapsamını ekleyin.
- **Alternatif.** Yalnız belge ve Skill düzeltmesi daha az risklidir. Üçüncü taraf MCP tüketicileri aynı alanı yanlış yorumlayabilir.
- **Regresyon riski düşük–orta.** Eski istemciler için ek alanlar geriye uyumlu olmalı. **Karmaşıklık düşük–orta.**

## Yayın öncesi kanıt dosyası

| Kontrol | Gözlenen | Eksik kanıt ve sahip |
|---|---|---|
| Kaynak sürümü | `v3.5.0` etiketi, HEAD, eklenti 3.5.0 ve değişiklik kaydı tutarlı. Unix başlatıcısı Git'te 100755, `.gitattributes:2–4` kabuk satır sonlarını seçiyor. | Yayın ekibi temiz checkout'tan paket içeriğini ve kurulu sürümü karşılaştırmalı. |
| Hassas veri | Yerel `.env` yok sayılıyor, izlenmiyor. HEAD geçmişinde 111 commit var. Yerel tüm referanslardan erişilen 556 Git blob'unda özel anahtar başlığı ve seçili Sonar, GitHub, Anthropic, AWS belirteç biçimleriyle dar tarama 0 eşleşme verdi. | Eşleşme yokluğu sır bulunmadığını kanıtlamaz. Commit metni, LFS, uzak dallar, CI logları, paketler, özel biçimler ve yüksek entropili değerler için yayın öncesi ayrı güvenlik kontrolü yapılmalı. |
| Lisans ve bağımlılık | Kurulu dağıtım metadata'sında mcp ve pytest MIT, requests Apache-2.0, pysonar LGPL-3.0-only olarak bildiriliyor. Depo bu paketleri sürümle istiyor. | Bunlar bağımlılık metadata değerleri. Dağıtılan bileşen, imaj, dolaylı paket ve lisans yükümlülükleri dağıtım şekline göre ayrıca değerlendirilmeli. Hukuki uygunluk görüşü verilmedi. |
| CI/CD | Push ve PR birim matrisi var. Takip edilen dosyalarda sürüm üretimi, teslimat, SBOM, imza veya son kullanıcı paket testi işi yok. | Başka sistemde varsa kayıtları ilişkilendirin. Yoksa önce tekrarlanabilir paket ve temiz kurulum testi ekleyin. Otomatik yayın şart değildir. |
| İşletim | Compose loopback port, PostgreSQL healthcheck ve kalıcı veri hacimleri sağlıyor. README H2 denemesini kalıcı kurulumdan ayırıyor. | Platform ekibi hedef sürümleri, kaynak önkoşullarını, veritabanı geri dönüş provasını, tarayıcı/kurumsal CA uyumunu ve yükseltme adımlarını pilotta kaydetmeli. |
| Destek ve olay | Hata tanıları ve yerel raporlar bulunuyor. | Güvenlik ve bakım ekibi hassas loglardan arındırılmış hata örneği, özel ihbar, acil sürüm geri çekme ve kullanıcı kurtarma sürecini prova etmeli. |

## Yakın vadede düşük riskli kullanım

Güvenilen ve atılabilir ayrı bir kopya, doğrulanmış Sonar hedefi ve CI'dan bağımsız proje anahtarı seçin. İnceleme zorunluluğunu açmak, bilinen hataların kabulünü kapatmak ve güvenilir hazır imaj varsa proje bağımlılıklarının otomatik kurulumunu devre dışı bırakmak riski azaltır. Bu ayarlar depoya uygulanmadı. Bağımlılık kurulumunu kapatmak eksik temel imajın oluşturulmasını engellemez. `exclude` verinin sandbox'a girmesini engellemez. Onay ekranı, yedek ve testlerin varlığı tek başına güvence vermez.

**Sonraki karar** için [geliştirme yol haritasındaki](DEVELOPMENT_ROADMAP.md) geçiş deneylerini ve [yönetici özetindeki](EXECUTIVE_SUMMARY.md) yayına çıkma koşullarını kullanın.

## Bulgu dizini

Kimlikten ilgili kanıt ve çözüm kaydına gidilebilir. “Yerel doğrulama” kapsamı ilgili deneyle sınırlıdır. “Koşullu” risklerde önkoşul ve sınanmayan etki ayrıca açıklanmıştır. “Statik” kayıtlarda kaynak ve yapılandırma kanıtı kullanılmıştır. Her grupta önce kullanıcı verisi ve otomatik karar akışları yer alır.

### High

| Kayıt | Kanıt | Konu |
|---|---|---|
| [TX-01](BUG_REPORT.md#tx-01) | Yerel doğrulama | İki işlem aynı proje kilidini alabiliyor |
| [TX-02](BUG_REPORT.md#tx-02) | Yerel doğrulama | Son kontrolden sonra gelen kullanıcı düzenlemesi kaybolabiliyor |
| [TX-03](BUG_REPORT.md#tx-03) | Yerel doğrulama | Bozuk yedek doğrulanmadan çalışma ağacına yazılıyor |
| [TX-04](BUG_REPORT.md#tx-04) | Yerel doğrulama | İsteğe bağlı test kaydı hata verdiğinde uygulanan öneri yeniden kullanılabiliyor |
| [TX-05](BUG_REPORT.md#tx-05) | Yerel doğrulama | Sıfır test çalışmasına rağmen değişiklik otomatik yazılabiliyor |
| [TX-06](BUG_REPORT.md#tx-06) | Yerel doğrulama | Parametreli testlerde yeni hata bilinen hatayla karışabiliyor |
| [TX-09](BUG_REPORT.md#tx-09) | Yerel doğrulama | Üretilen testler, aynı klasördeki mevcut proje testlerini gizliyor |
| [TX-10](BUG_REPORT.md#tx-10) | Yerel doğrulama | Kesinti, çok dosyalı değişikliği yarım bırakabiliyor |
| [BUG-01](BUG_REPORT.md#bug-01) | Yerel doğrulama | Eksik issue sayfaları geçerli tam sonuç sayılıyor |
| [BUG-02](BUG_REPORT.md#bug-02) | Yerel doğrulama | Tek dosya analizi hatalı kaynağa geçer puan verebiliyor |
| [BUG-03](BUG_REPORT.md#bug-03) | Yerel doğrulama | Aynı SonarQube anahtarında görev ve sonuçlar karışabiliyor |
| [BUG-04](BUG_REPORT.md#bug-04) | Politika deneyi | Toplam ceza düşerken proje puanı düşebiliyor |
| [BUG-05](BUG_REPORT.md#bug-05) | Yerel doğrulama | Tek dosya analizinde dışlama ayarı atlanıyor |
| [BUG-06](BUG_REPORT.md#bug-06) | Yerel doğrulama | Tek bir S125 kaydı bütün yorum korumasını kaldırıyor |
| [SEC-01](SECURITY_AUDIT.md#sec-01) | Koşullu | Kurulum sırasında çalışma dizini Python modül seçimini etkileyebilir |
| [SEC-02](SECURITY_AUDIT.md#sec-02) | Yerel doğrulama | MCP proje yetkisi ve insan onayı istemci davranışına bağlı |
| [SEC-03](SECURITY_AUDIT.md#sec-03) | Koşullu | Güvenilmeyen metin LLM tarafından kalıcı değişikliğe dönüştürülebilir |
| [SEC-04](SECURITY_AUDIT.md#sec-04) | Yerel doğrulama | Hata ve test metni günlükler ile model isteklerine süzülmeden taşınıyor |
| [SEC-05](SECURITY_AUDIT.md#sec-05) | Koşullu | Ağ erişimli bağımlılık kurulumu ve imaj önbelleği güvene dayanıyor |
| [SEC-06](SECURITY_AUDIT.md#sec-06) | Statik | Proje içindeki yedeğin motor tarafından oluşturulduğu doğrulanmıyor |
| [LAN-01](MULTILANGUAGE_DESIGN.md#lan-01) | Yerel doğrulama | Kullanılan metodu silmek veya asenkron çağrıyı senkrona çevirmek API kontrolünden geçiyor |
| [ARC-01](ARCHITECTURE_REVIEW.md#arc-01) | Yerel + koşullu | Sayfaları tam bir rapor da analiz kapsamını kanıtlamıyor |
| [QA-01](TEST_GAP_ANALYSIS.md#qa-01) | Ölçüm + statik | CI gerçek araç sınırlarını ve disk sonucunu birlikte test etmiyor |
| [REL-01](#rel-01) | Statik + koşullu | Kurulum komutu şirket dağıtımını seçmiyor |

### Medium

| Kayıt | Kanıt | Konu |
|---|---|---|
| [TX-07](BUG_REPORT.md#tx-07) | Yerel doğrulama | Geri alma, önceden bulunmayan dosyaları koruyor |
| [TX-08](BUG_REPORT.md#tx-08) | Yerel doğrulama | Test üretimi başarısız olunca sıradaki uygun dosyalar atlanıyor |
| [BUG-07](BUG_REPORT.md#bug-07) | Yerel doğrulama | Çelişkili veya kısmen bozuk edit yanıtı kısmen uygulanabiliyor |
| [BUG-08](BUG_REPORT.md#bug-08) | Yerel doğrulama | pytest başlangıç hatası tüm aday grubunu durduruyor |
| [BUG-09](BUG_REPORT.md#bug-09) | Yerel doğrulama | Okunamayan komşu dosya tek hedefli iyileştirmeyi de durduruyor |
| [BUG-10](BUG_REPORT.md#bug-10) | Yerel doğrulama | Geçerli dosya listesi tarayıcı komutuna sığmayabiliyor |
| [BUG-11](BUG_REPORT.md#bug-11) | Yerel doğrulama | Yapılandırma katmanları farklı kurallar uyguluyor |
| [BUG-12](BUG_REPORT.md#bug-12) | Yerel doğrulama | Bozuk kurulum hazır sanılıyor |
| [BUG-13](BUG_REPORT.md#bug-13) | Yerel doğrulama | Docker temizleme hatası asıl sonucu gölgeleyebiliyor |
| [SEC-07](SECURITY_AUDIT.md#sec-07) | Yerel doğrulama | Uzak SonarQube için düz HTTP kabul ediliyor |
| [SEC-08](SECURITY_AUDIT.md#sec-08) | Yerel doğrulama | Bekleyen öneriler ve yerel kopyalar için saklama sınırı yok |
| [SEC-09](SECURITY_AUDIT.md#sec-09) | Statik | Kurulum ve CI girdileri yeniden üretilebilir biçimde sabitlenmemiş |
| [SEC-10](SECURITY_AUDIT.md#sec-10) | Koşullu | Konteynerin bellek kotası ana süreçte biriken çıktıyı sınırlamıyor |
| [SEC-11](SECURITY_AUDIT.md#sec-11) | Statik | Ayar dosyası ve veri alt dizinlerinde bağlantı kontrolleri tutarsız |
| [SEC-12](SECURITY_AUDIT.md#sec-12) | Statik | SonarQube erişim belirteci ilgisiz yerel alt süreçlere miras kalıyor |
| [LAN-02](MULTILANGUAGE_DESIGN.md#lan-02) | Yerel doğrulama | Yerel import takma adları başka fonksiyonların kullanımlarını değiştiriyor |
| [LAN-03](MULTILANGUAGE_DESIGN.md#lan-03) | Yerel doğrulama | Sözdizimi doğrulayıcısı derlenemeyen Python adayını kabul ediyor |
| [LAN-04](MULTILANGUAGE_DESIGN.md#lan-04) | Yerel doğrulama | İç içe projede test üretimi geçerli import adını reddedebiliyor |
| [LAN-05](MULTILANGUAGE_DESIGN.md#lan-05) | Yerel doğrulama | Uzun import zinciri döngü aramasını durduruyor |
| [ARC-02](ARCHITECTURE_REVIEW.md#arc-02) | Statik | Adayın dayandığı proje sürümü ve onay kapsamı eksik |
| [ARC-03](ARCHITECTURE_REVIEW.md#arc-03) | Ölçüm + koşullu | Çalışma başına toplam maliyet ve süre bütçesi yok |
| [ARC-04](ARCHITECTURE_REVIEW.md#arc-04) | Statik | Kurulum kontrolü gerçek analiz yetkisini ölçmüyor |
| [QA-02](TEST_GAP_ANALYSIS.md#qa-02) | Statik | Manuel entegrasyon betiklerinin beklentileri birbirini tutmuyor |
| [REL-02](#rel-02) | Statik | Paket bildirimi ve güvenlik bildirim süreci henüz kanıtlanamıyor |
| [REL-03](#rel-03) | Yerel + statik | Kullanıcıya gösterilen işlem ve başarı kapsamı belirsiz |

### Low

| Kayıt | Kanıt | Konu |
|---|---|---|
| [LAN-06](MULTILANGUAGE_DESIGN.md#lan-06) | Yerel doğrulama | Hatalı pytest ayar tipi proje keşfini sonlandırıyor |
| [LAN-07](MULTILANGUAGE_DESIGN.md#lan-07) | Yerel doğrulama | Tek dosya ve proje yolları aynı Python uzantısını farklı yorumluyor |
