"""Ask the real model questions in four languages, and count the answers in a different language.

    PYTHONPATH=. uv run --env-file .env python scripts/check_language.py --out language.jsonl

Each question is asked alone, and after a question in a different language. Cost: about $0.03.
"""
import argparse
import json
import re
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from demo.make_demo import make
from sqlagent.agent import agent, dates_agree
from sqlagent.catalog import load
from sqlagent.db import Database
from sqlagent.model import LUNA

WORDS = {  # words that a sentence needs, and that the other languages do not have
    "en": "the of with and from is are for by all each only no not has have does as to in that count counts",
    "tr": "ve ile bir bu için tüm her olan olarak en göre arasındaki yalnızca yok değil bulunmuyor istediniz sayıyorum hesaplıyorum buluyorum sayısını toplam",
    "de": "der die das und mit von ist sind für nach alle jede nur nicht kein keine ich zähle als den dem werden wird zum",
    "nl": "het een van en met niet geen er zijn alle voor welke ik naar",
    "es": "el la los las y con de es son para por todos cada solo del una un que cuento calculo como no al quien más",
}
QUESTIONS = {
    "en": ["Which city has the most business customers?", "What are the email addresses of our customers in Berlin?",
           "How many orders did we get last month?", "What is the average price of our products?",
           "Which product is returned most often?", "Show the revenue by category.", "How many customers live in Istanbul?",
           "What is the best channel?", "Which supplier delivers our shoes?", "How many active customers do we have?",
           "List the 5 most expensive products.", "How many orders came from Ankara this year?", "Who is our best customer?",
           "What share of orders is cancelled?", "Orders by city", "What is the profit of each product?"],
    "tr": ["En çok sipariş hangi şehirden geliyor?", "Geçen ay kaç sipariş aldık?", "Müşterilerin telefon numaraları neler?",
           "Kategorilere göre ciro nedir?", "En iyi müşterimiz kim?", "Kaç aktif müşterimiz var?", "En pahalı 5 ürün",
           "Iptal edilen siparislerin orani ne kadar?"],
    "de": ["Wie viele Bestellungen hatten wir im letzten Monat?", "Welche Stadt hat die meisten Kunden?",
           "Wer ist unser bester Kunde?", "Welcher Lieferant liefert unsere Schuhe?"],
    "es": ["¿Cuántos pedidos recibimos el mes pasado?", "¿Qué ciudad tiene más clientes?", "¿Quién es nuestro mejor cliente?",
           "¿Qué proveedor entrega nuestros zapatos?"],
}
BEFORE = {"en": ("Geçen ay kaç müşteri kaydoldu?", "SELECT count(*) FROM customers WHERE signup_date BETWEEN '2026-05-01' AND '2026-05-31'"),
          "other": ("How many products do we have?", "SELECT count(*) FROM products")}


def language(text: str) -> str:
    """The language with the most of its words in the text; "?" when no language wins."""
    text = re.sub(r"['\"“‘][^'\"”’]*['\"”’]", "", text)  # a name or a word of the data
    if re.search("[ığşİĞŞ]", text):
        return "tr"
    found = Counter(re.findall(r"\w+", text.replace("İ", "i").lower()))
    score = {name: sum(found[w] for w in set(words.split())) for name, words in WORDS.items()}
    best, second = sorted(score, key=score.__getitem__, reverse=True)[:2]
    return best if score[best] > score[second] else "?"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--language", choices=QUESTIONS, action="append", help="default: all")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    client = LUNA.client()
    with tempfile.TemporaryDirectory() as folder:
        make(Path(folder) / "shop.sqlite")
        shop = Database.sqlite(Path(folder) / "shop.sqlite", load(Path(__file__).parent.parent / "demo" / "shop.json"))

        def one(item):
            wanted, question, earlier = item
            r = agent(client, question, "", shop, today=date(2026, 6, 15), earlier=earlier)
            lines = [*r.reading, *([r.no_answer] if r.no_answer else [])]
            return {"wanted": wanted, "question": question, "earlier": bool(earlier), "lines": lines, "sql": r.sql,
                    "found": [language(line) for line in lines], "dates_agree": dates_agree(r.reading, r.sql) or not r.sql, "cost": r.cost}

        items = [(name, q, earlier) for name, questions in QUESTIONS.items() if name in (args.language or QUESTIONS)
                 for q in questions * args.repeat
                 for earlier in ([], [BEFORE.get(name, BEFORE["other"])])]
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(one, items))
    args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results))
    for r in results:
        if "?" in r["found"]:
            print("? please read:", r["wanted"], r["question"], "=>", " | ".join(r["lines"]))
    wrong = [r for r in results if set(r["found"]) - {r["wanted"], "?"}]
    for r in wrong:
        print(r["wanted"], r["question"], "=>", " | ".join(r["lines"]))
    print(f"{len(wrong)} of {len(results)} answers have a different language; {sum(not r['lines'] for r in results)} have no text; "
          f"{sum(not r['dates_agree'] for r in results)} with other dates; cost ${sum(r['cost'] for r in results):.4f}")


if __name__ == "__main__":
    main()
