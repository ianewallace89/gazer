"""Additional international publications; direct feeds and official news indexes."""
import concurrent.futures
import datetime
import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

SOURCES = {
    "Africanews": ("https://www.africanews.com/feed/rss?level=theme&name=news", "rss", "en"),
    "Daily Maverick": ("https://www.dailymaverick.co.za/news-sitemap.xml", "sitemap", "en"),
    "Premium Times": ("https://www.premiumtimesng.com/feed", "rss", "en"),
    "Citizen Digital": ("https://www.citizen.digital/feed.xml", "rss", "en"),
    "Hespress English": ("https://en.hespress.com/feed", "rss", "en"),
    "MercoPress": ("https://en.mercopress.com/rss", "rss", "en"),
    "Buenos Aires Times": ("https://www.batimes.com.ar/feed", "rss", "en"),
    "Agência Pública": ("https://apublica.org/wp-json/wp/v2/posts?per_page=20&_fields=link,title,excerpt,date_gmt", "wordpress", "pt"),
    "La Silla Vacía": ("https://www.lasillavacia.com/feed/", "rss", "es"),
    "Meduza": ("https://meduza.io/rss/en/all", "rss", "en"),
    "The Moscow Times": ("https://www.themoscowtimes.com/rss/news", "rss", "en"),
    "Novaya Gazeta Europe": ("https://novayagazeta.eu/feed/rss/en", "rss", "en"),
}
def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; GazerRSS/1.0)"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.read()
def clean(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())
def timestamp(s):
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)).isoformat()
def translate(s, lang):
    if not s: return ""
    url = "https://translate.googleapis.com/translate_a/single?" + urllib.parse.urlencode(
        {"client":"gtx","sl":lang,"tl":"en","dt":"t","q":s})
    result = "".join(part[0] for part in json.loads(download(url))[0] if part[0])
    if not result.strip(): raise ValueError("Empty translation")
    return result
def parse(raw, kind):
    if kind == "wordpress":
        for item in json.loads(raw):
            yield item["title"]["rendered"], item["link"], item.get("excerpt", {}).get("rendered",""), item["date_gmt"]+"Z", [], ""
    elif kind == "sitemap":
        ns = {"s":"http://www.sitemaps.org/schemas/sitemap/0.9","n":"http://www.google.com/schemas/sitemap-news/0.9"}
        for item in ET.fromstring(raw).findall("s:url", ns):
            yield item.findtext("n:news/n:title", "", ns), item.findtext("s:loc", "", ns), "", item.findtext("n:news/n:publication_date", "", ns), [], ""
    else:
        for item in ET.fromstring(raw).findall("./channel/item"):
            yield item.findtext("title",""), item.findtext("link",""), item.findtext("description",""), item.findtext("pubDate",""), [el.text or "" for el in item.findall("category")], item.findtext("{http://purl.org/dc/elements/1.1/}creator","")
def fetch_source(name, previous):
    url, kind, lang = SOURCES[name]
    old = {a["url"]: a for a in previous if a.get("url")}
    rows = []
    seen = set()
    try:
        for title, link, summary, date, tags, author in parse(download(url), kind):
            title, summary, link = clean(title), clean(summary)[:260], link.strip()
            host = urllib.parse.urlsplit(link).hostname or ""
            publisher_host = urllib.parse.urlsplit(url).hostname.removeprefix("www.")
            if not title or not (host == publisher_host or host == "www."+publisher_host) or link in seen: continue
            try: date = timestamp(date)
            except (ValueError, TypeError): continue
            seen.add(link)
            article = dict(title=title,url=link,summary=summary,date=date,source=name,language=lang,tags=tags,author=author,image="")
            if lang != "en":
                cached = old.get(link, {})
                article["originalTitle"] = title
                article["originalSummary"] = summary
                try:
                    article["title"] = cached["title"] if cached.get("originalTitle")==title and cached.get("translated") else translate(title,lang)
                    article["translated"] = True
                    article["originalLanguage"] = lang
                    article["language"] = "en"
                    # Keep the headline translated even if the excerpt service fails.
                    if summary:
                        try: article["summary"] = cached["summary"] if cached.get("originalSummary")==summary and cached.get("translatedSummary") else translate(summary,lang); article["translatedSummary"]=True
                        except Exception: article["summary"] = ""
                except Exception as exc:
                    print("Translation error",name,exc,flush=True)
            rows.append(article)
            if len(rows)>=25: break
    except Exception as exc:
        print("Expanded feed error",name,exc,flush=True)
    print("Expanded feed",name,len(rows),"translated",sum(bool(a.get("translated")) for a in rows),flush=True)
    if not rows: return previous
    # Retain a rolling seven-day history even when a publisher's feed is short.
    cutoff = datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(days=7)
    for a in previous:
        if a.get("url") in seen: continue
        try:
            if datetime.datetime.fromisoformat(timestamp(a["date"])) >= cutoff: rows.append(a)
        except (ValueError,TypeError,KeyError): pass
    return sorted(rows,key=lambda a:a["date"],reverse=True)[:150]
def expanded_feeds(previous=None):
    previous = previous or {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        jobs = {name:pool.submit(fetch_source,name,previous.get(name,[])) for name in SOURCES}
        return {name:job.result() for name,job in jobs.items()}
if __name__ == "__main__":
    import pathlib, sys
    sections = expanded_feeds()
    pathlib.Path(sys.argv[1] if len(sys.argv)>1 else "/tmp/rhodes-expanded-test.json").write_text(json.dumps(sections,ensure_ascii=False))
    if not all(sections.values()): raise SystemExit("Missing publication")
    if any(not a.get("translated") for n in ("Agência Pública","La Silla Vacía") for a in sections[n]): raise SystemExit("Translation incomplete")
