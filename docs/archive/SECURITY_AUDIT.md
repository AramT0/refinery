# Refinery güvenlik denetimi

**Karar — Güvenilmeyen depolar için otomatik yazma ve bağımlılık kurulumunu genel kullanıma açmayın.** Kod incelemesi ve yalıtılmış deneyler altı High ve altı Medium bulgu verdi. Canlı bir sistemde kötüye kullanım, veri sızıntısı veya konteynerden çıkış doğrulanmadı. Test konteyneri güçlü kısıtlamalarla başlıyor. Kurulum, imaj oluşturma, istemci onayı, model çağrısı ve geri yükleme ayrı ayrı güvence gerektiriyor.

**Kapsam** · 16 Aralık 2026 · `173e0c86b0a579864409c9ab3b074f079e75dc80` · Refinery 3.5.0. Aşağıda yalnız dosya adıyla verilen Python dosyaları, `config.json`, `Dockerfile.test` ve `requirements.txt` [plugins/refinery/engine](plugins/refinery/engine) altındadır. Satırlar bu anlık görüntüye aittir.

## Yetkiler ve veri akışı

Modelde kullanıcının kurduğu eklenti, işletim sistemi ve Docker hizmeti güvenilir sayılıyor. İncelenen proje, PR içeriği, paket bildirimleri, test çıktısı, Sonar mesajları ve LLM çıktısı doğrulanması gereken girdilerdir. İstemci yerel ve aynı kullanıcı hesabıyla çalışıyor. Bir çalışanın seçtiği proje ile sürecin erişebildiği bütün dizinler farklı kapsamlardır. Docker kullanıcısı veya eklenti veri dizini üzerinde tam yetkiye sahip bir saldırgana karşı garanti varsayılmadı.

| Sınır | Gözlenen kontrol | Kalan risk |
|---|---|---|
| Claude Code → yerel MCP | `mcp_server.py:370–381` yalnızca stdio kullanıyor. `validation.py:86–142` mutlak yol, dosya uzantısı, kök içi konum ve anahtar biçimini kontrol ediyor. | Yetkili kök ve insan kararı istemciye bağlı. SEC-01, SEC-02 |
| Proje → tarayıcı | `sonar.py:49–60,109–145` seçilmiş Python dosyalarını ayrı dizine kopyalıyor, ayrı boş TOML sağlıyor. `sonar.py:246–270` görev URL'sinde şema ve sunucuyu karşılaştırıyor. | Hizmetin taşıma güvenliği ve alt süreç yetkileri. SEC-07, SEC-12 |
| Proje → Docker build | `sandbox_image.py:52–73,175–183,278–291` proje Dockerfile'ını kullanmıyor. Geçici bağlam, motorun ürettiği tarif ve süzülen gereksinimlerden oluşuyor. | Paket ve önbellek güveni. SEC-05, SEC-09 |
| Proje → pytest | `sandbox.py:47–74,290–319,328–340` salt okunur kopya ve kök, sınırlı geçici alan, ağsız çalıştırma, tüm Linux yeteneklerini düşürme, yeni ayrıcalıkları engelleme, PID/CPU/RAM ve süre sınırları içeriyor. Motorun imajı `Dockerfile.test:7` ile UID/GID 10001 kullanıyor. | Test çıktısı host sürecine geri dönüyor. UID özel imajda ayrıca zorlanmıyor. SEC-03, SEC-04, SEC-05, SEC-10 |
| Proje → motor ayarları | `config.py:39–48,234–285` proje seçeneklerini sınırlıyor, deneme ve süre üst sınırlarını koruyor. Proje imajı, onay modunu veya bağımlılık kurma ayarını seçemiyor. | Ayar dosyalarının nereden okunduğu ve kapsam. SEC-11 |
| Motor → yerel durum | `pending_reviews.py:30–60` rastgele 128 bit kimlik ve kanonik proje bağı, `file_manager.py:189–218` geçici dosya ve tek dosyada atomik değiştirme sağlıyor. | Saklama, yedeklerin kökeni, geri alma. SEC-06, SEC-08 ve [işlem bulguları](BUG_REPORT.md) |

Docker'ın [none ağ sürücüsü](https://docs.docker.com/engine/network/drivers/none/) konteynerde yalnızca yerel döngü arayüzü bırakır. Bu özellik Python motorunun başka süreçlere ilettiği verileri kapsamıyor. Komut satırı incelemesi gerçek Docker çekirdeğinin, kaynak kotalarının veya daemon yapılandırmasının çalıştığını kanıtlamaz.

## Bulguları okuma

- **Doğrulandı** ifadesi yalnızca belirtilen yerel davranışın sentetik verilerle gözlendiğini gösteriyor. **Statik** kod yolunun mevcut olduğunu, **koşullu** ise etkinin ayrıca çalıştırma ortamı veya model davranışına bağlı olduğunu gösteriyor.
- **High** kullanıcı yetkisiyle işlem, önemli kod bütünlüğü veya gizlilik riski taşıyor. **Medium** daha dar kapsamlı, ek koşullu ya da kullanılabilirlik ağırlıklı. Dereceler tehdit modeline dayalı mühendislik önceliğidir. CVSS hesaplanmadı.
- Geliştirme karmaşıklığı ilgili kontrolü ve regresyon testlerini kapsıyor. Düşük yerel düzeltme, orta birkaç modülde değişiklik, yüksek süreçler veya istemciler arası tasarım gerektiriyor.

<a id="sec-01"></a>

## SEC-01 · Kurulum sırasında çalışma dizini Python modül seçimini etkileyebilir

**High · Koşullu.** Yalıtılmış çağrıda çalışma dizini seçilmediği doğrulandı. Gerçek istemcinin güvensiz bir dizinde başlattığı gösterilmedi.

- **Konum** — `plugins/refinery/bin/refinery-server:8–21`, `plugins/refinery/bin/refinery-server.cmd:8–40`, `launcher.py` → `start_server:189–192`, `main:319–341`, `bootstrap.py` → `run:151–165`, `install:184–203`.
- **Kök neden** — İlk kurulum ve güncelleme sırasında Python modül çalıştırma kipinde çağrılıyor. Başlatıcı güvenilir bir çalışma dizinine geçmiyor. Varsayılan [CPython modül araması](https://docs.python.org/3.12/using/cmdline.html#cmdoption-m) çalışma dizinini öne alıyor. Başlatıcının kendi `sys.path` düzenlemesi yeni Python süreçlerini kapsamıyor.
- **Senaryo** — İstemci kurulumu üçüncü taraf çalışma ağacından başlatır ve oradaki bir modül kurulum bileşeniyle aynı adı taşır. Çalışır kurulumun doğrudan sunucuyu başlattığı yolda bu kurulum adımı yok.
- **Etki** — Yanlış modül kullanıcının yetkileriyle Docker aşamasından önce çalışabilir. İstemci güvenilir dizinden başlatıyorsa ilgili önkoşul oluşmaz.
- **Öneri** — Kurulum işlemlerini güvenilir bir dizinde, doğrulanmış yorumlayıcıyla ve [Python yalıtılmış kipiyle](https://docs.python.org/3.12/using/cmdline.html#cmdoption-I) yürütün. Başlatma ve sürüm sorgularında yol çözümlemesini de kontrol edin. Uygulama modüllerinin içe aktarımını ayrı test edin.
- **Alternatif** — Önceden hazırlanmış imzalı çalışma ortamı ilk çalıştırma riskini azaltır. Platform ve mimari başına sürüm yönetimi gerektirir.
- **Regresyon** — Orta. İzole Python, `PYTHONUTF8` dahil Python ortam seçeneklerini yok sayar. Windows Unicode yolları ile mevcut göreli motor importları korunmalı.
- **Doğrulama** — `bootstrap.run` sahte alt süreçte `cwd=None` ve `env=None` ile gözlendi. Kabul testi temiz klasörden ve örnek proje içinden ilk kurulum ve güncelleme komutlarının güvenilir konumu seçtiğini, kullanıcı dizininin arama yolunda bulunmadığını üç işletim sisteminde denetlemeli.
- **Karmaşıklık** — Orta.

<a id="sec-02"></a>

## SEC-02 · MCP proje yetkisi ve insan onayı istemci davranışına bağlı

**High · Doğrulandı.** Araç sözleşmesi ve doğrulayıcılar incelendi. Gerçek bir istemcide izinsiz yazma denenmedi.

- **Konum** — `validation.py` → `validate_project_root:124–142`, `mcp_server.py` → `locked:53–83`, `apply_approved_changes:263–296`, `restore_backup:320–345`, `pending_reviews.py` → `load_review:42–60`, `plugins/refinery/skills/improve/SKILL.md:199–232,269–276`.
- **Kök neden** — İstemci var olan mutlak dizini kendisi seçiyor. Sunucuda bu dizini kullanıcı tarafından yetkilendirilmiş kapsamla eşleştiren politika yok. Öneri kimliği içeriği ve projeyi bağlıyor. Açık onayı istemek Skill talimatı. Sunucuda ayrıca doğrulanan kullanıcı kararı bulunmuyor.
- **Senaryo** — Fazla geniş araç izni verilmiş bir istemci yanlış kökü seçer veya kullanıcı yanıtını yanlış yorumlar. Araç kimliği ve proje bilgisi geçerli kalabilir.
- **Etki** — Yanlış çalışma ağacı analiz için gönderilebilir veya önceden üretilmiş bir öneri ya da yedek kullanıcı o işlemi onaylamadan uygulanabilir. Dosya denetimleri hâlâ seçilmiş kök içinde çalışır. Mevcut açık kullanıcı onayı veren istemciler riski azaltır.
- **Öneri** — İlk dosya işlemi ve kilitten önce kanonik kökü güvenilir oturumun izin verdiği köklerle eşleştirin. İçeriği, değişen dosyaları, hedefi, işlemi ve son kullanma zamanını kapsayan kararı güvenilir bir arayüzden alın. Destekleyen Claude Code sürümlerinde [zorunlu etkileşim üstverisini](https://code.claude.com/docs/en/mcp#require-approval-for-a-specific-tool) yazıcı araçlara ekleyin. SDK istemcisinin bu isteği gerçekten insana göstermesi gerekir. Modelin kendi üretebildiği `approved=true` alanı yeterli değildir.
- **Alternatif** — Etkileşimli onay veremeyen istemcilere varsayılan salt analiz veya yama çıktısı sunun. Otomatik yazmak isteyen güvenilir ekipler sınırlı bir politika tanımlayabilir. İşletim yükü artar.
- **Regresyon** — Orta. Monorepo alt projeleri, birden fazla kök ve başsız çalıştırma için açık izin gerekir.
- **Doğrulama** — Yerel `mcp.list_tools()` çıktısında dört yazıcı araçta `_meta` ve `annotations` boştu. Uygulamada yalnız `project_root, review_id`, geri yüklemede `project_root, backup_id` alanları var. Kabul testinde ret, yanıt yokluğu, kök değişimi ve süresi geçmiş karar hiçbir yazma yapmamalı. Geçerli karar bir kez işlemi tamamlamalı. [MCP araç etkileşimi](https://modelcontextprotocol.io/specification/2025-06-18/server/tools#user-interaction-model) insan denetimini öneriyor.
- **Karmaşıklık** — Yüksek.

<a id="sec-03"></a>

## SEC-03 · Güvenilmeyen metin LLM tarafından kalıcı değişikliğe dönüştürülebilir

**High · Koşullu.** Metnin isteme ulaştığı doğrulandı. Modelin bu metni talimat saydığı doğrulanmadı.

- **Konum** — `llm.py` → `SYSTEM_PROMPT`, `FIX_SYSTEM_PROMPT`, `CLAUDE_ARGUMENTS:14–37`, `create_project_fix_prompt:54–107`, `create_test_prompt:109–128`, `call_llm:193–213`. `improvement.py` → `create_candidate:344–396`, `check_candidate:434–458`, `improve_project:938–967`. `config.json:36–38`.
- **Kök neden** — Model aynı bağlamda talimat, kaynak kod, bulgu mesajları, modül imzaları ve önceki hataları işliyor. Veri etiketleri ve sistem talimatı yararlı. Ancak [dolaylı talimat enjeksiyonunu](https://genai.owasp.org/llmrisk/llm01-prompt-injection/) tek başına engellemiyor. Modelin oluşturduğu geçerli bir düzenlemenin davranışı bütünüyle denetlenmiyor.
- **Senaryo** — Kaynakta veya hata raporunda görevle ilgisiz bir yönerge, modelin testlerin incelemediği davranışı değiştirmesine neden olur. Mevcut testli sayılan bir hedefte varsayılan `review_all_changes=false` ile öneri otomatik uygulanabilir.
- **Etki** — Sonar cezası artmadan uygulama mantığına beklenmeyen davranış eklenebilir. Etki, dosyanın daha sonra kullanılmasıyla büyür. Testlerin gerçekten yürütülmesiyle ilgili ayrı kusurlar [TX-05 ve TX-06](BUG_REPORT.md) altında.
- **Öneri** — Güvenilmeyen depolarda bütün değişikliklerin karşılaştırmalı incelemesini zorunlu kılın. Bildirilen soruna göre değiştirilmesine izin verilen alanları sınırlayın. Yeni yan etkiler, dış bağımlılıklar ve güvenlikle ilgili davranışlarda ayrı inceleme isteyin. Model yanıtı ve test çıktısını üst istemciye de güvenilmeyen veri olarak iletin.
- **Alternatif** — Dar kural kümesinde deterministik düzenlemeler otomasyona uygun olabilir. Diller ve kurallar arttıkça bakım maliyeti büyür. Sadece etiketleri güçlendirmek daha ucuzdur, kalıcı değişikliğe izin verme riskini çözmez.
- **Regresyon** — Orta. Geçerli kapsamlı düzenlemeler daha çok onay gerektirir. Boş çalışma dizini, araç kısıtları, tam eşleşen editler ve yeniden analiz korunmalı.
- **Doğrulama** — Sentetik işaretin hata bağlamından modele iletildiği gözlendi. Sahte modelin biçimce geçerli ancak amaç dışı örnek değişikliği sorunsuz test sonucu altında dahi otomatik yazılamamalı. [CLI seçenekleri](https://code.claude.com/docs/en/cli-reference) desteklenen sürümde sınanmalı. [Yönetilen MCP dosyası](https://code.claude.com/docs/en/managed-mcp#servers-passed-with-mcp-config-or-strict-mcp-config) bulunan makinede `--strict-mcp-config` başlangıcı durdurabilir. Bu durumda kısıtları kaldırmadan açık kurulum hatası gösterilmeli.
- **Karmaşıklık** — İlk politika düşük, güvenilir değişiklik sınıflandırması yüksek.

<a id="sec-04"></a>

## SEC-04 · Hata ve test metni günlükler ile model isteklerine süzülmeden taşınıyor

**High · Doğrulandı.** Sentetik veri akışı gözlendi. Gerçek sırlar kullanılmadı.

- **Konum** — `sandbox.py` → `copy_data_files:249–288`, `execute_container:140–161`, `judge_run:210–218`. `improvement.py` → `generate_project_tests:244–259`, `get_retry_feedback:326–342`, `create_candidate:377–394`, `improve_project:786–791`. `sandbox_image.py` → `read_requirements_file:108–113`, `read_pyproject_requirements:143–149`. `sonar.py` → `run_sonar_scan:159–168`. `logger_config.py:5–11`.
- **Kök neden** — Görünür küçük veri dosyaları test kopyasına giriyor. Hata çıktısının son bölümü, reddedilen bağımlılık satırı veya aday metninin ilk bölümü günlüklerde yer alabiliyor. Tekrar denemede pytest metni doğrudan isteme, başlangıç testi başarısızlığında MCP yanıtına taşınıyor. Tarayıcı hata yolundaki token maskelemesi diğer akışları kapsamıyor.
- **Senaryo** — Hatalı bir testin tanısı kurumsal örnek veriyi veya bir gereksinim satırı kimlik bilgili bir paket adresini içerir. Bilgi uygulama günlüklerinde veya model isteğinde görünebilir. Her test çıktısının her zaman modele gittiği varsayılmadı.
- **Etki** — Gizli verinin projeden çıkması, istemci günlüklerinde saklanması veya model hizmetine iletilmesi mümkündür. Modelin işi gereği hedef kaynağı alması ayrıca kullanıcıya açıklanmalı. `exclude` bir gizlilik filtresi değildir.
- **Öneri** — Veri aktarımını amaca göre sınırlandırın. Hata kodu, gerekli satır ve hata sınıfını kullanın. Ham test çıktısını varsayılan dış isteklerden çıkarın. Günlük, MCP hatası ve istem oluşturma öncesi ortak temizleme ve bayt kotası uygulayın. Bağımlılık uyarısında yalnız dosya, satır ve ret nedeni yeterli. [OWASP günlük rehberi](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html#data-to-exclude) hassas alanları listeler.
- **Alternatif** — Yalnız yerelde kullanıcıya özel, kısa ömürlü tanı dosyası ayıklamayı kolaylaştırır. Dosya erişimi ve silme süresi ayrıca yönetilir.
- **Regresyon** — Orta. Eksik tanı yeniden denemede model isabetini ve hataların anlaşılmasını düşürebilir. Otomatik düzeltme başarı oranını sentetik örneklerle karşılaştırın.
- **Doğrulama** — Geçici projede `sample.csv` kopyalandı, noktayla başlayan veri dosyası kopyalanmadı. Reddedilen paket seçeneğine konan işaret bellek günlüğünde, örnek hata işareti `get_retry_feedback → create_project_fix_prompt → call_llm` yolunda sahte alt sürecin stdin'inde görüldü. Düzeltme sonrası aynı işaretler izin verilmemiş hiçbir hedefe ulaşmamalı.
- **Karmaşıklık** — Orta.

<a id="sec-05"></a>

## SEC-05 · Ağ erişimli bağımlılık kurulumu ve imaj önbelleği güvene dayanıyor

**High · Statik ve koşullu.** Önbellek seçimi sahte Docker yanıtıyla doğrulandı. Paket veya imaj çalıştırılmadı.

- **Konum** — `config.json:19–27,33`, `improvement.py` → `improve_project:748–759`, `sandbox_image.py` → `image_exists:165–173`, `ensure_base_image:229–244`, `get_dependency_image_tag:246–253`, `prepare_sandbox:255–295`. `Dockerfile.test:1–7`, `sandbox.py` → `build_docker_command:47–74`.
- **Kök neden** — Varsayılan kurulum proje uygunluk kontrolünden önce başlıyor. Motor doğrudan URL ve bazı pip seçeneklerini eliyor. Kalan paketler ile dolaylı bağımlılıklar, ağ erişimi olan imaj oluşturma adımında root olarak kuruluyor. Sürüm kilidi, onaylı özet veya yalnız hazır paket şartı yok. Temel imaj etiketi ve talep satırları önbellek anahtarını oluşturuyor. Gerçek temel imaj kimliği, tarif ve çözümlenmiş paketler anahtara dahil değil. Yerel imajın varlığı yeterli kabul ediliyor.
- **Senaryo** — Yeni depodaki henüz gözden geçirilmemiş bir paket için kaynak dağıtımından derleme gerekebilir. Başka bir çalışmada eski pytest veya temel katman içeren aynı adlı imaj yeniden kullanılabilir. Kurum içi paket adı varsayılan dizine sorgulanabilir.
- **Etki** — İmaj oluşturma ortamında üçüncü taraf kodu çalışabilir. Üretilen imaj ve test sonuçlarına güven azalır. Bu aşamadaki root yetkisi imaj oluşturma ortamıyla sınırlıdır. Ana makineye doğrudan erişim gösterilmedi.
- **Öneri** — Projeyi doğruladıktan sonra güven düzeyine göre kuruluma izin verin. Güvenilmeyen depoda önceden onaylı bağımlılık kümesi kullanın. Ayrı oluşturucuda ağ çıkışını kurumun paket kaynağıyla sınırlayın. [pip güvenli kurulum ilkelerine](https://pip.pypa.io/en/stable/topics/secure-installs/) göre doğrulanmış paket özetleri ve hazır wheel kullanın. Önbelleği gerçek imaj kimliği, tarif, platform, kilit ve politikayla ilişkilendirin. Testte kullanıcı kimliğini doğrulayın.
- **Alternatif** — Mevcut `install_project_dependencies=false` ayarıyla ekipçe hazırlanan imaj kullanılabilir. Yeni bağımlılıklar için imaj bakımı gerekir. Mevcut ayar temel imajın ilk oluşturulmasını engellemez.
- **Regresyon** — Orta-yüksek. Yalnız kaynak dağıtımı bulunan paketler, yerel uzantılar ve özel dizin kullanan projeler açıklayıcı bir uyumsuzluk sonucu almalı.
- **Doğrulama** — Örnek gereksinimle `image_exists=True` iken `build_image` çağrısı sıfırdı. Yeni sözleşmede değişen temel imaj ve tarif önbellek isabeti vermemeli. Güvenilmemiş, uygunsuz veya kullanıcıca reddedilmiş projede indirme ve kurulum çağrıları sıfır olmalı. Gerçek Docker kabul testinde salt okunur alanlar, UID, ağ, etkin CPU/RAM/PID sınırları ve zaman aşımı temizliği ölçülmeli.
- **Karmaşıklık** — Yüksek.

<a id="sec-06"></a>

## SEC-06 · Proje içindeki yedeğin motor tarafından oluşturulduğu doğrulanmıyor

**High · Statik.** Risk, dışarıdan gelen veya sonradan değiştirilen bir yedeğin kullanıcıya sunulup geri yüklenmesine bağlı.

- **Konum** — `backups.py` → `read_manifest:31–32`, `list_backups:34–49`, `resolve_backup:51–63`, `restore_backup:65–83`. `file_manager.py` → `create_backup_set:144–187`, `restore_backup_set:220–248`. `plugins/refinery/skills/improve/SKILL.md:269–276`.
- **Kök neden** — Tanınan bir dizinde manifest bulunması yeterli. İçerik ve beklenen özet aynı proje içinde tutuluyor. Kök sınırı kontrol ediliyor ancak motorun güvenilir kayıtlarıyla eşleşme, izinli dosya türü ve manifest kökeni doğrulanmıyor. Tarih dizinin değişiklik zamanından alınıyor.
- **Senaryo** — Bir çalışma ağacı başka bir makineden yedek klasörüyle gelir. Kullanıcı dosya listesini görüp bunu yerel son geri dönüş noktası sanabilir. Başarılı içerik karşılaştırması kaydın kim tarafından üretildiğini belirlemez.
- **Etki** — Proje içinde beklenmeyen kod veya yapılandırma geri yüklenebilir. Mevcut dosyaların ön yedeği toparlanmaya yardımcı olur. Eksik ya da bozuk yedekte kısmi yazma problemi [TX-03](BUG_REPORT.md) kapsamındadır.
- **Öneri** — Proje dışındaki kullanıcı veri alanında kanonik proje, yedek kimliği, izinli dosya kümesi ve ham bayt özetlerini bağlayan güvenilir dizin tutun. Kimliği doğrulanmayan yedeği otomatik önermeyin. Onay ekranında dosya listesi ile içerik farklarını birlikte gösterin. Onaylanan içerik değişirse işlemi durdurun.
- **Alternatif** — Bütün yedekleri kullanıcıya özel proje dışı alana taşıyın. Çalışma ağacıyla taşınabilirlik azalır. Eski kayıtların açık onayla içe alınması gerekir.
- **Regresyon** — Orta. Depo taşıma, dizin adı değişikliği, eski yedekler ve çoklu çalışma ağacı desteklenmeli. Geçerli yedekler sessizce silinmemeli.
- **Doğrulama** — Geçici dizinde güvenilir kayıtla eşleşen örnek yedek kabul edilmeli. Kayıtsız, başka köke ait veya değişmiş örneklerde önizleme uyarı vermeli ve yazma çağrısı sıfır olmalı. `tests/test_backups.py` yolların yanı sıra bu köken koşullarını içermeli.
- **Karmaşıklık** — Orta-yüksek.

<a id="sec-07"></a>

## SEC-07 · Uzak SonarQube için düz HTTP kabul ediliyor

**Medium · Doğrulandı.** Sahte istek kullanıldı. Gerçek ağ üzerinden veri gönderilmedi.

- **Konum** — `config.py` → `get_sonar_properties:178–180`, `setup_check.py` → `check_sonarqube:108–137`, `sonar.py` → `sonar_get:214–244`, `wait_for_analysis:272–282`, `get_sonar_issues:298–318`. `tests/test_config.py:125–133`, `compose.yaml:23–33`.
- **Kök neden** — Kullanıcının sunucu adresi yalnızca sondaki eğik çizgi bakımından düzenleniyor. HTTP adresine de Bearer başlığı ekleniyor. Proje bu adresi ayarlayamıyor. Örnek Compose portu yalnız `127.0.0.1` üzerine bağlı.
- **Senaryo** — Ekip eklenti ayarına uzak bir sunucunun HTTP adresini girer ve ağ bu trafiğe izin verir.
- **Etki** — Ağ üzerinde gizliliği ve bütünlüğü korunmayan isteklerde erişim belirteci veya analiz verisi açığa çıkabilir. Derece, güvenli olmayan açık kullanıcı yapılandırması gerektiği için Medium. Kurumsal kullanımda uzak HTTP varsayılan hale gelirse öncelik artırılmalı.
- **Öneri** — Yerel geliştirme için açıkça tanımlı loopback istisnası bırakın. Diğer hedeflerde doğrulanmış HTTPS isteyin. Kimlik bilgisi taşıyan URL'leri reddedin, yönlendirme politikasında şema ve hedefi doğrulayın. [SonarQube ters proxy ve TLS yapılandırması](https://docs.sonarsource.com/sonarqube-server/server-installation/network-security/securing-behind-proxy) ile tarayıcı ve API istemcisi için sertifika zincirini birlikte sınayın.
- **Alternatif** — Ağ geçidinde TLS zorlamak kurumsal dağıtımda işe yarar. Bireysel açık kaynak kurulumunda aynı koruma garanti edilemez.
- **Regresyon** — Orta. Var olan şirket içi HTTP kurulumlarının geçiş yönergesine, özel CA kullananların iki istemcide de doğrulamaya ihtiyacı olacak.
- **Doğrulama** — Ayrılmış `.invalid` alan adı ve sentetik belirteçle, `requests.get` yerine sahte işlevde düz HTTP ve Bearer başlığı birlikte görüldü. Kabul testinde HTTP için çağrı oluşmamalı. HTTPS, IPv4/IPv6 loopback ve hatalı sertifika ayrı değerlendirilmeli.
- **Karmaşıklık** — Orta.

<a id="sec-08"></a>

## SEC-08 · Bekleyen öneriler ve yerel kopyalar için saklama sınırı yok

**Medium · Doğrulandı.** Önerinin düz metin halinde yazıldığı gözlendi. Başka bir kullanıcının bu kayda erişebildiği doğrulanmadı.

- **Konum** — `pending_reviews.py` → `save_review:30–40`, `load_review:42–60`, `delete_review:62–65`. `approval.py` → `FINAL_STATUSES:24–26`, `apply_approved_changes:137–160`. `config.py` → `get_project_data_dir:67–93`. `file_manager.py:144–187`, `reporting.py:102–133`.
- **Kök neden** — Tüm öneri ve üretilen testler düz JSON olarak duruyor. Yalnız nihai sayılan uygulama sonuçları silmeye yol açıyor. Kullanıcının konuşmada reddettiği veya terk ettiği öneriler için süre sonu ve iptal mekanizması yok. Raporlar ve yedekler de zamanla birikiyor. Erişim hakları büyük ölçüde ana klasör ve işletim sistemi ayarlarına bağlı.
- **Senaryo** — Eski kaynak kopyaları proje arşivlendikten sonra eklenti verisinde kalır. Çalışma alanı paylaşılır veya yedeklenir. Projede önceden bulunan `.refinery/.gitignore` içeriği kontrol edilmez.
- **Etki** — Kaynak, dosya adları ve inceleme verileri beklenenden uzun yaşayabilir. Disk tüketimi artabilir. Aynı kökte hâlâ geçerli olan reddedilmiş bir kimlik için motor ret kararını bilmez.
- **Öneri** — Bekleyen önerilere süre sonu ve açık iptal ekleyin. Özel izinlerle oluşturun. Kullanıcıya saklama politikasını, dosya boyutlarını ve güvenli temizleme seçeneğini gösterin. Yedeklerle öneriler için farklı politika uygulayın. Geçerli geri dönüş noktasını otomatik silmeyin.
- **Alternatif** — Yalnız oturum süresince bellekte tutmak kalıcı kaynak kopyalarını azaltır. Yeniden başlatma sonrası onay akışı kaybolur.
- **Regresyon** — Orta. Geç onaylar, çoklu oturumlar ve geçmiş geri yükleme gereksinimleri korunmalı.
- **Doğrulama** — Geçici veri dizinine yazılan örnek öneri okunabilir metindi. Otomatik testte sahte saat ile ret, süre sonu, yeniden başlatma, başarılı ve başarısız uygulama ayrıştırılmalı. Windows ACL ve POSIX izinleri gerçek platformda doğrulanmalı.
- **Karmaşıklık** — Orta.

<a id="sec-09"></a>

## SEC-09 · Kurulum ve CI girdileri yeniden üretilebilir biçimde sabitlenmemiş

**Medium · Statik.** Belirli bir zafiyetli paket sürümü veya kötü amaçlı dağıtım tespit edildiği anlamına gelmez.

- **Konum** — `requirements.txt:1–3`, `requirements-dev.txt:1–2` (kök), `bootstrap.py` → `get_requirements_hash:53–54`, `is_ready:72–81`, `install:184–218`. `.github/workflows/tests.yml:7–33`, `Dockerfile.test:1–3`, `compose.yaml:9–10,23–24`.
- **Kök neden** — Doğrudan motor bağımlılıkları sürümle sabit. Dolaylı çözüm ve kurulan dosyaların doğrulanmış özetleri repoda yok. Kurulum damgası gereksinim metninin değişimini izliyor. CI eylemleri ana sürüm etiketleriyle, konteynerler hareketli etiketlerle ve temel pytest sürümsüz seçiliyor. İş akışı `permissions` tanımlamadığı için kuruluş varsayılanlarına bağlı.
- **Senaryo** — Aynı sürümün temiz kurulumu başka tarihte farklı alt bağımlılık veya imaj alır. Mevcut kurulum eski bağımlılık ağacını korur.
- **Etki** — Üretim, CI ve kullanıcı ortamlarında ayrışma, güvenlik güncellemesinin uygulanıp uygulanmadığını belirleme ve olay incelemesi zorlaşır. GitHub kurum ayarları ve geçerli token yetkileri denetlenmedi.
- **Öneri** — Platform başına doğrulanan kilitler ve paket özetleri, onaylı imaj digest'leri, tam commit kimliğiyle eylemler ve asgari `contents: read` yetkisi kullanın. İhtiyaç yoksa checkout kimlik bilgisini sonraki adımlarda tutmayın. Güncellemeleri düzenli PR ve bağımlılık taramasıyla yönetin. [GitHub Actions güvenliği](https://docs.github.com/en/actions/reference/security/secure-use) ve [Docker imaj sabitleme](https://docs.docker.com/build/building/best-practices/#pin-base-image-versions) ilkelerini izleyin.
- **Alternatif** — Kurum içi doğrulanmış paket ve imaj aynası merkezi yönetim sağlar. Dış geliştiricilerin kamuya açık, aynı özetlerle doğrulanabilen bir kaynağa da ihtiyacı olur.
- **Regresyon** — Orta. Sabitlenen bileşenler otomatik yama almaz. Sistematik güncelleme sahibi ve desteklenen işletim sistemleri için çözümleme testi gerekli.
- **Doğrulama** — İki temiz kurulumda aynı platform için bağımlılık listesi ve özetler eşleşmeli. Uyuşmayan örnek paket reddedilmeli. PR doğrulaması yazma yetkisi ve gerçek hizmet sırları olmadan tamamlanmalı.
- **Karmaşıklık** — Orta.

<a id="sec-10"></a>

## SEC-10 · Konteynerin bellek kotası ana süreçte biriken çıktıyı sınırlamıyor

**Medium · Koşullu.** Çıktı boyutunun satır sınırıyla daralmadığı doğrulandı. Bellek tükenmesi veya yük deneyi yapılmadı.

- **Konum** — `sandbox.py` → `TestRun.output_tail:86–87`, `execute_container:130–176`, `sandbox_image.py` → `build_image:175–203`, `llm.py` → `call_llm:193–238`, `sonar.py` → `run_sonar_scan:143–168`, `improvement.py` → `run_parallel:670–684`.
- **Kök neden** — Alt süreçlerin iki çıktı akışı önce tamamen belleğe alınıyor. Son satır veya karakter seçimi bundan sonra yapılıyor. [Python süreç belgeleri](https://docs.python.org/3.12/library/subprocess.html#subprocess.Popen.communicate) bu tamponlamanın büyük çıktı riskini açıklıyor.
- **Senaryo** — Gürültülü bir test, derleme veya paralel test üretimi çok uzun tanı mesajları döndürür. Süre sınırı dolmadan istemci yüksek miktarda çıktı alır.
- **Etki** — Yerel MCP süreci yavaşlayabilir veya durabilir. Yeniden deneme istemi beklenen bağlam bütçesini aşabilir. Çalışma ağacına yazılırken süreç kapanmasının sonuçları [TX-10](BUG_REPORT.md) kapsamındadır.
- **Öneri** — stdout ve stderr'i eşzamanlı boşaltın. Her akışta bayt kotası, son bölüm için sınırlı tampon, birleşik işlem bütçesi ve kesilme göstergesi kullanın. Eksik test raporu veya kesik model yanıtıyla otomatik yazmayı durdurun.
- **Alternatif** — Boyut ve süre sınırı olan özel geçici dosya belleği azaltır. Disk kotası, erişim izinleri ve temizlik ek sorumluluk getirir.
- **Regresyon** — Orta-yüksek. Akış kilitlenmesi, çok baytlı metin, test kimliklerinin eksilmesi, zaman aşımı ve iptal durumlarında Docker temizliği gözlenmeli.
- **Doğrulama** — Tek satırlık 16.384 karakterli örneğin `output_tail()` sonucu da 16.384 karakterdi. Düzeltme sonrası küçük kontrollü sahte akışlarla eşik altı, eşik üstü, çoklu akış, iptal ve kesilme halinde dosya yazmama testleri yapılmalı.
- **Karmaşıklık** — Orta-yüksek.

<a id="sec-11"></a>

## SEC-11 · Ayar dosyası ve veri alt dizinlerinde bağlantı kontrolleri tutarsız

**Medium · Statik.** Dış dizinde okuma veya değişiklik üreten bir deneme yapılmadı.

- **Konum** — `config.py` → `get_project_data_dir:67–93`, `read_project_settings:234–240`, `dependency_graph.py` → `read_ini_pythonpath:123–135`, `read_toml_pythonpath:137–157`, `get_extra_import_roots:187–223`. `sandbox_image.py` → `read_pyproject_requirements:117–128`. `reporting.py` → `save_project_report:91–100`.
- **Kök neden** — Kaynak keşfi bağlantıları eliyor, `.refinery` kökü bağlantıysa işlem duruyor. Bazı sabit isimli TOML, INI ve JSON girdileri aynı kontrollerden geçmeden açılıyor. Veri dizininde alt yol için [üst dizinleri de oluşturabilen mkdir](https://docs.python.org/3.12/library/pathlib.html#pathlib.Path.mkdir) çağrısı, çözülmüş hedefin kök içinde kaldığı doğrulanmadan önce yapılıyor.
- **Senaryo** — Ortak ayar dosyalarını veya bir rapor klasörünü başka bir konuma bağlayan proje açılır. Bağlantıların desteklenmesi, hedefin varlığı ve kullanıcı izinleri belirleyicidir.
- **Etki** — Proje dışındaki ayarlar bağımlılık veya analiz kararını etkileyebilir. Rapor dizini hazırlanırken işlem hata verse bile istenmeyen dizinler oluşabilir. Belirtilen son kontrol dışarıdaki dizine rapor içeriği yazmadan önce durur.
- **Öneri** — Yapılandırma okumalarında ve çıktı yolunda tek bir kök politikası kullanın. Okuma ve dizin oluşturma öncesinde her bileşeni doğrulayın. Mümkün olduğunda bağlantı izlemeyen, dizin tanıtıcısına bağlı işlemler kullanın. Proje içinde gerekli bağlantılar varsa kabul politikasını açıkça tanımlayın.
- **Alternatif** — Sadece kaynak ve açıkça seçilmiş yapılandırma dosyalarının bulunduğu doğrulanmış bir çalışma kopyası oluşturun. Daha fazla disk ve senkronizasyon gerektirir.
- **Regresyon** — Orta. Paylaşılan ayarlar, iç bağlantılar, Windows junction ve monorepo yerleşimleri etkilenebilir.
- **Doğrulama** — `tests/test_config.py:106–123` temel klasör bağlantısını sınar. Sanal dosya sistemiyle iç içe bağlantılar ve ayar dosyalarını ekleyin. İzin verilmeyen yolda okuma, dizin oluşturma ve yazma sayısı sıfır olmalı.
- **Karmaşıklık** — Orta-yüksek.

<a id="sec-12"></a>

## SEC-12 · SonarQube erişim belirteci ilgisiz yerel alt süreçlere miras kalıyor

**Medium · Statik.** Örnek süreç çağrılarında özel ortam verilmediği gözlendi. Belirtecin modele, konteynere veya başka bir sunucuya gönderildiği saptanmadı.

- **Konum** — `plugins/refinery/.mcp.json:4–16`, `bootstrap.py` → `run:151–165`, `llm.py` → `call_llm:193–213`, `setup_check.py` → `check_claude:157–165`, `sandbox.py` → `execute_container:139–145,165–171`, `sandbox_image.py` → `build_image:187–195`, `sonar.py` → `run_sonar_scan:129–153`.
- **Kök neden** — Eklenti `SONAR_TOKEN` değerini sunucu ortamına ekliyor. [Python alt süreçleri](https://docs.python.org/3.12/library/subprocess.html#subprocess.run) özel bir `env` verilmediğinde ana ortamı miras alıyor. Boş çalışma dizini bu mirası önlemiyor.
- **Senaryo** — Claude CLI, Docker istemcisi veya kurulum işlemi başlatıldığında bu süreçler ihtiyaç duymadıkları SonarQube belirtecini okuyabilir.
- **Etki** — Yerel araçlardan birindeki hatalı tanı veya üçüncü taraf eklenti, sırrın etkilenebileceği kapsamı genişletir. Docker istemci süreci ile konteyner farklıdır. İncelenen test komutunda konteynere açıkça aktarılan değişken `PYTHONPATH`.
- **Öneri** — Alt sürece göre gerekli ortam değişkenlerini belirleyin. SonarQube belirtecini yalnız yetkili API çağrısı ve tarayıcı için saklayın. İstemci kimlik doğrulaması, OS çalıştırma ortamı, proxy ve CA gereksinimlerini sürdürün.
- **Alternatif** — Önce ilgisiz alt süreçlerden bilinen sırları çıkarın. Daha az uyumluluk sorunu yaratır, yeni sırlar listeye eklenmedikçe koruma sağlamaz.
- **Regresyon** — Orta. Özellikle Windows çalıştırılabilir dosyaları, Docker context ve Claude kimlik doğrulaması doğrulanmalı.
- **Doğrulama** — Sahte `call_llm` alt süreç çağrısında `env` parametresi yoktu. Her çalıştırıcı için yalnız sentetik tanımlayıcılarla gerekli ve yasaklı değişkenleri denetleyin. Tarayıcı kimlik doğrulaması devam etmeli. Hiçbir test gerçek ortam değerlerini kaydetmemeli.
- **Karmaşıklık** — Orta.

## Güvenli doğrulama kaydı ve yayın ölçütleri

Windows, CPython 3.12.10 ve mevcut sanal ortam kullanıldı. Deneyler `-B -I` ile, motor yolu açıkça seçilerek, geçici klasörlerde ve bellek içi taklitlerle çalıştı. Gerçek ağ isteği, canlı Claude çağrısı, paket kurulumu, Docker build, kalıcı yazma veya gerçek token okuma deneyi yapılmadı. Yerel `.env` içeriğine bakılmadı. `git ls-files .env` boştu ve `git check-ignore` kuralı doğrulandı. Bu denetim geçmiş commitlerde sır bulunmadığını, kullanılan bağımlılıklarda bilinen açık olmadığını veya GitHub kuruluş ayarlarının güvenli olduğunu kanıtlamaz.

Aynı kontrolleri sürekli hale getirirken sonuçları aşağıdaki kapılara bağlayın.

| Yayın adımı | Sorumlu | Başarı ölçütü |
|---|---|---|
| Eklenti dağıtımı | Platform ve güvenlik | İlk yükleme, yükseltme ve temiz kurulum güvenilir ortamda tekrarlanır. Sürüm bileşenleri doğrulanır. Gerçek sırlar kullanılmadan geçmiş ve paket içerikleri sır taramasından geçer. |
| Analiz | SonarQube entegrasyonu | İzinli proje sınırı ve taşıma güvenliği API ile tarayıcı için eşleşir. Dışarı aktarılan kaynak ve test kapsamı kullanıcıya bildirilir. |
| İyileştirme | Motor ve QA | Varsayılan güvenilmeyen proje akışında izinsiz paket kurulumu, dosya yazımı ve ham test çıktısı aktarımı yoktur. Gerçek izole Docker doğrulaması yapılır. |
| Onay ve geri yükleme | MCP istemcisi ve motor | Ret, belirsizlik, eskimiş içerik, doğrulanmamış yedek ve tekrar kullanım durumları yazmadan sonlanır. Geçerli ve onaylı işlem tek kez tamamlanır. |
| Yeni dil ekleme | Dil adaptörü sahibi | Derleme ve paket kurma yetkileri test yetkilerinden ayrılır. Dil işçisi MCP ve Sonar sırlarını gereksiz yere almaz. Aynı veri, çıktı ve onay kontrolleri her adaptörde sınanır. |

Önceliklendirme için [üretim değerlendirmesi](PRODUCTION_READINESS_AUDIT.md) ve [geliştirme planı](DEVELOPMENT_ROADMAP.md) ile birlikte okunmalıdır.
