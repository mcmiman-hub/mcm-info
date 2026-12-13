#!/usr/bin/env python3
import json
import re
import html as htmlmod
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

FEEDS = [
    "https://newsfeed.zeit.de/index",
    "https://newsfeed.zeit.de/all",
    "https://newsfeed.zeit.de/gesundheit/index",
    "https://newsfeed.zeit.de/digital/index",
    "https://newsfeed.zeit.de/feuilleton/index",
    "https://newsfeed.zeit.de/gesellschaft/index",
    "https://newsfeed.zeit.de/wirtschaft/index",
]


def clean_html(value):
    value = value or ""
    value = re.sub(r"<br\s*/?>", ". ", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = htmlmod.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def short_summary(value):
    """Keep at most three complete sentences and fit the iPad news card."""
    text = clean_html(value)
    if not text:
        return ""
    sentences = re.findall(r"[^.!?]+[.!?]+|[^.!?]+$", text)
    chosen = []
    length = 0
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(chosen) >= 2 and length + len(sentence) > 430:
            break
        chosen.append(sentence)
        length += len(sentence) + 1
        if len(chosen) == 3:
            break
    result = " ".join(chosen)
    if len(result) > 460:
        result = result[:457].rsplit(" ", 1)[0] + "…"
    return result


def meta_attributes(tag):
    return {
        key.lower(): htmlmod.unescape(value)
        for key, _, value in re.findall(
            r"([:\w-]+)\s*=\s*([\"'])(.*?)\2", tag, re.S
        )
    }


def page_metadata(url):
    """Read image and description from ZEIT's public article metadata."""
    if not url or not url.startswith("http"):
        return "", ""
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 MCM-Info/2.2"}
        )
        with urllib.request.urlopen(request, timeout=12) as response:
            page = response.read(900000).decode("utf-8", "ignore")
    except Exception:
        return "", ""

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
    return image, short_summary(description)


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


def read_feed(feed):
    request = urllib.request.Request(
        feed, headers={"User-Agent": "Mozilla/5.0 MCM-Info/2.3"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        root = ET.fromstring(response.read())
    return root.findall(".//item")[:60]


feed_items = []
feed_errors = []
with ThreadPoolExecutor(max_workers=len(FEEDS)) as executor:
    futures = {executor.submit(read_feed, feed): feed for feed in FEEDS}
    for future in as_completed(futures):
        feed = futures[future]
        try:
            feed_items.extend(future.result())
        except Exception as error:
            feed_errors.append(f"{feed}: {error}")

items = []
known_links = set()
for item in feed_items:
    title = clean_html(item.findtext("title"))
    link = (item.findtext("link") or "").strip()
    published = (item.findtext("pubDate") or "").strip()
    summary = short_summary(item.findtext("description"))
    image = first_image(item)

    if not title or not link or link in known_links:
        continue
    known_links.add(link)

    # Most ZEIT RSS entries contain only a title. The public page metadata usually
    # supplies the short editorial description used by search and social cards.
    if not image or len(summary) < 100:
        page_image, page_summary = page_metadata(link)
        image = image or page_image
        if len(page_summary) > len(summary):
            summary = page_summary

    display = ""
    if published:
        try:
            date = parsedate_to_datetime(published)
            display = date.astimezone().strftime("%d.%m.%Y · %H:%M Uhr")
        except Exception:
            display = published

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

if not items:
    raise RuntimeError("ZEIT RSS returned no news items")

def published_time(item):
    try:
        return parsedate_to_datetime(item["published"]).timestamp()
    except Exception:
        return 0


items.sort(key=published_time, reverse=True)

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
    "with summaries;",
    len(feed_errors),
    "feed errors",
)
