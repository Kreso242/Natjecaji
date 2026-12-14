import json
import os
import re
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "podaci.json")
SEEN_FILE = os.path.join(BASE_DIR, "seen_links.json")

SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 587
EMAIL_SENDER = os.environ.get("ALERT_EMAIL_SENDER", "tvoj.email@gmail.com")
EMAIL_PASSWORD = os.environ.get("ALERT_EMAIL_PASSWORD", "")
EMAIL_RECEIVER = os.environ.get("ALERT_EMAIL_RECEIVER", "tvoj.email@gmail.com")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

SOURCES = [
    {
        "name": "Opcina Antunovac - Natjecaji",
        "region": "Antunovac",
        "category": "Lokalno",
        "url": "https://www.opcina-antunovac.hr/kategorija/natjecaji/",
    },
    {
        "name": "Opcina Antunovac - Novosti",
        "region": "Antunovac",
        "category": "Lokalno",
        "url": "https://www.opcina-antunovac.hr/kategorija/novosti/",
    },
    {
        "name": "PIA Antunovac - Novosti i pozivi",
        "region": "Antunovac",
        "category": "Lokalno",
        "url": "https://pia-antunovac.hr/",
    },
    {
        "name": "RODA Antunovac - Razvojna agencija",
        "region": "Antunovac",
        "category": "Lokalno",
        "url": "https://roda-antunovac.hr/",
    },
    {
        "name": "OBZ - Potpore u tijeku (aktivni pozivi)",
        "region": "OBZ",
        "category": "Zupanija",
        "url": "https://www.obz.hr/index.php/potpore/natjecaji-i-javni-pozivi-u-tijeku-potpore",
    },
    {
        "name": "OBZ - Oglasnik (Natjecaji i javni pozivi)",
        "region": "OBZ",
        "category": "Zupanija",
        "url": "https://www.obz.hr/index.php/oglasnik/natjecaji-i-javni-pozivi",
    },
    {
        "name": "FZOEU - Nacionalni javni pozivi i natjecaji",
        "region": "Drzavna",
        "category": "Energetska obnova",
        "url": "https://www.fzoeu.hr/hr/nacionalni-javni-pozivi-i-natjecaji/1367",
    },
    {
        "name": "FZOEU - Energetska obnova obiteljskih kuca",
        "region": "Drzavna",
        "category": "Energetska obnova",
        "url": "https://www.fzoeu.hr/hr/energetska-obnova-obiteljskih-kuca-7679/7679",
    },
    {
        "name": "MPGI - Stambeno zbrinjavanje i poticaji",
        "region": "Drzavna",
        "category": "Izgradnja i rekonstrukcija",
        "url": "https://mpgi.gov.hr/o-ministarstvu/djelokrug-50/programi-stambenog-zbrinjavanja/stambeno-zbrinjavanje-na-potpomognutim-podrucjima-16706/javni-pozivi-poticaji-i-potpore/16768",
    },
    {
        "name": "APN - Novosti i javni pozivi",
        "region": "Drzavna",
        "category": "Stambeni poticaji",
        "url": "https://apn.hr/",
    },
    {
        "name": "Sredisnji drzavni portal (gov.hr) - Stanovanje",
        "region": "Drzavna",
        "category": "Stambeni poticaji",
        "url": "https://gov.hr/hr/stanovanje-i-okolis/21",
    },
    {
        "name": "e-Savjetovanja (nacrti poziva unaprijed)",
        "region": "Drzavna",
        "category": "Najave i nacrti",
        "url": "https://esavjetovanja.gov.hr/ECon/Dashboard",
    },
    {
        "name": "031portal.hr",
        "region": "Portal",
        "category": "Slavonija vijesti",
        "url": "https://031portal.hr/",
    },
    {
        "name": "SiB.hr - Osijek i regija",
        "region": "Portal",
        "category": "Slavonija vijesti",
        "url": "https://sib.net.hr/vijesti/regija/",
    },
    {
        "name": "Glas Slavonije - Regija",
        "region": "Portal",
        "category": "Slavonija vijesti",
        "url": "https://www.glas-slavonije.hr/regija",
    },
    {
        "name": "Glas Slavonije - Osijek",
        "region": "Portal",
        "category": "Slavonija vijesti",
        "url": "https://www.glas-slavonije.hr/osijek",
    },
    {
        "name": "Osijek031.com - Vijesti",
        "region": "Portal",
        "category": "Slavonija vijesti",
        "url": "https://www.osijek031.com/",
    },
    {
        "name": "Slavonija.in - Vijesti",
        "region": "Portal",
        "category": "Slavonija vijesti",
        "url": "https://www.slavonija.in/",
    },
    {
        "name": "Baustela.hr - Energetska obnova kuca",
        "region": "Portal",
        "category": "Energetska obnova",
        "url": "https://baustela.hr/tag/19727/energetska-obnova-obiteljskih-kuca",
    },
    {
        "name": "ZGRADOnačelnik.hr",
        "region": "Portal",
        "category": "Energetska obnova",
        "url": "https://zgradonacelnik.hr/",
    },
    {
        "name": "Poslovni.hr - Nekretnine i graditeljstvo",
        "region": "Portal",
        "category": "Stambeni poticaji",
        "url": "https://www.poslovni.hr/nekretnine",
    },
]

# Grupa 1: tema (kuce, stanovanje, energetska obnova, nekretnine, gradnja/oprema)
TOPIC_KEYWORDS = [
    "obiteljsk",
    "kuc",
    "kuć",
    "stamben",
    "stanov",
    "energetsk",
    "obnov",
    "rekonstrukcij",
    "fotonapon",
    "solar",
    "mladim obiteljima",
    "nekretnin",
    "gradevinsk",
    "građevinsk",
    "toplin",
    "fasad",
    "krov",
    "dizalica",
    "prva nekretnina",
    "nasa slavonija",
    "naša slavonija",
    "stambeno pitanje",
    "stambenog pitanja",
]

# Grupa 2: natjecaj / poziv / potpora / prijava
CALL_KEYWORDS = [
    "natjecaj",
    "natječaj",
    "poziv",
    "javni poziv",
    "sufinancir",
    "poticaj",
    "potpor",
    "prijav",
    "rok",
    "sredstv",
    "subvenc",
    "bespovrat",
]

PORTAL_CALL_TERMS = [
    "natjecaj",
    "natječaj",
    "poziv",
    "javni poziv",
    "sufinancir",
    "poticaj",
    "potpor",
    "prijav",
    "rok",
]

CLOSED_PHRASES = [
    "zatvoren", "istekao", "isteklo", "obustavlja se", "obustavljen",
    "privremeno obustavljen", "iskoristena sredstva", "iskorištena sredstva",
    "utrosena sredstva", "utrošena sredstva", "arhiva", "arhivirano",
    "zakljucen", "zaključen",
]

IGNORE_URL_PARTS = [
    "/wp-login", "/feed", "mailto:", "tel:", "javascript:", "#",
    "/kontakt", "/o-nama", "/impressum", "/kolacici", "/pristupacnost",
    "/tag/", "/author/", "/kategorija/", "/rubrika/",
]


def load_seen_links():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_seen_links(links_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(links_set)), f, ensure_ascii=False, indent=2)


def matches_keywords(text, region=""):
    t = text.lower()
    has_topic = any(kw in t for kw in TOPIC_KEYWORDS)
    has_call = any(ck in t for ck in CALL_KEYWORDS)
    if not (has_topic and has_call):
        return False
    if region == "Portal" and not any(term in t for term in PORTAL_CALL_TERMS):
        return False
    return True


def extract_future_or_past_dates(text):
    matches = re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\.?", text)
    parsed = []
    for d, m, y in matches:
        try:
            dt = datetime(int(y), int(m), int(d))
            parsed.append(dt)
        except ValueError:
            continue
    return max(parsed) if parsed else None


def determine_status(title, body_text):
    combined = f"{title} {body_text}".lower()
    if any(phrase in combined for phrase in CLOSED_PHRASES):
        return "OBUSTAVLJENO / ISTEKLO", "Pronadena oznaka obustave, isteka ili arhive."

    deadline_match = re.search(
        r"(?:rok(?:\s+za\s+prijavu)?|do)\s*:?\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\.?",
        combined,
    )
    if deadline_match:
        d, m, y = map(int, deadline_match.groups())
        try:
            deadline_dt = datetime(y, m, d)
            if deadline_dt.date() < datetime.now().date():
                return "OBUSTAVLJENO / ISTEKLO", f"Rok {d:02d}.{m:02d}.{y}. je prosao."
            return "AKTIVNO", f"Rok prijave: {d:02d}.{m:02d}.{y}."
        except ValueError:
            pass

    latest_dt = extract_future_or_past_dates(body_text)
    if latest_dt and latest_dt.year < datetime.now().year - 1:
        return "OBUSTAVLJENO / ISTEKLO", f"Stariji datum u objavi ({latest_dt.strftime('%d.%m.%Y.')})."

    return "AKTIVNO", "Nema oznake obustave; provjeri tocan rok u objavi/PDF-u."


def fetch_article_details(url):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()
        text = " ".join(soup.get_text(" ", strip=True).split())
        return text[:6000]
    except Exception:
        return ""


def scrape_source(source):
    results = []
    try:
        resp = requests.get(source["url"], headers=HEADERS, timeout=15)
        resp.raise_for_status()
    except Exception as exc:
        print(f"[GRESKA] {source['name']}: {exc}")
        return results

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["header", "nav", "footer", "aside"]):
        tag.decompose()

    seen_on_page = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        full_url = urljoin(source["url"], href)

        if full_url in seen_on_page or full_url == source["url"]:
            continue
        if any(bad in full_url.lower() for bad in IGNORE_URL_PARTS):
            continue

        title = " ".join(a.get_text(" ", strip=True).split())
        if len(title) < 15 or len(title) > 220:
            continue

        seen_on_page.add(full_url)

        if not matches_keywords(title, source.get("region", "")):
            continue

        body_text = fetch_article_details(full_url)
        status, note = determine_status(title, body_text)
        dt = extract_future_or_past_dates(body_text)

        results.append({
            "id": abs(hash(full_url)) % 10**9,
            "title": title,
            "url": full_url,
            "source": source["name"],
            "region": source["region"],
            "category": source["category"],
            "status": status,
            "note": note,
            "date": dt.strftime("%Y-%m-%d") if dt else datetime.now().strftime("%Y-%m-%d"),
            "found_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        })

    print(f"[OK] {source['name']}: {len(results)} stavki")
    return results


def send_email_notification(new_items):
    if not EMAIL_PASSWORD or EMAIL_PASSWORD == "":
        print("[INFO] EMAIL_PASSWORD nije postavljen - preskacem slanje e-maila.")
        return

    lines = [
        f"Pronadeno je {len(new_items)} novih objava za natjecaje/obnovu/izgradnju:\n"
    ]
    for item in new_items:
        lines.append(f"- [{item['status']}] {item['title']}")
        lines.append(f"  Izvor: {item['source']} ({item['region']})")
        lines.append(f"  Napomena: {item['note']}")
        lines.append(f"  Link: {item['url']}\n")

    msg = MIMEMultipart()
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECEIVER
    msg["Subject"] = f"Novi natjecaji ({len(new_items)}) - Antunovac / OBZ / Drzava"
    msg.attach(MIMEText("\n".join(lines), "plain", "utf-8"))

    try:
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
            server.starttls()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            server.send_message(msg)
        print("[OK] E-mail obavijest poslana.")
    except Exception as exc:
        print(f"[GRESKA EMAIL] {exc}")


def main():
    seen_links = load_seen_links()
    unique_by_url = {}

    for src in SOURCES:
        for item in scrape_source(src):
            unique_by_url[item["url"]] = item

    all_items = list(unique_by_url.values())
    new_items = [item for item in all_items if item["url"] not in seen_links]

    for item in all_items:
        item["is_new"] = item["url"] not in seen_links
        seen_links.add(item["url"])

    all_items.sort(key=lambda x: x["date"], reverse=True)

    output = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total": len(all_items),
        "active_count": sum(1 for i in all_items if i["status"] == "AKTIVNO"),
        "items": all_items,
    }

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    save_seen_links(seen_links)
    print(f"[GOTOVO] Ukupno: {len(all_items)}, Novih: {len(new_items)}")

    if new_items:
        send_email_notification(new_items)


if __name__ == "__main__":
    main()
