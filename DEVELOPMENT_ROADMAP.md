# Geliştirme ve yayın yol haritası

16 Aralık 2026 · Refinery v3.5.0 · `173e0c8` · [Ana denetim](PRODUCTION_READINESS_AUDIT.md)

**İlk hedef**, doğru depodan kurulabilen, neyi taradığını açıkça belirten ve geçerli test kanıtı olmadan kullanıcı dosyalarına yazmayan bir Python sürümüdür. Şirket deposundaki kaynak yayını, analiz özelliği ve otomatik düzenleme için kararlar ayrı verilmelidir. Buradaki aşamalar plan önerisidir. Depoda hiçbir düzeltme uygulanmadı.

## Karar sırası

| Kilometre taşı | Önkoşul | Sorumlu rol | Çıkış koşulu |
|---|---|---|---|
| M0 · Kurumsal deneysel kaynak yayını | Paket ve güvenlik incelemesi | Ürün sahibi, yayın, güvenlik | Doğru kuruluş ve paket, lisans metni, özel ihbar, riskleri doğru anlatan belgeler, dağıtım farkı ve geçmiş taraması. Hassas bulguların açıklanma zamanı kararlaştırılmış. |
| M1 · Python analiz pilotu | M0 hazırlığı ile paralel geliştirilebilir | Platform, Sonar entegrasyonu | Güvenilir başlatma ve kapsam, sürümlü rapor, eksik taramaya geçer kararı verilmiyor. Gerçek desteklenen Sonar kurulumu üzerinde tekrarlandı. |
| M2 · Onaylı Python düzenleme | M1 ve aşağıdaki test, işlem ve güvenlik paketleri | Motor, güvenlik, QA | İnsan onayı, kaynak ve test kanıtı aynı sürüme bağlı. Her kesinti noktasında kurtarma doğrulandı. İzinsiz veri aktarımı ve ek yazma yok. |
| M3 · Sınırlı otomatik düzenleme | M2’nin pilot kayıtları | Motor, QA, ürün | Yalnız izinli profiller ve ilgili testi gerçekten geçen adaylar. Yeni hata, ağır bulgu, eksik kanıt ve değişmiş kapsamda otomatik uygulama yok. Kapatma ve geri dönüş provası başarılı. |
| M4 · Çok dilli salt analiz | M1 rapor sözleşmesi ve Python uyum testleri | Dil ve derleme ekibi | Python + JS/TS karma örneğinde bütün dosyaların durumu açıklanıyor. Eksik analizör tüm depoyu başarılı gösteremiyor. |
| M5 · Profil bazında düzenleme ve yaygınlaştırma | M2, M4 ve ilgili profilin gerçek araçları | Profil sahipleri | Her profil için gerçek derleme, API, test, veri ve onay kanıtı. Otomatik yazma için ayrıca M3 şartları geçerli. |

M0, bütün dillerin desteklenmesini beklemez. M1 veya M4, M2 ve M3'ün riskli araçlarını erişilebilir bırakan bir “salt analiz” etiketiyle duyurulmamalı. Böyle bir dağıtım hedeflenirse yazıcı araçların gerçekten kapalı olduğu araç listesi ve yetki testinde görülmeli.

## İş paketleri

Öncelikler iş sırasını gösterir. Önem dereceleri asıl raporlardadır. Süreler ekip kapasitesi ve altyapı bilinmediği için kişi-gün cinsinden yaklaşık geliştirme ve regresyon testi eforudur. Takvim sözü değildir. Çalışmaların bir kısmı aynı altyapıyı kullandığından satırlar doğrudan toplanmamalı.

| İş | Kimlikler | Teslim ve kabul deneyi | Efor |
|---|---|---|---:|
| P0-A · Yayın kimliği | REL-01, REL-02, REL-03, SEC-09 | Dağıtım sahibini doğrula. Hazırlanan paketi temiz profilde kur. Kaynak commit, sürüm, lisans, gerçek araçlar, destek kanalı, en az yetkili CI ve bağımlılık listesi kayda geçsin. | 4–8 |
| P0-B · Güvenilir başlatma | SEC-01, SEC-02, SEC-07, SEC-11, SEC-12, BUG-12 | Güvenilir konum ve süreç ortamı, izinli kökler, taşıma politikası ve hasarlı sanal ortam onarımı. Ret ve belirsizlik halinde dış çağrı ya da kaynak yazma başlamasın. | 6–12 |
| P0-C · Analiz kimliği ve kapsam | BUG-01, BUG-02, BUG-03, BUG-05, ARC-01, ARC-04 | Çalışma başına metadata, aynı anahtar için koordinasyon, bileşen ve sayfa bütünlüğü, tek dosya eşliği ve yetki tanısı. İki checkout ve 10.001 kayıt sınavı geçsin. | 7–13 |
| P0-D · Test sonucu kararı | TX-05, TX-06, TX-09, BUG-08, BUG-13, QA-01 | Parametreli tam test kimlikleri, toplama ve yürütme kanıtı, eksik çıktı, sıfır test, atlama, altyapı ve temizlik ayrımı. Aynı klasördeki kullanıcı testi daima yürüsün. | 6–12 |
| P0-E · Dosya bütünlüğü | TX-01, TX-02, TX-03, TX-07, TX-10, SEC-06 | İşletim sistemi kilidi, güvenilir yedek kaydı, ham bayt özeti, ön doğrulama, çatışma ve kesintide devam. Bozuk ikinci dosyada sıfır yazma, harici düzenlemede veri kaybı olmamalı. | 10–20 |
| P0-F · Onay yaşam döngüsü | TX-04, ARC-02, SEC-02, SEC-08 | Karar, kapsam, öneri ve sonuç aynı kimliğe bağlı olsun. İptal/süre sonu/tekrar güvenli işlensin. Ek test kaydı hatasında ana sonucun ve yedek kimliğinin kaybolmadığını göster. | 6–12 |
| P0-G · Aday kabulü | BUG-04, BUG-06, BUG-07, LAN-01, LAN-02, LAN-03, SEC-03 | Gerekli API ve yorumlar korunuyor. Derlenmeyen veya kısmi yanıt reddediliyor. Eşit ceza ve kötüleşen dosyalar için açık karar var. Aynı denetim ilk öneride ve onayda çalışıyor. | 8–15 |
| P0-H · Veri ve çalışma ortamı | SEC-04, SEC-05, SEC-10 | Hassas işaretleri log/istem/MCP'de izle. Süzülmemiş hata aktarımını, denetimsiz kurulumu ve sınırsız çıktı toplamayı engelle. Gerçek Docker ile UID, ağ, disk ve kaynak testi yap. | 7–14 |
| P1-A · Kurulum ve uyumluluk | BUG-09, BUG-10, BUG-11, LAN-06, LAN-07, QA-02 | Bozuk ayar ve kodlama, uzun yollar, tire, virgül, uzantı ve gerçek CLI sözleşmesi. Ayrı geçici projelerde tekrar çalışır entegrasyon örnekleri. | 5–10 |
| P1-B · Maliyet ve ölçek | TX-08, LAN-04, LAN-05, ARC-03 | Hedef açlığını, geçersiz import denemelerini ve derin graf hatasını gider. Çağrı, süre, token tahmini ve çalışma dizini bütçelerini göster. 10/200/1.100 dosyada kontrollü ölç. | 6–12 |
| P2-A · Python profil sözleşmesi | [Dil tasarımı](MULTILANGUAGE_DESIGN.md), tüm LAN kayıtları | Mevcut adı ve dış arayüzleri koruyarak dil, tarayıcı, test profillerini ayır. Aynı girdide açıklanmamış rapor farkı sıfır olsun. | 8–15 |
| P2-B · İlk karma analiz | ARC-01, ARC-02, BUG-03, LAN-04 | Python + TS, iki aynı isimli paket, paylaşılan şema, eksik analizör ve yinelenen tarama testleri. Kökler arası birleştirme ve kısmi sonuç doğrulansın. | 8–16 |
| P2-C · JS/TS incelemeli düzeltme | M2 kontrolleri, SEC-03/05, LAN-01/02 | Node ve paket kilidi, uygun ESM/CJS/TS çözümü, tip kontrolü, dışa aktarım, Jest veya Vitest, iki kökü etkileyen değişiklik. | 15–30 |

Özel dil araçlarının, ticari analizörlerin, lisanslı koşucuların veya kurumsal güvenlik onaylarının temin süresi dahil değildir. Diğer profiller için ilk iki pilot ölçülmeden toplam süre vermek güvenilir olmaz.

## İlk iki teslim dilimi

**İlk dilim.** QA, TX-05/06/09 ve BUG-01/03/04 karşı örneklerini geçici dizinlere taşısın. Motor ekibi TX-02/03/10 için kontrollü arıza noktaları ve bayt manifesti hazırlasın. Yayın ekibi M0 paket içeriğini ve kuruluş kaynak adresini doğrulasın. Güvenlik ekibi izinli kök, model aktarımı ve bağımlılık politikası üzerinde karar versin. Bu işler aynı anda yürüyebilir.

**İkinci dilim.** M1 sonucu, tek bir desteklenen gerçek Sonar sürümünde kontrol projesiyle doğrulansın. Test kanıtı, yedek kurtarma ve insan onayı tek geçici Python projesinde birleştirilsin. Önceki sürümde başarısız olan her karşı örneğin yeni sürümde beklenen duruma dönmesi gösterilsin. İlgili müşteri platformunda gerçek eklenti kurulumunu doğrulamadan destek tablosuna “tam” yazılmasın.

## Test ve dağıtım düzeni

| Tetikleyici | Zorunlu çıktı önerisi | Sınır |
|---|---|---|
| Dış katkı PR'ı | Mevcut üç OS birim işi, çevrimdışı gerçek pytest örnekleri, MCP stdio, paket yapısı, hassas günlük işaretleri ve sözleşme testleri | Gerçek servis sırları ve yetkili dağıtım işleri yok |
| Güvenilir ana dal | Geçici sunucu ve ayrı proje anahtarıyla tarayıcı/CE/API, gerçek Linux Docker çalışma politikası, kurulum ve yükseltme | Her iş için ayrı veri, bütçe ve temizlik kaydı |
| Sürüm adayı | Destek sözü verilen her platformda temiz kurulum, kontrollü onay/ret, kesinti provası, yedek doğrulaması, bileşen listesi ve özetli artefakt | Sabitlenmiş sürüm, gerçek müşteri kodu yerine izinli örnekler. Gerçek model denemeleri ayrı, düşük bütçeli ve sahipli. |
| Yeni dil veya araç sürümü | Geçen ve başarısız örnek, desteklenmeyen özellik, yanlış dil/rol, API kırılması, eksik araç ve karma proje | Başarılı analiz otomatik olarak yazma yetkisi vermez |

## Geri dönüş ve işletim

1. Bir önceki doğrulanmış paketi ve bağımlılık özetlerini saklayın. Yeni kurulum eski öneri veya yedekleri değiştirmeden önce okuma uyumluluğu sınansın.
2. Pilot dağıtımda analiz, öneri ve yazma yetkilerini ayrı kapatılabilir yapın. Bugünkü sürümde bunların tümünü kapsayan tek bir güvenli kip bulunmuyor. Mevcut kurulumda doğrudan yazma gereken pilotları yalnız atılabilir kopyada yapın.
3. Yanlış yazma veya belirsiz geri almada yeni yazmaları durdurun. Mevcut dosyaları ve yedeği koruyun. Beklenen ve bulunan özetleri karşılaştırmadan başka geri yükleme başlatmayın. Çatışmaları kullanıcıya gösterin. Önceki pakete dönmenin kullanıcı dosyalarını veya Sonar geçmişini otomatik düzeltmeyeceğini belirtin.
4. İzin verilen ölçümler çalışma başına analiz edilen/beklenen dosya, bilinmeyen issue sayısı, çağrı ve test sayıları, süre dağılımı, geri alma, çatışma, temizlik ve kota nedeniyle durma sayılarıdır. Ham kaynak, tam yol, sır, istem ve ham test metnini telemetriye eklemeyin. Gerçek token sayısı mevcut değilse karakter tahminini etiketleyin.
5. Bir tek doğrulanmış izinsiz yazma, kayıp veri, kaybolan yeni test hatası veya eksik taramadan olumlu karar, etkilenen özelliğin dağıtımını durdurma gerekçesidir. Performans sınırları pilotun ölçümlerine göre belirlenmeli. Bu denetimde üretim gecikmesi veya maliyet hedefi varsayılmadı.

[Hata örnekleri](BUG_REPORT.md) · [Güvenlik](SECURITY_AUDIT.md) · [Test kapsamı](TEST_GAP_ANALYSIS.md) · [Mimari](ARCHITECTURE_REVIEW.md) · [Dil profilleri](MULTILANGUAGE_DESIGN.md)
