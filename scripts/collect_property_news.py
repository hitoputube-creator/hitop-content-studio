import datetime as dt, json, pathlib, urllib.request, urllib.parse, xml.etree.ElementTree as ET, hashlib, concurrent.futures, email.utils
P=pathlib.Path("data/property-news.json")
queries=[("파주·운정","파주 운정 부동산 개발 분양"),("분양·공급","파주 운정 LH 토지 공급 낙찰"),("공장·창고","파주 공장 창고 산업단지"),("공장·창고","파주 산업단지 지정 변경 분양 입주 고시"),("공장·창고","파주 운정테크노밸리 법원산단 캠프스탠턴"),("상가·사무실","파주 운정 상가 상권"),("정책·시장","국토교통부 부동산 정책 실거래")]
def collect(q):
    cat,term=q
    lang="en" if cat.startswith("해외") else "ko"
    country="US" if lang=="en" else "KR"
    url="https://news.google.com/rss/search?"+urllib.parse.urlencode({"q":term+" when:7d","hl":lang,"gl":country,"ceid":country+":"+lang})
    req=urllib.request.Request(url,headers={"User-Agent":"HitopNewsReader/1.0"})
    with urllib.request.urlopen(req,timeout=25) as f: root=ET.fromstring(f.read(3000000))
    out=[]
    for i in root.findall("./channel/item")[:35]:
        title=i.findtext("title","").strip(); link=i.findtext("link","").strip()
        if not title or not link.startswith("https://"): continue
        source=i.findtext("source","")
        try: date=email.utils.parsedate_to_datetime(i.findtext("pubDate","")).isoformat()
        except (ValueError,TypeError): date=""
        key=hashlib.sha256((title.casefold()+"|"+source.casefold()).encode()).hexdigest()[:24]
        out.append(dict(id=key,title=title,url=link,source=source,date=date,category=cat,score=5 if cat in ["파주·운정","분양·공급","공장·창고"] else 4))
    return out
old=json.loads(P.read_text()) if P.exists() else {"items":[]}
items={i["id"]:i for i in old.get("items",[]) if not i.get("category","").startswith("해외")}
errors=[]; count=0
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    jobs={pool.submit(collect,q):q[0] for q in queries}
    for job in concurrent.futures.as_completed(jobs):
        try:
            for i in job.result(): items.setdefault(i["id"],i)
            count+=1
        except Exception as e: errors.append(jobs[job]+": "+type(e).__name__)
now=dt.datetime.now(dt.timezone.utc).isoformat()
if not count: raise SystemExit("All feeds failed; previous data retained")
P.parent.mkdir(exist_ok=True)
P.write_text(json.dumps({"updated":now,"errors":errors,"items":sorted(items.values(),key=lambda i:i["date"],reverse=True)[:500]},ensure_ascii=False,indent=2))
print("Successful feeds:",count,"errors:",errors)
