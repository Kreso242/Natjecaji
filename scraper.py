import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Konfiguracija i putanje
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_JSON_PATH = Path(os.getenv("OUTPUT_JSON_PATH", BASE_DIR / "podaci.json"))
SEEN_LINKS_PATH = Path(os.getenv("SEEN_LINKS_PATH", BASE_DIR / "seen_links.json"))
CUSTOM_LINKS_URL = os.getenv("CUSTOM_LINKS_URL", "").strip()
CUSTOM_LINKS_TOKEN = os.getenv("CUSTOM_LINKS_TOKEN", "").strip()

CURRENT_YEAR = 2026
MIN_ALLOWED_YEAR = 2026
QUESTIONABLE_AFTER_DAYS = 35

REQUEST_TIMEOUT = 15
MAX_ITEMS_PER_SOURCE = 25
MAX_BODY_FETCHES_PER_RUN = 40

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "hr-HR,hr;q=0.9,en;q=0.7",
}

# Prilagodi popis izvora svojim stvarnim URL-ovima i vrstama ("institution" | "portal")
SOURCES: list[dict[str, str]] = [
    {"name": "FZOEU", "url": "https://www.fzoeu.hr/hr/natjecaji", "type": "institution"},
    {"name": "MPGI", "url": "https://mpgi.gov.hr/natjecaji-i-javni-pozivi/80", "type": "institution"},
    {"name": "APN", "url": "https://apn.hr/novosti", "type": "institution"},
    {"name": "OBŽ", "url": "https://www.obz.hr/index.php/natjecaji", "type": "institution"},
    {"name": "Općina Antunovac", "url": "https://www.opcina-antunovac.hr/", "type": "institution"},
    {"name": "Portal primjer", "url": "https://www.index.hr/vijesti", "type": "portal"},
]


# ---------------------------------------------------------------------------
# Modeli podataka
# ---------------------------------------------------------------------------

@dataclass
class SourceItem:
    title: str
    url: str
    source_name: str
    source_type: str = "institution"  # "institution" | "portal" | "custom"
    summary: str = ""
    body_text: str = ""
    raw_date: str | None = None
    status_code: int | None = None
    is_custom: bool = False


@dataclass
class FilterResult:
    passed: bool
    score: float
    reason: str
    tags: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Filteri, bodovanje i provjera neispravnih / greška stranica
# ---------------------------------------------------------------------------

_ERROR_RE = re.compile(
    r"("
    r"\bgre[šs]k[aeuoi]?\b|\bpogre[šs]k[aeuoi]?\b|\berror\b|"
    r"\b40[0-9]\b|\b50[0-9]\b|"
    r"nije\s+prona[đd]en[aoe]?|ne\s+postoj[ei]|nije\s+dostupn[aoe]?|"
    r"sadr[žz]aj\s+(je\s+)?(uklonjen|obrisan|nedostupan)|stranica\s+ne\s+radi"
    r")",
    re.IGNORECASE,
)

_NOISE_RE = re.compile(
    r"("
    r"\b(nogomet\w*|ko[šs]ark\w*|rukomet\w*|tenis\w*|utakmic\w*|turnir\w*|prvenstv\w*|liga\w*|golov\w*|navija[čc]\w*)\b|"
    r"\b(koncert\w*|festival\w*|kazali[šs]t\w*|izlo[žz]b\w*|film\w*|serij\w*|estrad\w*|showbiz\w*|glazb\w*)\b|"
    r"\b(horoskop\w*|astrolog\w*|tarot\w*|recept\w*|osmrtnic\w*|sje[ćc]anj[ae]\s+na)\b|"
    r"\b(crn[aeuoi]\s+kronik\w*|policij\w*|uhićen\w*|prometn\w*\s+nesre[ćc]\w*|o[čc]evid\w*)\b"
    r")",
    re.IGNORECASE,
)

TOPIC_RULES: list[tuple[re.Pattern, float, str]] = [
    (
        re.compile(
            r"\b(energetsk\w*\s+obnov\w*|obnov\w*\s+(obiteljsk\w*\s+)?ku[ćc]\w*|obnov\w*\s+zgrad\w*|vi[šs]estamben\w*)\b",
            re.IGNORECASE,
        ),
        3.5,
        "topic:obnova_kuce_zgrade",
    ),
    (
        re.compile(
            r"\b(obiteljsk\w*\s+ku[ćc]\w*|ku[ćc][aeuoi]\b|fasad\w*|krovi[šs]t\w*|krov\w*|stolarij\w*|toplinsk\w*\s+(izolacij\w*|pump\w*)|dizal\w*\s+toplin\w*)\b",
            re.IGNORECASE,
        ),
        2.8,
        "topic:kuce_izolacija_toplinske_pumpe",
    ),
    (
        re.compile(
            r"\b(fotonapon\w*|solar\w*|sunčan\w*\s+elektran\w*|energetsk\w*\s+u[čc]inkovit\w*|obnovljiv\w*\s+izvor\w*|dizal\w*)\b",
            re.IGNORECASE,
        ),
        2.5,
        "topic:solar_fotonapon_ucinkovitost",
    ),
]

CALL_RULES: list[tuple[re.Pattern, float, str]] = [
    (
        re.compile(
            r"\b(javn\w*\s+poziv\w*|natje[čc]aj\w*|poziv\s+na\s+dostavu\s+prijav\w*|poziv\s+na\s+dostavu\s+projektn\w*)\b",
            re.IGNORECASE,
        ),
        3.2,
        "call:javni_poziv_natjecaj",
    ),
    (
        re.compile(
            r"\b(bespovratn\w*\s+sredstv\w*|sufinancir\w*|vau[čc]er\w*|subvencij\w*)\b",
            re.IGNORECASE,
        ),
        2.8,
        "call:bespovratno_sufinanciranje_vaucer",
    ),
    (
        re.compile(
            r"\b(potpor\w*\s+za\s+obnov\w*|poticanj\w*|rok\s+za\s+prijav\w*|prijavn\w*\s+obras\w*)\b",
            re.IGNORECASE,
        ),
        2.0,
        "call:potpora_poticanje_rok",
    ),
]

PENALTY_RULES: list[tuple[re.Pattern, float, str]] = [
    (
        re.compile(
            r"\b(radn\w*\s+mjest\w*|zapo[šs]ljavanj\w*|imenovanj\w*|razrje[šs]enj\w*|zakup\w*\s+zemlji[šs]t\w*|prodaj\w*\s+zemlji[šs]t\w*|javn\w*\s+dra[žz]b\w*)\b",
            re.IGNORECASE,
        ),
        -3.5,
        "penalty:posao_zemljiste_drazba",
    ),
]

_TOPIC_ANY = re.compile("|".join(p.pattern for p, _, _ in TOPIC_RULES), re.IGNORECASE)
_CALL_ANY = re.compile("|".join(p.pattern for p, _, _ in CALL_RULES), re.IGNORECASE)


def _has_close_pair(text: str, max_gap: int = 140) -> bool:
    topic_spans = [m.span() for m in _TOPIC_ANY.finditer(text)]
    call_spans = [m.span() for m in _CALL_ANY.finditer(text)]
    if not topic_spans or not call_spans:
        return False
    for ts, te in topic_spans:
        for cs, ce in call_spans:
            if max(cs - te, ts - ce, 0) <= max_gap:
                return True
    return False


def check_broken_page(item: SourceItem) -> tuple[bool, str]:
    if item.status_code is not None and item.status_code >= 400:
        return True, f"http_{item.status_code}"

    title = (item.title or "").strip()
    summary = (item.summary or "").strip()
    body = (item.body_text or "").strip()

    if not title and not summary and not body:
        return True, "empty_item"

    sample = f"{title}\n{summary}\n{body[:700]}".strip()
    err_hits = len(_ERROR_RE.findall(sample))

    if err_hits >= 2:
        return True, "multiple_error_signals"
    if err_hits >= 1 and body and len(body) < 150:
        return True, "short_body_with_error"
    if err_hits >= 1 and not body and len(title) < 30:
        return True, "short_title_with_error"

    return False, "ok"


def filter_item(item: SourceItem) -> FilterResult:
    is_broken, broken_reason = check_broken_page(item)
    if is_broken:
        return FilterResult(False, -10.0, f"broken:{broken_reason}", [broken_reason])

    if item.is_custom:
        return FilterResult(True, 10.0, "custom_tracked", ["custom_tracked"])

    title = (item.title or "").strip()
    summary = (item.summary or "").strip()
    text = f"{title}. {summary}".strip()
    if not text:
        return FilterResult(False, 0.0, "empty_text")

    if _NOISE_RE.search(text):
        return FilterResult(False, -5.0, "noise_context", ["noise_context"])

    score = 0.0
    tags: list[str] = []
    has_topic = False
    has_call = False

    for pattern, weight, tag in TOPIC_RULES:
        if pattern.search(title):
            has_topic = True
            score += round(weight * 1.35, 2)
            tags.append(f"{tag}@title")
        elif pattern.search(summary):
            has_topic = True
            score += weight
            tags.append(f"{tag}@summary")

    for pattern, weight, tag in CALL_RULES:
        if pattern.search(title):
            has_call = True
            score += round(weight * 1.35, 2)
            tags.append(f"{tag}@title")
        elif pattern.search(summary):
            has_call = True
            score += weight
            tags.append(f"{tag}@summary")

    if _has_close_pair(text):
        score += 1.2
        tags.append("bonus:close_topic_call")

    for pattern, penalty, tag in PENALTY_RULES:
        if pattern.search(text):
            score += penalty
            tags.append(tag)

    score = round(score, 2)
    source_type = (item.source_type or "institution").lower()

    if source_type == "portal":
        if has_topic and has_call and score >= 5.5:
            return FilterResult(True, score, "portal_match", tags)
        return FilterResult(False, score, "portal_below_threshold", tags)

    if (has_topic or has_call) and score >= 3.0:
        return FilterResult(True, score, "source_match", tags)

    return FilterResult(False, score, "below_threshold", tags)


# ---------------------------------------------------------------------------
# 2. Datumi, status ("UPITNA AKTIVNOST") i oznaka "Novo" od drugog pokretanja
# ---------------------------------------------------------------------------

_DATE_DMY_RE = re.compile(r"\b([0-3]?\d)[./]([01]?\d)[./](20\d{2})\.?")
_DATE_ISO_RE = re.compile(r"\b(20\d{2})-([01]?\d)-([0-3]?\d)\b")
_DEADLINE_HINT_RE = re.compile(
    r"\b(rok\s+(za\s+)?(prijav\w*|dostav\w*|podno[šs]enj\w*)|otvoren\w*\s+do|prijave\s+do|vrijedi\s+do|traje\s+do|zaklju[čc]no\s+s)\b",
    re.IGNORECASE,
)


def normalize_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = re.sub(r"/+", "/", parsed.path or "/")
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return urlunparse((scheme, netloc, path, "", "", ""))


def make_item_key(url: str, title: str, source_name: str) -> str:
    norm = normalize_url(url)
    if norm:
        return norm
    raw = f"{source_name.strip().lower()}|{title.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def parse_date_safe(raw_value: str | None, today: date) -> date | None:
    if not raw_value:
        return None
    text = str(raw_value).strip()

    m_iso = _DATE_ISO_RE.search(text)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            dt = date(y, m, d)
            if dt.year <= today.year + 1:
                return dt
        except ValueError:
            pass

    m_dmy = _DATE_DMY_RE.search(text)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        try:
            dt = date(y, m, d)
            if dt.year <= today.year + 1:
                return dt
        except ValueError:
            pass

    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def extract_dates(
    raw_date: str | None,
    title: str,
    summary: str,
    body_text: str,
    today: date,
) -> tuple[date | None, date | None]:
    published = parse_date_safe(raw_date, today)
    combined = f"{title}\n{summary}\n{body_text[:1500]}".strip()
    deadline: date | None = None

    for match in _DEADLINE_HINT_RE.finditer(combined):
        window = combined[match.start() : min(len(combined), match.end() + 45)]
        cand = parse_date_safe(window, today)
        if cand:
            deadline = cand
            break

    if published is None:
        found: list[date] = []
        for regex in (_DATE_DMY_RE, _DATE_ISO_RE):
            for m in regex.finditer(combined):
                val = parse_date_safe(m.group(0), today)
                if val and val != deadline and val not in found:
                    found.append(val)
        if found:
            published = found[0]

    return published, deadline


def load_seen_ids(path: Path) -> tuple[set[str], bool]:
    if not path.exists():
        return set(), True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set(), True

    if isinstance(data, list):
        ids = {str(x).strip() for x in data if str(x).strip()}
    elif isinstance(data, dict):
        ids = {str(k).strip() for k in data.keys() if str(k).strip()}
    else:
        ids = set()

    return ids, len(ids) == 0


def save_seen_ids(path: Path, seen_ids: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(seen_ids), ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. Dohvat stranica, vanjske liste linkova i spremanje rezultata
# ---------------------------------------------------------------------------

def http_get(url: str) -> tuple[int | None, str]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        return resp.status_code, resp.text or ""
    except requests.RequestException:
        return None, ""


def fetch_page_details(url: str) -> tuple[int | None, str, str]:
    status_code, html = http_get(url)
    if not html:
        return status_code, "", ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    page_title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    body_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
    return status_code, page_title, body_text


def fetch_source_items(source: dict[str, str], today: date) -> list[SourceItem]:
    name = source["name"]
    url = source["url"]
    stype = source.get("type", "institution")

    status_code, html = http_get(url)
    if not html or (status_code is not None and status_code >= 400):
        return []

    soup = BeautifulSoup(html, "html.parser")
    items: list[SourceItem] = []
    seen_local: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.startswith("#") or href.startswith("mailto:") or href.startswith("tel:"):
            continue
        full_url = urljoin(url, href)
        norm = normalize_url(full_url)
        if not norm or norm == normalize_url(url) or norm in seen_local:
            continue

        title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
        if len(title) < 8:
            continue

        parent = anchor.find_parent(["article", "li", "div", "tr"])
        parent_text = re.sub(r"\s+", " ", parent.get_text(" ", strip=True)).strip() if parent else ""
        summary = parent_text[:320] if parent_text and parent_text != title else ""

        time_el = parent.find("time") if parent else None
        raw_date = None
        if time_el:
            raw_date = time_el.get("datetime") or time_el.get_text(" ", strip=True)

        seen_local.add(norm)
        items.append(
            SourceItem(
                title=title,
                url=full_url,
                source_name=name,
                source_type=stype,
                summary=summary,
                raw_date=raw_date,
                status_code=status_code,
                is_custom=False,
            )
        )
        if len(items) >= MAX_ITEMS_PER_SOURCE:
            break

    return items


def fetch_custom_tracked_items() -> list[SourceItem]:
    if not CUSTOM_LINKS_URL:
        return []

    headers = dict(HEADERS)
    if CUSTOM_LINKS_TOKEN:
        headers["Authorization"] = f"Bearer {CUSTOM_LINKS_TOKEN}"

    try:
        resp = requests.get(CUSTOM_LINKS_URL, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    except (requests.RequestException, ValueError):
        return []

    entries = payload.get("links", payload) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return []

    custom_items: list[SourceItem] = []
    for entry in entries:
        if isinstance(entry, str):
            u = entry.strip()
            if u:
                custom_items.append(
                    SourceItem(
                        title=u,
                        url=u,
                        source_name="Ručni link",
                        source_type="custom",
                        is_custom=True,
                    )
                )
        elif isinstance(entry, dict) and entry.get("url"):
            u = str(entry["url"]).strip()
            title = str(entry.get("title") or entry.get("name") or u).strip()
            src_name = str(entry.get("source_name") or entry.get("source") or "Ručni link").strip()
            custom_items.append(
                SourceItem(
                    title=title,
                    url=u,
                    source_name=src_name,
                    source_type="custom",
                    summary=str(entry.get("summary") or "").strip(),
                    is_custom=True,
                )
            )
    return custom_items


def run_scraper() -> None:
    now_utc = datetime.now(timezone.utc)
    today = now_utc.date()
    scraped_at_iso = now_utc.isoformat(timespec="seconds")

    seen_ids, is_initial_empty_run = load_seen_ids(SEEN_LINKS_PATH)
    candidates: list[SourceItem] = []

    for src in SOURCES:
        candidates.extend(fetch_source_items(src, today))

    candidates.extend(fetch_custom_tracked_items())

    results: list[dict] = []
    dedup_keys: set[str] = set()
    body_fetches = 0

    for item in candidates:
        item_key = make_item_key(item.url, item.title, item.source_name)
        if not item_key or item_key in dedup_keys:
            continue
        dedup_keys.add(item_key)

        # Prva procjena filtriranja
        first_check = filter_item(item)
        if not first_check.passed and not first_check.reason.startswith("broken:"):
            # Ako je očito nebitno po naslovu/sažetku i nije ručni link, preskačemo detaljni dohvat
            continue

        # Dohvati detalje stranice za ručne linkove i kandidate koji su prošli ili imaju znak kvara
        if item.url and body_fetches < MAX_BODY_FETCHES_PER_RUN:
            status_code, page_title, body_text = fetch_page_details(item.url)
            body_fetches += 1
            if status_code is not None:
                item.status_code = status_code
            if body_text:
                item.body_text = body_text
            if item.is_custom and (not item.title or item.title == item.url) and page_title:
                item.title = page_title

        final_check = filter_item(item)
        if not final_check.passed:
            continue

        published_dt, deadline_dt = extract_dates(
            raw_date=item.raw_date,
            title=item.title,
            summary=item.summary,
            body_text=item.body_text,
            today=today,
        )

        # Odbacivanje 2025. i starijih godina
        if published_dt is not None and published_dt.year < MIN_ALLOWED_YEAR:
            continue
        if deadline_dt is not None and deadline_dt.year < MIN_ALLOWED_YEAR:
            continue

        if deadline_dt is not None and deadline_dt < today:
            status = "ISTEKLO"
        elif deadline_dt is not None:
            status = "AKTIVNO"
        elif published_dt is None or (today - published_dt).days > QUESTIONABLE_AFTER_DAYS:
            status = "UPITNA AKTIVNOST"
        else:
            status = "AKTIVNO"

        # Oznaka "Novo" vrijedi tek od drugog pokretanja nadalje
        is_new = False if is_initial_empty_run else (item_key not in seen_ids)
        seen_ids.add(item_key)

        results.append(
            {
                "id": item_key,
                "title": item.title,
                "url": item.url,
                "source_name": item.source_name,
                "source_type": item.source_type,
                "is_custom": item.is_custom,
                "score": final_check.score,
                "published_date": published_dt.isoformat() if published_dt else None,
                "deadline_date": deadline_dt.isoformat() if deadline_dt else None,
                "status": status,
                "is_new": is_new,
                "scraped_at": scraped_at_iso,
            }
        )

    save_seen_ids(SEEN_LINKS_PATH, seen_ids)

    payload = {
        "meta": {
            "scraper_last_run": scraped_at_iso,
            "initial_seed_run": is_initial_empty_run,
            "total_items": len(results),
        },
        "items": results,
    }

    OUTPUT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    run_scraper()
