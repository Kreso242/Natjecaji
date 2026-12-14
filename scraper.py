from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

OUTPUT_PATH = Path("podaci.json")
CUSTOM_LINKS_URL = os.getenv("CUSTOM_LINKS_URL", "").strip()
REQUEST_TIMEOUT = 20
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

SOURCES: list[dict[str, str]] = [
    {"name": "FZOEU", "url": "https://www.fzoeu.hr/hr/natjecaji", "type": "institution"},
    {"name": "MPGI", "url": "https://mpgi.gov.hr/natjecaji-i-javni-pozivi/80", "type": "institution"},
    {"name": "APN", "url": "https://apn.hr/novosti", "type": "institution"},
    {"name": "OBŽ", "url": "https://www.obz.hr/index.php/natjecaji", "type": "institution"},
    {"name": "Općina Antunovac", "url": "https://www.opcina-antunovac.hr/", "type": "institution"},
    {"name": "Index Vijesti", "url": "https://www.index.hr/vijesti", "type": "portal"},
    {"name": "Poslovni Vijesti", "url": "https://www.poslovni.hr/vijesti", "type": "portal"},
    {"name": "SiB", "url": "https://sib.net.hr/", "type": "portal"},
    {"name": "Osijek031", "url": "https://www.osijek031.com/", "type": "portal"},
]

TOPIC_RULES: list[tuple[re.Pattern[str], float, str]] = [
    (
        re.compile(r"\b(energetsk\w*\s+obnov\w*|energetsk\w*\s+u[čc]inkovit\w*)\b", re.IGNORECASE),
        2.6,
        "topic:energetska_obnova",
    ),
    (
        re.compile(
            r"\b(obiteljsk\w*\s+ku[čc]\w*|vi[šs]estamben\w*\s+zgrad\w*|stamben\w*\s+zgrad\w*|stamben\w*\s+zbrinjavanj\w*|zgrad\w*|ku[čc]\w*)\b",
            re.IGNORECASE,
        ),
        2.0,
        "topic:kuce_zgrade_stambeno",
    ),
    (
        re.compile(
            r"\b(gradnj\w*|izgradnj\w*|rekonstrukcij\w*|dogradnj\w*|nadogradnj\w*|sanacij\w*|obnov\w*)\b",
            re.IGNORECASE,
        ),
        2.0,
        "topic:gradnja_rekonstrukcija_obnova",
    ),
    (
        re.compile(
            r"\b(fasad\w*|krovi[šs]t\w*|toplinsk\w*\s+pump\w*|fotonapon\w*|solar\w*|dizalic\w*\s+toplin\w*|pro[čc]elj\w*)\b",
            re.IGNORECASE,
        ),
        2.2,
        "topic:tehnicka_obnova_energija",
    ),
]

CALL_RULES: list[tuple[re.Pattern[str], float, str]] = [
    (
        re.compile(r"\b(javn\w*\s+poziv\w*|natje[čc]aj\w*)\b", re.IGNORECASE),
        2.0,
        "call:javni_poziv_natjecaj",
    ),
    (
        re.compile(r"\b(javn\w*\s+nabav\w*|nabav\w*)\b", re.IGNORECASE),
        2.0,
        "call:javna_nabava",
    ),
    (
        re.compile(
            r"\b(sufinanciranj\w*|bespovratn\w*\s+sredstv\w*|subvencij\w*|potpor\w*|vau[čc]er\w*|eu\s+sredstv\w*)\b",
            re.IGNORECASE,
        ),
        2.0,
        "call:sufinanciranje_potpore",
    ),
]

NON_PROJECT_ASSET_SALE_RE = re.compile(
    r"\b(kupnj\w*\s+pokretnin\w*|prodaj\w*\s+pokretnin\w*|zlatn\w*\s+dukat\w*|poslovn\w*\s+prostor\w*|zakup\w*\s+poslovn\w*)\b",
    re.IGNORECASE,
)

SKIP_HREF_RE = re.compile(r"^(#|mailto:|tel:|javascript:)", re.IGNORECASE)


def evaluate_candidate(
    title: str,
    summary: str = "",
    source_type: str = "institution",
    is_custom: bool = False,
) -> tuple[bool, float, list[str]]:
    """
    Vraća (treba_zadrzati, bodovi, pogodeni_tagovi).
    Ručni linkovi iz Gista (is_custom=True) uvijek prolaze sa score=10.0.
    """
    if is_custom:
        return True, 10.0, ["custom:manual_link"]

    text = f"{title} {summary}".strip()
    if not text:
        return False, 0.0, []

    base_bonus = 1.0 if source_type == "institution" else 0.4
    score = base_bonus
    matched_tags: list[str] = []

    has_topic = False
    for pattern, weight, tag in TOPIC_RULES:
        if pattern.search(text):
            score += weight
            matched_tags.append(tag)
            has_topic = True

    has_call = False
    for pattern, weight, tag in CALL_RULES:
        if pattern.search(text):
            score += weight
            matched_tags.append(tag)
            has_call = True

    if NON_PROJECT_ASSET_SALE_RE.search(text) and not has_topic:
        return False, 0.0, ["filtered:asset_sale_or_lease"]

    if source_type == "portal":
        if not (has_topic and has_call):
            return False, round(score, 2), matched_tags
        threshold = 4.6
    else:
        if not (has_topic or has_call):
            return False, round(score, 2), matched_tags
        threshold = 3.2

    final_score = round(score, 2)
    return final_score >= threshold, final_score, matched_tags


def fetch_html(url: str) -> str | None:
    try:
        response = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "hr-HR,hr;q=0.9,en;q=0.5"},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        response.encoding = response.apparent_encoding or "utf-8"
        return response.text
    except requests.RequestException as exc:
        print(f"[WARN] Neuspješan dohvat {url}: {exc}")
        return None


def extract_links_from_page(page_url: str, html: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    seen_urls: set[str] = set()
    items: list[dict[str, str]] = []

    for anchor in soup.find_all("a", href=True):
        raw_href = (anchor.get("href") or "").strip()
        if not raw_href or SKIP_HREF_RE.match(raw_href):
            continue

        full_url = urljoin(page_url, raw_href)
        if full_url in seen_urls:
            continue

        title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True))
        if len(title) < 12:
            continue

        parent_text = ""
        parent = anchor.find_parent(["article", "li", "div", "tr"])
        if parent:
            parent_text = re.sub(r"\s+", " ", parent.get_text(" ", strip=True))
            if len(parent_text) > 500:
                parent_text = parent_text[:500]

        seen_urls.add(full_url)
        items.append(
            {
                "title": title,
                "summary": parent_text,
                "url": full_url,
            }
        )

    return items


def load_custom_links(custom_url: str) -> list[dict[str, Any]]:
    if not custom_url:
        return []

    raw_text = fetch_html(custom_url)
    if not raw_text:
        return []

    custom_items: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue

        parts = [p.strip() for p in cleaned.split("|")]
        url = parts[0]
        if not url.startswith(("http://", "https://")):
            continue

        title = parts[1] if len(parts) > 1 and parts[1] else f"Ručni link: {url}"
        summary = parts[2] if len(parts) > 2 else ""
        keep, score, tags = evaluate_candidate(title, summary, source_type="institution", is_custom=True)
        if keep:
            custom_items.append(
                {
                    "title": title,
                    "url": url,
                    "source_name": "Ručni link",
                    "source_type": "custom",
                    "is_custom": True,
                    "score": score,
                    "tags": tags,
                }
            )

    return custom_items


def run_scraper() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for custom_item in load_custom_links(CUSTOM_LINKS_URL):
        if custom_item["url"] not in seen_urls:
            seen_urls.add(custom_item["url"])
            results.append(custom_item)

    for source in SOURCES:
        name = source["name"]
        url = source["url"]
        source_type = source.get("type", "institution")

        html = fetch_html(url)
        if not html:
            continue

        candidates = extract_links_from_page(url, html)
        for cand in candidates:
            cand_url = cand["url"]
            if cand_url in seen_urls:
                continue

            keep, score, tags = evaluate_candidate(
                title=cand["title"],
                summary=cand["summary"],
                source_type=source_type,
                is_custom=False,
            )
            if keep:
                seen_urls.add(cand_url)
                results.append(
                    {
                        "title": cand["title"],
                        "url": cand_url,
                        "source_name": name,
                        "source_type": source_type,
                        "is_custom": False,
                        "score": score,
                        "tags": tags,
                    }
                )

    results.sort(key=lambda item: (-float(item["score"]), item["source_name"], item["title"]))
    return results


def save_output(items: list[dict[str, Any]], output_path: Path = OUTPUT_PATH) -> None:
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(items),
        "items": items,
    }
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    items = run_scraper()
    save_output(items, OUTPUT_PATH)
    print(f"Spremljeno {len(items)} stavki u {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
