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

- [ ] cari.risk_limiti: Cari hesabın risk üst sınırı olarak yorumlanabilir; para birimi belirtilmemiştir.
- [ ] cari.aktif: Muhtemelen 1 aktif, 0 pasif hesabı gösterir; bu alanın geçmiş faturaları kapsam dışı bıraktığı varsayılmamalıdır.
- [ ] fatura.tur: S muhtemelen satış, I iade demektir; tutarların işareti kodlardan tek başına anlaşılamaz.
- [ ] fatura.kur: Fatura satırlarının para birimi dönüşümünde kullanılacak katsayı olarak yorumlanabilir; TRY'ye dönüşümde çarpılacağı mı bölüneceği mi belirtilmemiştir.
- [ ] fatura.iptal: Muhtemelen 1 iptal edilmiş, 0 iptal edilmemiş faturayı gösterir; iptal edilen faturaların gerçekleşen satıştan çıkarılması beklenir.
- [ ] fatura_satir.miktar: Ölçü birimi stok.birim alanından alınır; farklı birimlerdeki miktarları dönüşüm yapmadan toplamayın.
- [ ] fatura_satir.birim_fiyat: Satır hesabında stok.liste_fiyati yerine faturada saklanan bu fiyatın kullanılması beklenir; fiyatın KDV dahil olup olmadığı ve para birimi doğrulanmalıdır.
- [ ] fatura_satir.iskonto_orani: Muhtemelen yüzde puanı olarak tutulur: 0 iskonto yok, 5 %5, 10 %10, 15 %15.
- [ ] stok.kdv_orani: Muhtemelen yüzde puanı olarak tutulur: 1 %1, 10 %10, 20 %20. Fatura satırı bu orana stok_id üzerinden erişir; oranın geçmiş işlemler için de geçerli olduğu doğrulanmalıdır.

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

Write each answer in the description of the table.

- [ ] fatura.tur için hangi kod satıştır, hangi kod iadedir?
- [ ] İade satırlarında fatura_satir.miktar × fatura_satir.birim_fiyat zaten negatif midir, yoksa işaret fatura.tur üzerinden mi uygulanır?
- [ ] fatura.iptal = 1 olan faturalar rapor toplamlarından çıkarılmalı mı?
- [ ] fatura_satir.birim_fiyat, stok.kdv_orani ile hesaplanan KDV'yi zaten içeriyor mu?
- [ ] Geçmiş faturaların KDV hesabında stok.kdv_orani mı, işlem tarihindeki başka bir oran mı kullanılmalı?
- [ ] fatura_satir.birim_fiyat, fatura.doviz cinsinden mi saklanır?
- [ ] fatura.doviz cinsindeki tutarı TRY'ye çevirmek için fatura.kur ile çarpmak mı, bölmek mi gerekir?
- [ ] tahsilat.tutar TRY cinsinden mi, fatura.doviz cinsinden mi saklanır?
- [ ] hedef.hedef_tutar hangi gerçekleşen ölçüyle karşılaştırılmalı: iskonto sonrası KDV hariç satış, KDV dahil satış, yoksa tahsilat.tutar toplamı mı?
- [ ] hedef.hedef_tutar hangi para biriminde tutulur?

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
