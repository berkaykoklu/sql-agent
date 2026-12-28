"""Make firma.sqlite: an invented Turkish wholesaler. All rows come from a random generator, so it has no personal data.

    PYTHONPATH=. uv run python eval/firma/make_firma.py firma.sqlite
"""
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE sube (sube_kodu TEXT PRIMARY KEY, sube_adi TEXT, bolge TEXT);
CREATE TABLE personel (personel_id INTEGER PRIMARY KEY, ad_soyad TEXT, sube_kodu TEXT REFERENCES sube(sube_kodu), gorev TEXT,
  ise_giris TEXT, isten_cikis TEXT, yonetici_id INTEGER REFERENCES personel(personel_id), maas REAL);
CREATE TABLE cari (cari_id INTEGER PRIMARY KEY, unvan TEXT, il TEXT, sektor TEXT, kayit_tarihi TEXT,
  temsilci_id INTEGER REFERENCES personel(personel_id), risk_limiti REAL, aktif INTEGER);
CREATE TABLE stok (stok_id INTEGER PRIMARY KEY, stok_adi TEXT, grup TEXT, birim TEXT, liste_fiyati REAL, kdv_orani INTEGER, pasif INTEGER);
CREATE TABLE fatura (fatura_no TEXT PRIMARY KEY, cari_id INTEGER REFERENCES cari(cari_id), sube_kodu TEXT REFERENCES sube(sube_kodu),
  tarih TEXT, vade_tarihi TEXT, tur TEXT, doviz TEXT, kur REAL, iptal INTEGER);
CREATE TABLE fatura_satir (fatura_no TEXT REFERENCES fatura(fatura_no), satir_no INTEGER, stok_id INTEGER REFERENCES stok(stok_id),
  miktar INTEGER, birim_fiyat REAL, iskonto_orani INTEGER, PRIMARY KEY (fatura_no, satir_no));
CREATE TABLE tahsilat (tahsilat_id INTEGER PRIMARY KEY, fatura_no TEXT REFERENCES fatura(fatura_no), tarih TEXT, tutar REAL, yontem TEXT);
CREATE TABLE hedef (sube_kodu TEXT REFERENCES sube(sube_kodu), donem TEXT, hedef_tutar REAL, PRIMARY KEY (sube_kodu, donem));
"""
# only for the reference queries; the agent never sees them
HELPERS = """
CREATE INDEX i_tahsilat ON tahsilat (fatura_no);
CREATE TABLE v_satir AS SELECT f.*, s.stok_id, s.miktar,
  s.miktar * s.birim_fiyat * (1 - s.iskonto_orani / 100.0) * f.kur AS tl,
  CASE f.tur WHEN 'I' THEN -1 ELSE 1 END * s.miktar * s.birim_fiyat * (1 - s.iskonto_orani / 100.0) * f.kur AS ciro
  FROM fatura f JOIN fatura_satir s ON s.fatura_no = f.fatura_no WHERE f.iptal = 0;
CREATE TABLE v_fatura AS SELECT v.fatura_no, v.cari_id, v.sube_kodu, v.tarih, v.vade_tarihi, v.doviz, sum(v.tl) AS tl,
  sum(v.tl * (1 + k.kdv_orani / 100.0)) - coalesce((SELECT sum(tutar) FROM tahsilat t WHERE t.fatura_no = v.fatura_no), 0) AS kalan
  FROM v_satir v JOIN stok k ON k.stok_id = v.stok_id WHERE v.tur = 'S' GROUP BY v.fatura_no;
CREATE INDEX i_fatura ON v_fatura (cari_id);
"""
SUBELER = [("ANK1", "Ankara Ostim", "İç Anadolu", 15), ("IST1", "İstanbul İkitelli", "Marmara", 24), ("IST2", "İstanbul Şişli", "Marmara", 14),
           ("BUR1", "Bursa Nilüfer", "Marmara", 11), ("IZM1", "İzmir Bornova", "Ege", 13), ("DNZ1", "Denizli Çınar", "Ege", 6),
           ("ADN1", "Adana Seyhan", "Akdeniz", 8), ("ANT1", "Antalya Kepez", "Akdeniz", 7), ("TRB1", "Trabzon Ortahisar", "Karadeniz", 5)]
ILLER = {"İstanbul": 30, "Ankara": 14, "İzmir": 12, "Bursa": 9, "Adana": 6, "Antalya": 6, "Denizli": 5, "Trabzon": 4, "Şanlıurfa": 4,
         "Isparta": 3, "Iğdır": 2, "Çanakkale": 3, "Muğla": 2}
SEKTOR = {"gıda": 30, "otel": 18, "restoran": 24, "market": 20, "okul": 8}
GRUPLAR = {  # name: (unit, VAT, lowest price, highest price, products)
    "Kuru Gıda": ("kg", 1, 25, 140, ["Pirinç Osmancık", "Kırmızı Mercimek", "Nohut Koçbaşı", "Bulgur Pilavlık", "Kuru Fasulye", "Un Tip 550"]),
    "İçecek": ("koli", 10, 90, 420, ["Çay Rize Dökme", "Filtre Kahve", "Maden Suyu", "Vişne Suyu", "Ayran 200 ml", "Şalgam Acılı"]),
    "Süt Ürünleri": ("kg", 1, 60, 480, ["Beyaz Peynir", "Kaşar Peyniri", "Tereyağı", "Süzme Yoğurt", "Lor Peyniri"]),
    "Temizlik": ("adet", 20, 45, 360, ["Bulaşık Deterjanı 5 L", "Çamaşır Suyu 5 L", "Yüzey Temizleyici", "Sıvı Sabun 5 L", "Çöp Torbası Jumbo"]),
    "Ambalaj": ("paket", 20, 30, 260, ["Streç Film", "Alüminyum Folyo", "Karton Bardak", "Kağıt Peçete", "Köpük Tabak"]),
}
ADLAR = ["Ayşe", "Mehmet", "Zeynep", "Emre", "Elif", "Murat", "Gül", "Onur", "Selin", "Kerem", "İpek", "Tolga", "Derya", "Barış", "Çiğdem", "Umut", "Şule", "Kaan", "Işıl", "Ömer"]
SOYADLAR = ["Yılmaz", "Kaya", "Demir", "Çelik", "Şahin", "Öztürk", "Aydın", "Arslan", "Doğan", "Koç", "Işık", "Güneş", "Tekin", "Polat", "Özkan", "Ünal", "Bulut", "Çetin"]
ILK = ["Yıldız", "Anadolu", "Güven", "Bereket", "Çınar", "Özlem", "Doğuş", "Marmara", "Işık", "Şafak", "Pınar", "Uğur", "Ege", "Kardelen", "Zirve", "Lale", "Defne", "Kuzey", "Gökkuşağı", "Hilal"]
EK = {"gıda": "GIDA SAN. TİC. LTD. ŞTİ.", "otel": "OTELCİLİK A.Ş.", "restoran": "RESTORAN İŞLETMELERİ LTD. ŞTİ.", "market": "MARKETÇİLİK A.Ş.",
      "okul": "EĞİTİM KURUMLARI A.Ş."}
START, TODAY = date(2025, 1, 1), date(2026, 9, 14)


def upper(text: str) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper()


def pick(rng: random.Random, weights: dict):
    return rng.choices(list(weights), list(weights.values()))[0]


def make(path: Path, helpers: bool = False) -> None:
    rng = random.Random(11)
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO sube VALUES (?, ?, ?)", [s[:3] for s in SUBELER])
    weight = {s[0]: s[3] for s in SUBELER}

    def day(first: date, last: date) -> date:
        return first + timedelta(days=int(rng.random() * ((last - first).days + 1)))

    names = [f"{a} {s}" for a in ADLAR for s in SOYADLAR]
    rng.shuffle(names)
    staff: list[tuple] = [(1, names.pop(), "IST1", "genel müdür", "2012-03-01", None, None, 185000.0)]
    sellers: dict[str, list[int]] = {}
    for code, people in weight.items():
        manager = len(staff) + 1
        left = "2026-07-31" if code == "TRB1" else None  # this branch has no manager now
        staff.append((manager, names.pop(), code, "şube müdürü", day(date(2013, 1, 1), date(2020, 12, 31)).isoformat(), left, 1, 98000.0))
        for i in range(3 + people // 3):
            hired = day(date(2016, 1, 1), date(2026, 8, 31))
            gone = day(max(hired, START), date(2026, 9, 10)) if i > 1 and rng.random() < 0.22 else None
            role = "satış temsilcisi" if i % 3 != 2 else rng.choice(["depo görevlisi", "muhasebe uzmanı"])
            staff.append((len(staff) + 1, names.pop(), code, role, hired.isoformat(), gone and gone.isoformat(), manager, round(38000 + rng.random() * 40000, -2)))
            if role == "satış temsilcisi":
                sellers.setdefault(code, []).append(len(staff))
    conn.executemany("INSERT INTO personel VALUES (?, ?, ?, ?, ?, ?, ?, ?)", staff)

    products: list[tuple] = []
    for grup, (birim, kdv, low, high, items) in GRUPLAR.items():
        for item in items:
            products.append((len(products) + 1, item, grup, birim, round(low + rng.random() * (high - low), 2), kdv, int(rng.random() < 0.08)))
    products += [(len(products) + 1, "Zeytinyağı Riviera 5 L", "Kuru Gıda", "adet", 1190.0, 1, 0), (len(products) + 2, "Hurma Medine", "Kuru Gıda", "kg", 385.0, 1, 0),
                 (len(products) + 3, "Endüstriyel Kahve Makinesi", "İçecek", "adet", 28500.0, 20, 1)]  # the last two were never sold
    conn.executemany("INSERT INTO stok VALUES (?, ?, ?, ?, ?, ?, ?)", products)
    sold = {p: 0.4 + rng.random() ** 2 * 3 for p in products[:-2]}

    customers, branch, seen = [], {}, set()
    for c in range(1, 421):
        sektor = pick(rng, SEKTOR)
        name = "Yıldız" if c == 1 else rng.choice(ILK)
        sektor = "gıda" if c == 1 else sektor
        unvan = f"{upper(name)} {EK[sektor]}"
        il = pick(rng, ILLER)
        if unvan in seen:
            unvan = f"{upper(name)} {upper(il)} {EK[sektor]}"
        while unvan in seen:
            unvan = f"{upper(name)} {upper(rng.choice(SOYADLAR))} {EK[sektor]}"
        seen.add(unvan)
        near = [s[0] for s in SUBELER if s[1].startswith(il)]
        branch[c] = rng.choice(near) if near else pick(rng, weight)
        joined = day(date(2019, 1, 1), date(2024, 12, 31)) if rng.random() < 0.7 else day(START, date(2026, 9, 5))
        customers.append((c, unvan, il, sektor, joined.isoformat(), rng.choice(sellers[branch[c]]),
                          rng.choice([100, 150, 250, 400, 600, 1000]) * 1000.0, int(c == 1 or rng.random() < 0.86)))
    conn.executemany("INSERT INTO cari VALUES (?, ?, ?, ?, ?, ?, ?, ?)", customers)

    size = {c[0]: 0.15 + rng.random() ** 4 * 6 for c in customers}
    stopped = {c[0] for c in customers if c[0] != 1 and rng.random() < 0.12}  # these buy nothing after February 2026
    silent = {c[0] for c in customers if c[4] > "2026-01-01" and rng.random() < 0.35}
    buyers = [c for c in customers if c[0] not in silent]
    payment = 0
    monthly: dict[tuple[str, str], float] = {}
    for n in range(1, 8201):
        buyer = rng.choices(buyers, [size[b[0]] for b in buyers])[0]
        first = max(START, date.fromisoformat(buyer[4]))
        last = date(2026, 2, 28) if buyer[0] in stopped else TODAY - timedelta(days=1)
        if first > last:
            continue
        when = day(first, last)
        tur = "I" if rng.random() < 0.07 else "S"
        doviz = pick(rng, {"TRY": 84, "USD": 9, "EUR": 7})
        months = (when - START).days / 30
        kur = {"TRY": 1.0, "USD": round(35.3 + months * 0.45 + rng.random() * 0.3, 4), "EUR": round(36.8 + months * 0.62 + rng.random() * 0.3, 4)}[doviz]
        due = when + timedelta(days=rng.choice([0, 30, 30, 45, 60, 90]))
        iptal = int(rng.random() < 0.05)
        code = branch[buyer[0]] if rng.random() < 0.93 else pick(rng, weight)
        no = f"{'IAD' if tur == 'I' else 'SAT'}{when.year}{n:06d}"
        conn.execute("INSERT INTO fatura VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (no, buyer[0], code, when.isoformat(), due.isoformat(), tur, doviz, kur, iptal))
        net = gross = 0.0
        chosen: list[tuple] = []
        while len(chosen) < pick(rng, {1: 25, 2: 30, 3: 25, 5: 20}):
            if (p := rng.choices(list(sold), list(sold.values()))[0]) not in chosen:
                chosen.append(p)
        for line, p in enumerate(chosen, 1):
            quantity = 1 + int(rng.random() ** 2 * (8 if tur == "I" else 60))
            price = round(p[4] * (0.82 + months * 0.012) / kur, 2)
            discount = pick(rng, {0: 60, 5: 20, 10: 15, 15: 5})
            conn.execute("INSERT INTO fatura_satir VALUES (?, ?, ?, ?, ?, ?)", (no, line, p[0], quantity, price, discount))
            amount = quantity * price * (1 - discount / 100) * kur
            net, gross = net + amount, gross + amount * (1 + p[5] / 100)
        if iptal:
            continue
        key = (code, when.strftime("%Y%m"))
        monthly[key] = monthly.get(key, 0.0) + (-net if tur == "I" else net)
        if tur == "S":
            late = 0 if rng.random() < 0.45 else int(rng.random() ** 2 * 110)
            parts = [1.0] if rng.random() < 0.8 else [0.5, 0.5] if rng.random() < 0.7 else [0.4]
            for i, share in enumerate(parts):
                paid = due + timedelta(days=late + 20 * i - (3 if late == 0 else 0))
                if paid < TODAY and rng.random() > 0.04:
                    payment += 1
                    conn.execute("INSERT INTO tahsilat VALUES (?, ?, ?, ?, ?)",
                                 (payment, no, max(paid, when).isoformat(), round(gross * share, 2),
                                  pick(rng, {"havale": 55, "kredi kartı": 20, "çek": 18, "nakit": 7})))
    for code in weight:
        for year, month in [(y, m) for y in (2025, 2026) for m in range(1, 13)]:
            usual = monthly.get((code, f"{year}{month:02d}"), 0.0) if (year, month) < (2026, 9) else monthly[code, "202608"]
            conn.execute("INSERT INTO hedef VALUES (?, ?, ?)", (code, f"{year}{month:02d}", round(usual * (0.8 + rng.random() * 0.45), -3)))
    if helpers:
        conn.executescript(HELPERS)
    conn.commit()
    conn.close()


if __name__ == "__main__":
    make(Path(sys.argv[1]))
