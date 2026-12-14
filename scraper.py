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

# Postavke e-mail obavijesti (preporuka: Gmail App Password, ne obicna lozinka)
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
        "url": "