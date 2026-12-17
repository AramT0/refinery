# Refinery 3.5.0 | Rakipler ve pazar konumu

16 Aralık 2026 · İncelenen sürüm 173e0c8 · Ürün ve mühendislik değerlendirmesi

## Karar

**Python için sınırlı bir açık kaynak pilotuna yatırım yapardım. Tüm dillere yayılma ve bağımsız ücretli ürün yatırımı için henüz yeterli kanıt yok.** En ciddi rakip bizzat Sonar. Bir müşterinin aynı sonucu almak için ikinci bir araç kurması ancak inceleme süresi, maliyet veya denetim kalitesinde ölçülebilir bir kazançla savunulabilir.

Tam eşleşme için şu koşulları birlikte aradım.

1. SonarQube bulgularının doğrudan alınması, Python projesinde bağımlılık bağlamıyla yerel düzeltme.
2. Projenin mevcut testlerinin başlangıçta, aday üzerinde ve birlikte uygulanacak değişiklikler üzerinde yalıtılmış biçimde çalıştırılması.
3. Test eksiğinde başlangıç kodunda sınanan test üretimi ve kanıtın kaynağına göre zorunlu inceleme.
4. Tekrar Sonar analizi, çok dosyalı değişiklik kabulü, yerel yedek ve geri yükleme.
5. Claude Code üzerinden erişilen hazır bir geliştirici iş akışı.

İncelenen belgelerde beşini aynı pakette doğrulayamadım. Ölçütler Refinery’nin tasarımına özgü. Müşteri açısından sonuca ulaşan alternatifler çok daha fazla. Örneğin korumalı bir dal ve PR üzerinden reddetme, yerel geri yüklemeye olan ihtiyacı ortadan kaldırabilir. Yukarıdaki liste [Refinery'nin tasarımını](README.md) tarif ediyor. [Önceki denetim](EXECUTIVE_SUMMARY.md) bu kontrollerin bazı koşullarda başarısız olduğunu gösterdi.

### Yöntem ve sınırlar

GitHub depolarında SonarQube otomatik düzeltme, Claude becerileri, test, yeniden tarama ve geri alma akışlarını, üretici belgelerinde teslim modeli ve lisansları, akademik çalışmalarda doğrulama yöntemini araştırdım. Satıcı anlatımları özellik beyanıdır. Rakipleri kurup aynı veri kümesinde çalıştırmadım. Genel erişime kapalı kurumsal çözümler ve belgelenmeyen davranışlar bilinmiyor. Kamuya açık kaynak kodu ile açık kaynak lisansını ayrı tuttum. Karşılaştırma pazar payı, satış tahmini veya performans sıralaması içermiyor.

## En yakın seçenekler

| Seçenek | Girdiden çıktıya akış | Kabulü belirleyen kanıt | Refinery açısından sonuç |
|---|---|---|---|
| [Refinery 3.5](README.md) | Yerel Python dosyası veya proje → Claude → çalışma ağacı | pytest, yapısal kontroller, toplu ceza, koşullu onay ve geri yükleme | PR açılmadan önce kullanılabilir. Hedef bulgunun kapandığına ve her ilgili testin çalıştığına dair güvence eksik. |
| [SonarQube Remediation Agent](https://www.sonarsource.com/products/sonarqube/remediation-agent/) | Birikmiş veya yeni Sonar bulguları → yalıtılmış düzeltme → PR | Hedef bulgunun kalkması ve yeni bulgu kontrolü için yeniden analiz | İşlevsel açıdan en yakın ticari ürün. Aynı analiz platformunda dağıtım ve hedef bazlı kabul avantajı var. |
| [Remediation Agent + Gitar](https://www.sonarsource.com/blog/how-we-cleared-our-backlog-with-sonarqube-remediation-agent/) | Aynı tip bulgular gruplandırılıyor, PR güncelleniyor, bağımsız ajan inceliyor | Zorunlu CI ve testler, tekrar deneme, risk düzeyine bağlı insan kararı | Güçlü CI kullanan ekiplerde en ciddi ikame. Sonar’ın kendi yapılandırması, tüm müşterilerde varsayılan davranış olduğu varsayılamaz. |
| [CodeCureAgent](https://github.com/sola-st/CodeCureAgent) | Java Sonar uyarısı → doğru/yanlış alarm sınıflama → ajanla onarım | Derleme, hedef uyarının kalkması, yeni uyarı kontrolü, test paketi | Teknik yönteme en yakın araştırma örneği. Docker görüntüsü sunması, her aday için ağsız test izolasyonunu kanıtlamıyor. |
| [sonarqube-ai-agent](https://github.com/baekchangjoon/sonarqube-ai-agent) | Tarama → ayrı değerlendirme ve düzeltme modelleri → rapor, commit veya PR | Yeniden derleme ve tarama, sunucuda ilgili issue anahtarının açık olmaması | Model seçimi, yanlış alarm kıyaslaması, rol bazlı token ve maliyet kaydı güçlü. Refinery'nin test kaynağına göre onay akışını doğrulayamadım. |
| [Pixee](https://docs.pixee.ai/integrations/scanners/sonarqube/) | SonarQube/SonarCloud → güvenlik bulgusu değerlendirme → kurallı dönüşüm veya AI → PR | [Ayrı değerlendirme ve ekip incelemesi](https://docs.pixee.ai/platform/architecture/) | Güvenlik öncelikli alıcılarda güçlü. Python ve Java için hazır dönüşümler, çoklu dil, öncelik ve PR hacmi yönetimi sunuyor. |
| [Mobb](https://docs.mobb.ai/mobb-user-docs) | SonarQube dahil farklı SAST raporları → güvenlik düzeltmesi → geliştirici incelemesi | [Tarayıcı girdisi ve düzeltme motoru](https://docs.mobb.ai/mobb-user-docs/getting-started/mobb-technical-brief) | Birden fazla güvenlik aracı kullanan kuruluşta avantajlı. Genel bakım borcu ile güvenlik düzeltmesinin satın alma gerekçeleri farklı. |

### Sonar’ın ürünleri nasıl ayrışıyor?

- [AI CodeFix](https://docs.sonarsource.com/sonarqube-cloud/managing-your-projects/administering-your-projects/ai-features/enable-ai-codefix) seçili kurallarda öneri sağlar. Sadece bununla karşılaştırmak Refinery’nin avantajını abartır.
- [Resmî eklenti](https://github.com/SonarSource/sonarqube-agent-plugins) Claude Code dahil birden çok istemciye ulaşır. [Tekil düzeltme becerisi](https://github.com/SonarSource/sonarqube-agent-plugins/blob/master/skills/sonar-fix-issue/SKILL.md) minimal düzenleme sonrası analizi sonraki adım olarak önerir. [Otomatik Claude akışı](https://www.sonarsource.com/blog/claude-code-sonarqube-mcp-building-an-autonomous-code-review-workflow/) ayrıca kurulabilir. Eklenti SSAL-1.0 beyan ediyor. [Community Build MCP desteği](https://docs.sonarsource.com/sonarqube-community-build/extension-guide/sonarqube-mcp-server) nedeniyle sadece MCP veya Community uyumu kalıcı üstünlük sağlamaz.
- [1 Ekim tarihli Server açıklaması](https://www.sonarsource.com/blog/sonarqube-remediation-agent-is-now-available-on-sonarqube-server/) Enterprise ve Data Center üzerinde kurum altyapısını, model uç noktası seçimini ve öneri bazlı ücretlendirmeyi tarif ediyor. PR öncesi doğrulamanın proje testlerini çalıştırmadığını açıkça söylüyor. [23 Kasım tarihli uygulama örneğinde](https://www.sonarsource.com/blog/how-we-cleared-our-backlog-with-sonarqube-remediation-agent/) ise PR açıldıktan sonra CI testleri izleniyor. İki aşama birlikte değerlendirilmeli. Aynı örnekte üç depoda iki haftada 2.447 bulgu giderildiği bildiriliyor. Bu satıcı içi sonuç, genel başarı oranı veya bağımsız kıyas değil.
- [Ürün sayfasındaki](https://www.sonarsource.com/products/sonarqube/remediation-agent/) dil tablosu ile SSS farklı kapsam veriyor. Python, Java, JavaScript ve TypeScript ortak. C# için Server duyurusu da var. PHP için hedef sürüm ve plan doğrulanmalı. Analiz edilen dil sayısını otomatik düzeltme sayısı gibi kullanmadım.

### En önemli teknik emsal

[CodeCureAgent çalışması](https://arxiv.org/abs/2509.11787) 106 Java projesinde 291 kurala yayılan 1.000 uyarıda otomatik kontrolleri geçen makul çözüm oranını %96,8 olarak raporluyor. Elle incelenen 291 vakada doğruluk %86,3. Paydalar farklı, bu değerleri çıkararak regresyon oranı hesaplamak hatalı olur. Sonuçlar Python'a aktarılamaz. Refinery için ders, makine kabulü ile bağımsız doğruluğun ayrı ölçülmesidir. Hem bu araştırmanın hem de sonarqube-ai-agent’ın depo erişimi açık olsa da yeniden kullanım lisansını doğrulayamadım.

## Açık kaynak rakipler ve kurulabilir alternatifler

| Proje | Lisans ve kapsam | Ne zaman tercih edilir? |
|---|---|---|
| [afonsoft/skills](https://github.com/afonsoft/skills) | MIT. sonarqube-autofix becerisi teknik borç ve kod kokularını hedefliyor. | Ek bir motor işletmeden mevcut ajanına talimat eklemek isteyen ekip. Ayrı bir test ve kabul motoruna eşdeğerliği belgelenmedi. |
| [Sonar AI Fix Plugin](https://github.com/fuyong859050943/sonar-ai-fix-plugin) | MIT. Community Edition için sunucu tarafında düzeltme önerisi. | Kullanıcı öneriyi Sonar arayüzünde görmek istiyorsa. Kurulu Sonar sürümüyle uyum kontrol edilmeli. |
| [Sorald](https://github.com/ASSERT-KTH/sorald) | MIT. SonarJava uyarılarını kurala özel dönüşümlerle gideriyor. | Tekrarlanan destekli Java kurallarında model maliyeti ve çıktı değişkenliği istemeyen ekip. Python için doğrudan alternatif değil. |
| [Ruff](https://github.com/astral-sh/ruff) | MIT. Python için [güvenli ve riskli düzeltme ayrımı](https://docs.astral.sh/ruff/faq/). | Basit Python temizliğinde ilk kıyas. Aynı sonuç tek komutla elde edilebiliyorsa model ve Docker yükünü gerekçelendirmek güç. Kural eşleşmesi ayrıca doğrulanmalı. |
| [Aider](https://github.com/Aider-AI/aider) | Apache-2.0. Kod düzenleme, otomatik lint, test ve Git akışı. | Tarama komutunu ve CI politikasını kendisi bağlayabilen ekip. Hazır Sonar bulgu takibi ve üretilen test politikası ayrıca tasarlanmalı. |
| [OpenHands SDK](https://github.com/OpenHands/software-agent-sdk) | MIT. Özel ajan geliştirme altyapısı. | Kendi denetim akışını geliştirecek platform ekibi. İlk geliştirme, bakım ve kabul mantığı müşteriye kalır. |
| [Codemodder Python](https://github.com/pixee/codemodder-python) | AGPL-3.0. Python dönüşümleri için çerçeve. | Belirli güvenlik kurallarında tekrar kullanılacak dönüşüm isteyen ekip. Pixee hizmetinden ayrı değerlendirilmeli. |
| [OpenRewrite](https://github.com/openrewrite/rewrite) ve Moderne | Çekirdek Apache-2.0. [Common Static Analysis](https://docs.openrewrite.org/recipes/staticanalysis/commonstaticanalysis) tarifi Moderne Source Available lisanslı. | Özellikle Java'da çok depoya aynı dönüşümü yaymak isteyen ekip. Çekirdek lisansı her tarife ve dil ayrıştırıcısına taşınamaz. |

**Yakın topluluk örnekleri.** [sonar-fix](https://github.com/jon-lipsky-sonarsource/sonar-fix) GitHub Actions üzerinden kuruluş genelinde birden çok ajana iş dağıtıyor. [kit-antigravity-skills](https://github.com/CodeGuerrA/kit-antigravity-skills) açık bulguları çekme, düzeltme, Sonar’da doğrulama ve başarısızlıkta geri adım tarif ediyor. Bu iki örnekte açık kaynak lisansını doğrulayamadım. [Ratchet](https://github.com/kcemate/ratchet) MIT çekirdek sunuyor, puan ve testlere göre değişikliği tutma özelliğini Pro olarak listeliyor. Sonar tabanlı olduğu doğrulanmadı. Bu örnekler puanlama, tekrar deneme ve geri almanın tek başına ayırt edici olmadığını gösteriyor.

## Aynı bütçeye aday diğer ürünler

| Ürün | Çakışma ve sınır |
|---|---|
| [GitHub Agentic Autofix](https://docs.github.com/en/code-security/how-tos/manage-security-alerts/manage-code-scanning/resolve-alerts) | GitHub'a iletilmiş üçüncü taraf code scanning uyarıları da atanabiliyor. [Yerleşik doğrulama](https://docs.github.com/en/code-security/tutorials/manage-security-alerts/reviewing-agentic-autofix-pull-requests) standart CodeQL sorgularıyla sınırlı. Üçüncü taraf bulgusunu aynı araçta kapandığı yönünde doğrulamıyor. Sonar'a yeniden bakmak burada anlamlı. |
| [Semgrep Autofix](https://semgrep.dev/products/product-updates/accelerate-remediation-with-semgrep-autofix/) | Güvenlik ağırlıklı bulgularda bağlama göre öneri ve değişikliğin olası etkileri. Semgrep'e yatırım yapmış ekiplerin alternatif iş akışı. |
| [CodeScene ACE](https://codescene.com/contact-us-about-codescene-ace) | Kod sağlığı ve sık değişen sorunlu alanları birleştirerek refactoring önceliği belirliyor. Refinery’nin dosya cezası iş etkisini doğrudan ölçmüyor. |
| [Codeflash](https://github.com/codeflash-ai/codeflash) | Python'da birden çok adayın doğruluğunu ve performansını ölçüp PR hazırlıyor. Hedef performans. Testle aday seçimi için teknik kıyas. |
| [Gitar](https://www.sonarsource.com/products/gitar/) | Kırılan CI işlerini ve kararsız testleri ayırıp düzeltmeyi yineliyor. CI merkezli ekip için güçlü. [Örnek entegrasyon](https://github.com/sonar-samples/blueprint-gitar-ci-fix) Gitar ve Sonar kontrollerinin ayrı çalışabildiğini gösteriyor. |

## Rekabet avantajının dayanıklılığı

| İddia | Bugünkü değerlendirme | Ürünün kanıtlaması gereken |
|---|---|---|
| Mevcut test ile modelin kendi yazdığı testin ayrılması | En ilginç ürün kararı. Başlangıç kodunda geçen yeni test yanlış davranışı da sabitleyebilir. | Test kimliği, kaynağı, gerçekten çalışması ve değiştirilen davranışla ilişkisi gösterilmeli. Eksik kanıt otomatik yazmayı engellemeli. |
| PR öncesi yerel çalışma | Merkezi ajan kurma hakkı olmayan ama yerel araç yetkisi bulunan geliştiricide değerli. | İlk başarılı düzeltmeye kadar süre, CI bekleme süresi kazancı, kurulum başarısızlığı ölçülmeli. |
| Birlikte test, yedek ve geri alma | Çok dosyalı değişikliklerde faydalı. PR tabanlı rakipler ana dalı koruyarak aynı kullanıcı kaygısını azaltıyor. | Kesinti, eşzamanlı kullanıcı düzenlemesi ve bozuk yedek vakalarında güvenli davranış gösterilmeli. |
| Sonar ile tekrar doğrulama | Güçlü rakipler belirli uyarının kaybolmasını kontrol ediyor. Toplam puan tek başına daha zayıf. | Aynı proje ve sürümde hedef kuralın kapandığı, yeni sorun çıkmadığı ve taramanın tam olduğu gösterilmeli. |
| Maliyet ve veri kontrolü | Kullanıcı kendi Claude kullanımını ödüyor. Yerel Docker testleri model çağrılarını çevrimdışı yapmıyor. | Model, tarama, imaj, test ve insan süresi dahil kabul edilen doğru düzeltme maliyeti yayımlanmalı. |
| Tüm dillere genişleme | Henüz plan. Rakiplerin analiz kapsamı ile onarım kapsamı farklı. | Her dil için keşif, derleme, test ve güvenli düzenleme kabiliyeti ayrı duyurulmalı. |

[Hata raporundaki](BUG_REPORT.md) TX-05/06 test kabulünü, TX-01/02/03/10 yerel kurtarmayı, BUG-01…05 tarama ve puan kararlarını etkiliyor. Örneğin sıfır testle değişiklik yazılabildi ve başka bir örnekte proje puanı 50’den 30’a düştüğü halde değişiklik tutuldu. [Güvenlik incelemesi](SECURITY_AUDIT.md) bağımlılık kurulumu, model girdileri ve onayın ayrı güven sınırları olduğunu açıklıyor. Bunlar düzeltilmeden güvenilir otomasyon iddiası pazarlamada kullanılmamalı. Düzeltildiklerinde de rakiplere üstünlük ölçülmüş olmayacak.

## Pazar ve ekonomi

**İlk hedef kitle** halihazırda Python, pytest, SonarQube Community Build, Docker ve Claude Code kullanan, bakım borcu birikmiş ve düzeltmeyi PR açmadan gözden geçirmek isteyen ekipler. Bu koşulların kesişimi dar. Mevcut araçların sayısı nedeniyle sıfırdan başlayan küçük projelerde kurulum maliyeti çok yüksek kalabilir. Testi bulunmayan projelerde inceleme ihtiyacı da yüksektir.

**Düşük öncelikli segmentler** güçlü Sonar Enterprise otomasyonu olan kurumlar, çok tarayıcılı AppSec ekipleri, yalnızca lint temizliği yapanlar, veri çıkışını tümüyle yasaklayan kuruluşlar ve farklı derleme zincirlerine sahip büyük monorepolar. Bu segmentlerde sırasıyla yerleşik ürün, Pixee/Mobb, Ruff, kurum kontrollü model ve olgun dil araçları avantajlı.

[Sonar fiyat sayfası](https://www.sonarsource.com/plans-and-pricing/) araştırma sırasında Team analiz başlangıcını aylık 34 ABD doları, Gitar Core'u yıllık faturalamada kullanıcı başına aylık 20 ABD doları olarak gösteriyor. Bunlar Remediation Agent fiyatı veya birleşik paket teklifi değildir. Uygun açık kaynak projeleri için ücretsiz seçenekler var. [Server sürümünde](https://www.sonarsource.com/blog/sonarqube-remediation-agent-is-now-available-on-sonarqube-server/) öneri tüketimi ayrı. Bu yüzden Refinery’ye bugün “en ucuz alternatif” denemez.

**Şirket açısından** önce açık kaynak dağıtım ve geliştirici güveni denenmeli. Ücretli olabilecek ihtiyaçlar merkezi politika, çoklu depo yönetimi, denetim kayıtları ve kurumsal destek. Bunlar rakiplerde de bulunduğu için ücretli pilot talebi olmadan geliştirmeye başlamak zayıf bir yatırım. İncelenen verilerden pazar büyüklüğü, kullanıcı sayısı veya gelir tahmini çıkarılamıyor.

## Yatırım kararını değiştirecek pilot

Aşağıdaki tasarım öneridir. Henüz yürütülmedi.

1. **Ön koşul.** [Denetimdeki](PRODUCTION_READINESS_AUDIT.md) yazma, onay, tarama ve geri yükleme engellerini kapatın. İlk pilotu atılabilir kopyada, tüm yamalar insan incelemesinden geçecek şekilde yürütün.
2. **Örneklem.** Önerilen başlangıç 10 bağımsız Python deposu ve 200 gerçek Sonar bulgusu. Basit temizlik, karmaşık kontrol akışı, modüller arası değişiklik, yanlış alarm ve yetersiz test vakalarını önceden ayırın. Eski hatalı, kararsız ve hiç test toplamayan projeleri ayrıca sınayın.
3. **Karşılaştırma.** Aynı commit, kalite profili, araç sürümü ve test ortamında elle düzeltme, Ruff + pytest, resmî Sonar eklentisi + Claude Code + pytest ve Refinery kullanın. Erişim varsa Remediation Agent + CI kolunu ekleyin. Model seçilebildiğinde aynı modeli, bütçeyi ve tekrar sınırını uygulayın. Desteklenmeyen bulguları rapordan çıkarmayın. Hem ortak alt küme hem tüm havuz sonucunu verin.
4. **Bağımsız değerlendirme.** Araç adını saklayarak iki inceleyiciye değişiklikleri değerlendirtin. Anlaşmazlıkları kaydedin. Ajanlara gösterilmeyen davranış testleri ve yeniden Sonar taraması kullanın. Kural susturma, testi zayıflatma, anlam değişimi ve amaçlanan hata düzeltmesini ayrı sınıflayın.
5. **Raporlama.** Tüm uygun bulgular içinde doğru kapatılanların oranı, otomatik kabul edilenlerde yanlış kabul oranı, yeni bulgu, kaçırılan regresyon, çekimser kalma, değişiklik başına inceleme dakikası, ilk kurulum süresi ve p50/p95 bekleme süresini verin. Maliyeti toplam model, altyapı ve insan maliyetinin bağımsız olarak kabul edilen doğru düzeltme sayısına bölümüyle hesaplayın. Sıfır başarı varsa maliyeti tanımsız raporlayın. Depolar arası değişkenliği, örnek sayısını ve belirsizliği gösterin.
6. **Karar.** Veri kaybı, onaysız yazma veya sıfır testle otomatik kabul tekrarlanırsa otomatik modu durdurun. En güçlü uygulanabilir alternatife göre daha az insan süresi veya daha düşük toplam maliyet, benzer doğruluk ve devam eden gönüllü kullanım birlikte görülürse [ikinci dil pilotuna](MULTILANGUAGE_DESIGN.md) geçin. Örneklemde hata gözlenmemesi tek başına güvenlik garantisi sağlamaz.

**Önerilen ürün vaadi** — “SonarQube bulguları için Python düzeltmelerini PR açmadan önce deneyin. Hangi testlerin çalıştığını, hangilerinin üretildiğini ve hangi değişikliklerin inceleme beklediğini görün.” Bu ifadenin her parçası sürüm kabul testinde gösterilmeli.
