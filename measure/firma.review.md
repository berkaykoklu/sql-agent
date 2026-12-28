# Review of the new catalog

This page names closed columns. Do not send it to a model.

## Decide: open these columns?

They are closed now. If the agent must search or show them, add them to `open`.

- [ ] `cari.unvan`: text that can hold names or free words
- [ ] `stok.stok_adi`: text that can hold names or free words
- [ ] `stok.grup`: text that can hold names or free words
- [ ] `sube.sube_adi`: text that can hold names or free words
- [ ] `sube.bolge`: text that can hold names or free words

## Closed, because they look sensitive

Open one only if its values may go to the model provider.

- [ ] `personel.ad_soyad`: a person, contact data or a secret
- [ ] `personel.maas`: pay

## Check these guesses

Correct each wrong one. Then remove the words "not confirmed".

- [ ] cari.risk_limiti: Muhtemelen cari hesabın kredi risk üst sınırıdır; para birimi belirtilmemiştir.
- [ ] cari.aktif: 1 aktif, 0 pasif cari hesabı gösteriyor olabilir; geçmiş işlemleri dışlamak için tek başına kullanılmamalı.
- [ ] fatura.tur: S satış, I iade faturası olabilir.
- [ ] fatura.kur: Muhtemelen fatura dövizini TL'ye çevirmek için kullanılan kurdur; tutarın kurla çarpılacağı mı bölüneceği mi doğrulanmalı.
- [ ] fatura.iptal: 1 iptal, 0 iptal edilmemiş fatura olabilir; satış ve açık alacak filtreleri için anlamı doğrulanmalı.
- [ ] fatura_satir.miktar: Ölçü birimi muhtemelen stok.birim alanından gelir; farklı birimlerdeki miktarları doğrudan toplamayın.
- [ ] fatura_satir.birim_fiyat: Muhtemelen işlem anındaki fiyat fatura.doviz cinsinden burada tutulur; stok.liste_fiyati ile değiştirilmemeli.
- [ ] fatura_satir.iskonto_orani: 0, 5, 10 ve 15 muhtemelen yüzde puanıdır; SQLite'ta katsayı için 100.0'a bölün.
- [ ] hedef.hedef_tutar: Muhtemelen parasal bir satış hedefidir; para birimi ve gerçekleşen satışla aynı hesap esasına dayanıp dayanmadığı doğrulanmalı.
- [ ] personel.isten_cikis: Dolu değerler YYYY-MM-DD biçimindedir; boş değer çalışanın hâlâ görevde olduğu anlamına gelebilir.
- [ ] stok.liste_fiyati: Muhtemelen güncel liste fiyatıdır; geçmiş fatura tutarı için fatura_satir.birim_fiyat yerine kullanılmamalı.
- [ ] stok.kdv_orani: 1, 10 ve 20 muhtemelen yüzde puanıdır; geçmiş faturaya uygulanacak oranın burada saklanıp saklanmadığı doğrulanmalı.

## Open now

The agent can read these columns, and their values can go to the model provider. Close each one that must stay secret.

- [ ] `cari`: cari_id, il, sektor, kayit_tarihi, temsilci_id, risk_limiti, aktif
- [ ] `fatura`: fatura_no, cari_id, sube_kodu, tarih, vade_tarihi, tur, doviz, kur, iptal
- [ ] `fatura_satir`: fatura_no, satir_no, stok_id, miktar, birim_fiyat, iskonto_orani
- [ ] `hedef`: sube_kodu, donem, hedef_tutar
- [ ] `personel`: personel_id, sube_kodu, gorev, ise_giris, isten_cikis, yonetici_id
- [ ] `stok`: stok_id, birim, liste_fiyati, kdv_orani, pasif
- [ ] `sube`: sube_kodu
- [ ] `tahsilat`: tahsilat_id, fatura_no, tarih, tutar, yontem

## Questions for the company

Write each answer as one short sentence in `rules` of the catalog. The agent reads them before each question.

- [ ] Net satışa fatura.tur ve fatura.iptal hangi değer ve işaretlerle girer?
- [ ] Net satış KDV dahil mi raporlanır; fatura_satir.birim_fiyat bu hesapta KDV dahil mi kabul edilir?
- [ ] Açık alacağa fatura.tur ve fatura.iptal hangi değer ve işaretlerle girer?
- [ ] Açık alacakta tahsilat.tutar, faturanın KDV dahil tutarından mı düşülür?
- [ ] Açık alacak raporunda tahsilat.tarih rapor tarihinden sonraysa tahsilat dışlanır mı?
- [ ] tahsilat.tutar TL cinsinden mi, fatura.doviz cinsinden mi?
- [ ] fatura.doviz TL değilse TL'ye çevirmek için tutar fatura.kur ile çarpılır mı, bölünür mü?
- [ ] Geçmiş faturalarda fatura_satir.stok_id için stok.kdv_orani mı kullanılmalı, işlem tarihindeki oran mı?
- [ ] hedef.hedef_tutar hangi para birimindedir?
- [ ] hedef.donem için gerçekleşen satış hangi tarih alanına göre gruplanır: fatura.tarih, fatura.vade_tarihi veya tahsilat.tarih?

## PostgreSQL: give the login of the agent these rights only

```sql
GRANT SELECT ("cari_id", "il", "sektor", "kayit_tarihi", "temsilci_id", "risk_limiti", "aktif") ON "cari" TO agent_login;
GRANT SELECT ("fatura_no", "cari_id", "sube_kodu", "tarih", "vade_tarihi", "tur", "doviz", "kur", "iptal") ON "fatura" TO agent_login;
GRANT SELECT ("fatura_no", "satir_no", "stok_id", "miktar", "birim_fiyat", "iskonto_orani") ON "fatura_satir" TO agent_login;
GRANT SELECT ("sube_kodu", "donem", "hedef_tutar") ON "hedef" TO agent_login;
GRANT SELECT ("personel_id", "sube_kodu", "gorev", "ise_giris", "isten_cikis", "yonetici_id") ON "personel" TO agent_login;
GRANT SELECT ("stok_id", "birim", "liste_fiyati", "kdv_orani", "pasif") ON "stok" TO agent_login;
GRANT SELECT ("sube_kodu") ON "sube" TO agent_login;
GRANT SELECT ("tahsilat_id", "fatura_no", "tarih", "tutar", "yontem") ON "tahsilat" TO agent_login;
```
