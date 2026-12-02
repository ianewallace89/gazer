"""Rhodes international feed. Public publisher RSS, plus dated public metadata."""
import json, pathlib, subprocess, re, html, urllib.parse, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
ROOT=pathlib.Path(__file__).resolve().parent.parent
ROWS=json.loads((ROOT/'scripts/international-sources.json').read_text())
def fetch(url):
    return subprocess.check_output(['curl','-fsSL','--max-time','12','-A','Mozilla/5.0',url],stderr=subprocess.DEVNULL).decode('utf-8','replace')
def clean(s):
    return ' '.join(html.unescape(re.sub(r'<[^>]*>',' ',str(s or ''))).split())
def stamp(s):
    try:return datetime.fromisoformat(str(s).replace('Z','+00:00')).astimezone(timezone.utc)
    except Exception:
        try:return parsedate_to_datetime(s).astimezone(timezone.utc)
        except Exception:return None
def language(t,lang):
    han=len(re.findall(r'[\u3400-\u9fff]',t))
    other=len(re.findall(r'[\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff]',t))
    return han>=2 if lang=='zh' else (han+other)<max(2,len(t)*.12) and bool(re.search(r'[a-zA-Z]',t))
def record(row,title,url,date,summary='',author='',tags=None):
    title=clean(title);d=stamp(date)
    if not title or not d or not language(title,row[4]):return None
    if d>datetime.now(timezone.utc)+timedelta(hours=24) or d<datetime.now(timezone.utc)-timedelta(days=30):return None
    url=urllib.parse.urljoin(row[5],url)
    if url.startswith('http://'):url='https://'+url[7:]
    if not url.startswith('https://'):return None
    host=(urllib.parse.urlparse(url).hostname or '').removeprefix('www.')
    publisher=(urllib.parse.urlparse(row[5]).hostname or '').removeprefix('www.')
    if not (host==publisher or host.endswith('.'+publisher) or publisher.endswith('.'+host)):return None
    return dict(title=title,url=url,summary=clean(summary)[:1200],date=d.isoformat(),source=row[0],language=row[4],author=clean(author),tags=tags or [],image='')
def rss(row,u):
    root=ET.fromstring(fetch(u));result=[]
    for item in root.iter():
        if item.tag.rsplit('}',1)[-1] not in ('item','entry'):continue
        def f(*names):
            for n in names:
                for e in item:
                    if e.tag.rsplit('}',1)[-1]==n and e.text:return e.text
            return ''
        url=f('link') or next((e.get('href','') for e in item if e.tag.rsplit('}',1)[-1]=='link' and e.get('rel','alternate')=='alternate'),'')
        a=record(row,f('title'),url,f('pubDate','published','date','updated'),f('description','summary'),f('creator','author'),[clean(e.text or e.get('term','')) for e in item if e.tag.rsplit('}',1)[-1]=='category'])
        if a:result.append(a)
    return result
class Home(HTMLParser):
    def __init__(self):super().__init__();self.feeds=[];self.ld=[];self.active=False;self.buf=[];self.meta={}
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='link' and ('rss' in a.get('type','') or 'atom' in a.get('type','')) and a.get('href'):self.feeds.append(a['href'])
        if tag=='script' and a.get('type')=='application/ld+json':self.active=True;self.buf=[]
        if tag=='meta' and a.get('content'):self.meta[a.get('property') or a.get('name') or '']=a['content']
    def handle_data(self,x):
        if self.active:self.buf.append(x)
    def handle_endtag(self,t):
        if t=='script' and self.active:self.ld.append(''.join(self.buf));self.active=False
def home(row):
    h=Home();h.feed(fetch(row[5]));return h
def metadata(row,h):
    out=[]
    def walk(x):
        if isinstance(x,list):
            for a in x:walk(a)
        elif isinstance(x,dict):
            if x.get('datePublished') and (x.get('headline') or x.get('name')):
                u=x.get('url') or x.get('mainEntityOfPage') or x.get('@id') or ''
                if isinstance(u,dict):u=u.get('@id') or u.get('url') or ''
                if u:
                    a=record(row,x.get('headline') or x.get('name'),u,x['datePublished'],x.get('description',''))
                    if a:out.append(a)
            for v in x.values():
                if isinstance(v,(list,dict)):walk(v)
    for raw in h.ld:
        try:walk(json.loads(raw))
        except Exception:pass
    return out
def collect(row):
    result=[]
    for u in row[6:]:
        try:
            result=rss(row,u)
            if result:break
        except Exception:pass
    if not result:
        try:
            h=home(row)
            for u in h.feeds[:5]:
                try:
                    result=rss(row,urllib.parse.urljoin(row[5],u))
                    if result:break
                except Exception:pass
            if not result:result=metadata(row,h)
        except Exception:pass
    unique={x['url'].split('?')[0]:x for x in sorted(result,key=lambda a:a['date'],reverse=True)}
    # Prevent a large daily publisher from overwhelming smaller publications.
    limit=4 if row[4]=='zh' else 8
    days={};out=[]
    for a in sorted(unique.values(),key=lambda a:a['date'],reverse=True):
        day=a['date'][:10]
        if days.get(day,0)>=limit:continue
        days[day]=days.get(day,0)+1;out.append(a)
    print(row[0],len(out),flush=True)
    return row[0],out
def run():
    with ThreadPoolExecutor(max_workers=18) as pool:return dict(pool.map(collect,ROWS))
if __name__=='__main__':
    path=ROOT/'headlines.json';d=json.loads(path.read_text());new=run()
    for name,items in new.items():
        if items:
            old=d['sections'].get(name,[]);combined={x['url'].split('?')[0]:x for x in old+items if x.get('url')}
            cutoff=datetime.now(timezone.utc)-timedelta(days=7);days={};keep=[]
            lang=next(r[4] for r in ROWS if r[0]==name)
            for a in sorted(combined.values(),key=lambda a:a['date'],reverse=True):
                t=stamp(a.get('date'));day=a['date'][:10]
                if not t or t<cutoff or days.get(day,0)>=(4 if lang=='zh' else 8):continue
                days[day]=days.get(day,0)+1;keep.append(a)
            d['sections'][name]=keep
        else:d['sections'].setdefault(name,[])
    d['updated']=datetime.now(timezone.utc).isoformat()
    path.write_text(json.dumps(d,ensure_ascii=False))
    print('International sources with newly retrieved articles:',sum(bool(v) for v in new.values()),'of',len(new))
