import concurrent.futures
import datetime as dt
import email.utils
import hashlib
import json
import pathlib
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

P = pathlib.Path("data/property-news.json")

QUERIES = [
    ("파주 소식", "파주 부동산 OR 운정신도시", "30d"),
    ("파주 소식", "파주 산업단지 OR 파주 공장 OR 파주 개발", "30d"),
    ("파주 소식", "GTX-A 운정 OR 파주 분양 OR 파주 상가", "30d"),
    ("시장·거래 동향", "부동산 매매 거래량 OR 아파트 실거래가", "14d"),
    ("시장·거래 동향", "상가 임대 OR 오피스텔 수익률 OR 지식산업센터", "14d"),
    ("시장·거래 동향", "수도권 물류센터 OR 공장 창고 매매 임대", "14d"),
    ("정책·금융", "국토교통부 부동산 정책 OR 주택공급 대책", "14d"),
    ("정책·금융", "주택담보대출 OR DSR 규제 OR 부동산 금융", "14d"),
    ("정책·금융", "부동산 취득세 OR 양도세 OR 재건축 규제", "14d"),
]

VALID_CATEGORIES = {"파주 소식", "시장·거래 동향", "정책·금융"}

BLOCK_KEYWORDS = (
    "성폭행", "성추행", "살인", "마약", "폭행", "음주운전", "사망", "별세", "부고",
    "화학산업", "연예", "드라마", "예능", "아이돌", "축구", "야구", "골프", "배구",
    "농구", "운세", "오늘의 날씨", "주식 추천", "코인", "가상자산", "파주페이",
)

REALTY_KEYWORDS = (
    "부동산", "파주", "운정", "분양", "아파트", "상가", "오피스텔", "공장", "창고",
    "산업단지", "산단", "물류", "토지", "택지", "전세", "월세", "매매", "임대",
    "실거래", "집값", "재건축", "재개발", "국토부", "국토교통부", "LH", "청약",
    "대출", "주담대", "DSR", "금리", "취득세", "양도세", "종부세", "GTX", "철도",
    "지식산업센터", "건물", "빌딩", "건축", "주택", "공급", "입주", "상권",
)

SOURCE_SUFFIX_RE = re.compile(r"\s*[-–—|]\s*[^-–—|]{2,40}$")
COLUMN_PREFIX_RE = re.compile(r"^\[[^\]]{2,24}\]\s*")


def clean_title(raw_title: str, source: str) -> str:
    title = raw_title.strip()
    if source:
        esc = re.escape(source.strip())
        title = re.sub(rf"\s*[-–—|]\s*{esc}\s*$", "", title, flags=re.IGNORECASE).strip()
    title = re.sub(r"\s*[-–—|]\s*(?:www\.)?[a-z0-9.-]+\.[a-z]{2,}\s*$", "", title, flags=re.IGNORECASE).strip()
    return title


def fingerprint(title: str) -> str:
    stripped = COLUMN_PREFIX_RE.sub("", title)
    stripped = re.sub(r"[^가-힣a-zA-Z0-9]", "", stripped).lower()
    return stripped[:24]


def is_relevant(title: str, category: str) -> bool:
    if len(title) < 10:
        return False
    low = title.lower()
    if any(b in low for b in BLOCK_KEYWORDS):
        return False
    if category == "파주 소식" and not any(k in title for k in ("파주", "운정", "문산", "금촌", "교하", "탄현", "광탄", "조리", "법원", "월롱", "GTX")):
        return False
    return any(k in title for k in REALTY_KEYWORDS)


def collect(query_item):
    cat, term, window = query_item
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": f"{term} when:{window}", "hl": "ko", "gl": "KR", "ceid": "KR:ko"}
    )
    req = urllib.request.Request(url, headers={"User-Agent": "HitopNewsReader/2.0"})
    with urllib.request.urlopen(req, timeout=25) as f:
        root = ET.fromstring(f.read(3000000))
    out = []
    for item in root.findall("./channel/item")[:25]:
        raw_title = item.findtext("title", "").strip()
        link = item.findtext("link", "").strip()
        if not raw_title or not link.startswith("https://"):
            continue
        source = item.findtext("source", "").strip()
        title = clean_title(raw_title, source)
        if not is_relevant(title, cat):
            continue
        try:
            date = email.utils.parsedate_to_datetime(item.findtext("pubDate", "")).isoformat()
        except (ValueError, TypeError):
            date = ""
        key = hashlib.sha256((title.casefold() + "|" + source.casefold()).encode()).hexdigest()[:24]
        out.append(
            dict(
                id=key,
                title=title,
                url=link,
                source=source or "언론사",
                date=date,
                category=cat,
                score=5 if cat == "파주 소식" else 4,
            )
        )
    return out


def main():
    old = json.loads(P.read_text(encoding="utf-8")) if P.exists() else {"items": []}
    # Keep only valid, clean existing items that belong to the new categories
    items = {}
    for entry in old.get("items", []):
        cat = entry.get("category", "")
        if cat not in VALID_CATEGORIES:
            continue
        title = clean_title(entry.get("title", ""), entry.get("source", ""))
        if not is_relevant(title, cat):
            continue
        entry["title"] = title
        items[entry["id"]] = entry

    errors = []
    count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(collect, q): q[0] for q in QUERIES}
        for job in concurrent.futures.as_completed(jobs):
            try:
                for entry in job.result():
                    items.setdefault(entry["id"], entry)
                count += 1
            except Exception as exc:
                errors.append(f"{jobs[job]}: {type(exc).__name__}")

    if not count:
        raise SystemExit("All feeds failed; previous data retained")

    # Sort newest first and deduplicate near-identical headlines
    sorted_items = sorted(items.values(), key=lambda i: i.get("date", ""), reverse=True)
    deduped = []
    seen_fp = set()
    for entry in sorted_items:
        fp = fingerprint(entry["title"])
        if fp and fp in seen_fp:
            continue
        seen_fp.add(fp)
        deduped.append(entry)
        if len(deduped) >= 180:
            break

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    P.parent.mkdir(exist_ok=True)
    P.write_text(
        json.dumps({"updated": now, "errors": errors, "items": deduped}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    counts = {}
    for entry in deduped:
        counts[entry["category"]] = counts.get(entry["category"], 0) + 1
    print("Successful feeds:", count, "errors:", errors, "totals:", counts)


if __name__ == "__main__":
    main()
