#!/usr/bin/env python3
import json
import re
import html as htmlmod
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

FEED = "https://newsfeed.zeit.de/news/index"


def clean_html(value):
    value = value or ""
    value = re.sub(r"<br\s*/?>", ". ", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = htmlmod.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


from pathlib import Path
from zoneinfo import ZoneInfo
from collections import Counter


def sentences(text):
    text = clean_html(text)
    text = re.sub(r'\b(?:Dr|Prof|Nr|bzw|ca|Mio|Mrd|inkl|ggf|z|B|u|a)\.|\b\d+\.(?=\s+[A-ZÄÖÜ])',
                  lambda m: m[0].replace('.', '∎'), text)
    for part in re.split(r'(?<=[.!?])\s+(?=[„»"A-ZÄÖÜ0-9])', text):
        part = part.replace('∎', '.').strip()
        if 24 <= len(part) <= 235 and part.endswith(('.', '?', '!')):
            if not re.search(r'Newsletter|ZEIT ONLINE|Cookies|Abonnieren|Datenschutz|Hier lesen|Anzeige schalten|JavaScript', part, re.I):
                yield part


def keywords(text):
    return set(re.findall(r'\b[a-zäöüß]{5,}\b', text.lower())) - {
        'einer', 'einen', 'einem', 'werden', 'wurde', 'wurden', 'nicht', 'haben', 'diese', 'seine', 'durch'}


def summarize(title, lead, paragraphs):
    candidates = []
    for block in [lead] + paragraphs:
        for sentence in sentences(block):
            tokens = keywords(sentence)
            if not tokens or sentence.rstrip('.!?') == title.rstrip('.!?'):
                continue
            if any(len(tokens & other) / len(tokens | other) > .65 for _, other in candidates):
                continue
            candidates.append((sentence, tokens))
    if len(candidates) < 2:
        return ''
    counts = Counter(w for _, tokens in candidates for w in tokens)
    topic = keywords(title)

    def score(i):
        tokens = candidates[i][1]
        relevance = sum(min(counts[w], 4) for w in tokens) / len(tokens)
        return relevance + len(tokens & topic) + 3 / (i + 1)

    # Keep the lead and select complementary facts in reading order.
    selected = [0]
    for i in sorted(range(1, len(candidates)), key=score, reverse=True):
        trial = sorted(selected + [i])
        result = ' '.join(candidates[j][0] for j in trial)
        if len(result) <= 340 or (len(selected) == 1 and len(result) <= 435):
            selected = trial
        if len(selected) == 3:
            break
    return ' '.join(candidates[i][0] for i in selected) if len(selected) >= 2 else ''


def public_paragraphs(page):
    page = re.sub(r'<(script|style|aside|nav|footer|figure|form)\b[^>]*>.*?</\1>', ' ', page, flags=re.I | re.S)
    article = re.search(r'<article\b[^>]*>(.*?)</article>', page, re.I | re.S)
    blocks = re.findall(r'<p\b([^>]*)>(.*?)</p>', article[1] if article else page, re.I | re.S)
    return [clean_html(body) for attrs, body in blocks
            if (article or re.search('article__item|article-body|article__paragraph|article__text', attrs))
            and not re.search('caption|credit|copyright|promo|adslot|comment|teaser|author', attrs, re.I)][:10]


def meta_attributes(tag):
    return {
        key.lower(): htmlmod.unescape(value)
        for key, _, value in re.findall(
            r"([:\w-]+)\s*=\s*([\"'])(.*?)\2", tag, re.S
        )
    }


def page_metadata(url, title, lead):
    """Read image and description from ZEIT's public article metadata."""
    if not re.match(r"^https://(?:www\.)?zeit\.de/", url):
        return "", summarize(title, lead, [])
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 MCM-Info/2.2"}
        )
        with urllib.request.urlopen(request, timeout=12) as response:
            page = response.read(900000).decode("utf-8", "ignore")
    except Exception:
        return "", summarize(title, lead, [])

    image = ""
    descriptions = []
    for tag in re.findall(r"<meta\b[^>]*>", page, re.I | re.S):
        attributes = meta_attributes(tag)
        key = (attributes.get("property") or attributes.get("name") or "").lower()
        content = attributes.get("content", "")
        if key in ("og:image", "twitter:image", "twitter:image:src") and not image:
            if content.startswith("http"):
                image = content
        if key in ("og:description", "description", "twitter:description"):
            cleaned = clean_html(content)
            if cleaned and cleaned not in descriptions:
                descriptions.append(cleaned)

    description = max(descriptions, key=len, default="")
    return image, summarize(title, lead or description, [description] + public_paragraphs(page))


def first_image(item):
    for child in list(item):
        tag = child.tag.lower()
        if tag.endswith("content") or tag.endswith("thumbnail") or tag.endswith("enclosure"):
            url = child.attrib.get("url", "")
            media_type = child.attrib.get("type", "")
            if url and (
                "image" in media_type or tag.endswith("content") or tag.endswith("thumbnail")
            ):
                if url.startswith("http"):
                    return url
    for child in list(item):
        match = re.search(r'<img[^>]+src=["\']([^"\']+)', child.text or "", re.I)
        if match and match.group(1).startswith("http"):
            return match.group(1)
    return ""


request = urllib.request.Request(
    FEED, headers={"User-Agent": "Mozilla/5.0 MCM-Info/2.2"}
)
with urllib.request.urlopen(request, timeout=30) as response:
    root = ET.fromstring(response.read())

try:
    previous = json.loads(Path("news.json").read_text(encoding="utf-8"))["items"]
except (OSError, ValueError, KeyError):
    previous = []
items = []
for item in root.findall(".//item")[:20]:
    title = clean_html(item.findtext("title"))
    link = (item.findtext("link") or "").strip()
    published = (item.findtext("pubDate") or "").strip()
    lead = clean_html(item.findtext("description"))
    image = first_image(item)
    summary = summarize(title, lead, [])
    if not image or not summary:
        page_image, summary = page_metadata(link, title, lead)
        image = image or page_image
    if not summary or not image:
        continue

    display = ""
    if published:
        try:
            date = parsedate_to_datetime(published)
            display = date.astimezone(ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y · %H:%M Uhr")
        except Exception:
            display = published

    if title:
        items.append(
            {
                "title": title,
                "summary": summary,
                "image": image,
                "link": link,
                "published": published,
                "published_display": display,
            }
        )

# A short feed can reuse recent, complete cards during a temporary outage.
now = datetime.now(timezone.utc)
links = {row["link"] for row in items}
for row in previous:
    if len(items) >= 20 or row.get("link") in links or not row.get("image"):
        continue
    try:
        age = (now - parsedate_to_datetime(row["published"])).total_seconds()
    except (TypeError, ValueError, KeyError, OverflowError):
        continue
    if 0 <= age < 86400 and len(list(sentences(row.get("summary")))) >= 2:
        items.append(row)
        links.add(row["link"])

if not any(re.match(r"https://", row["image"]) and not re.search(
        r"politik|bundestag|bundesrat|regierung|minister|kanzler|partei|wahlen?|krieg|konflikt|trump|merz|ukraine|russland|israel|gaza|\b(afd|spd|cdu|csu|fdp|koalition)\b",
        " ".join([row["title"], row["summary"], row["link"]]), re.I) for row in items):
    raise RuntimeError("No displayable summaries. Previous news.json retained.")

data = {
    "source": "ZEIT ONLINE",
    "updated": datetime.now(timezone.utc).isoformat(),
    "items": items,
}
with open("news.json", "w", encoding="utf-8") as output:
    json.dump(data, output, ensure_ascii=False, indent=2)
    output.write("\n")

print(
    "Saved",
    len(items),
    "ZEIT items;",
    sum(1 for item in items if item["image"]),
    "with images;",
    sum(1 for item in items if item["summary"]),
    "with summaries",
)
