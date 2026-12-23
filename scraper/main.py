import re
import time
import csv
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

from playwright.sync_api import sync_playwright


TZ = ZoneInfo("Asia/Taipei")

RANKING_URL = "https://www.nutaku.net/zh/events/ranking/"
NEWEST_URL = "https://www.nutaku.net/events/newest/"
CN_URL = "https://www.nutaku.net/cn/games/genre/tag/platform/os/dev/pub/cn/filter/price/features/status/ranking/"

RANKING_TOP = 15
NEWEST_TOP = 30
CN_LIMIT = 15

MASTER_LIMIT_PER_RUN = 60  # 每次最多補幾款遊戲（含 icon / 發行 / 開發）

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
DATA_DIR.mkdir(parents=True, exist_ok=True)
ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

MASTER_CSV = DATA_DIR / "game_master.csv"


def now_taipei():
    return datetime.now(TZ)


def today_str():
    return now_taipei().strftime("%Y-%m-%d")


def ts_str():
    return now_taipei().strftime("%Y-%m-%d %H:%M:%S")


def normalize_url(url: str) -> str:
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return "https://www.nutaku.net" + url
    return url


def extract_game_id(url: str) -> str:
    url = (url or "").split("?")[0]
    m = re.search(r"/games/([^/]+)/?$", url)
    if not m:
        return ""
    slug = m.group(1).strip().lower()
    blocked = {
        "genre", "tag", "platform", "os", "dev", "pub",
        "cn", "zh", "en", "filter", "price", "features", "status", "ranking"
    }
    if slug in blocked:
        return ""
    return slug


def auto_scroll(page, max_rounds=12, wait_ms=1200):
    last_h = 0
    for _ in range(max_rounds):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(wait_ms)
        h = page.evaluate("document.body.scrollHeight")
        if h == last_h:
            break
        last_h = h


def clean_game_name(text: str) -> str:
    if not text:
        return ""
    t = text.strip().replace("\r", "")
    first = t.split("\n", 1)[0].strip()
    first = re.sub(r"\s+", " ", first).strip()
    return first


def extract_game_links(page):
    anchors = page.query_selector_all("a[href*='/games/']")
    items = []
    seen = set()
    for a in anchors:
        href = normalize_url(a.get_attribute("href"))
        if not href:
            continue
        gid = extract_game_id(href)
        if not gid:
            continue
        if gid in seen:
            continue
        name = clean_game_name(a.inner_text() or "")
        if not name:
            continue
        items.append({"name": name, "url": href, "id": gid})
        seen.add(gid)
    return items


def click_next_if_exists(page):
    candidates = [
        "a[rel='next']",
        "a:has-text('Next')",
        "a:has-text('下一頁')",
        "a:has-text('下一页')",
        "button:has-text('Next')",
        "button:has-text('下一頁')",
        "button:has-text('下一页')",
    ]
    for sel in candidates:
        el = page.query_selector(sel)
        if el:
            try:
                el.scroll_into_view_if_needed()
                page.wait_for_timeout(300)
                el.click()
                page.wait_for_load_state("networkidle")
                return True
            except Exception:
                pass
    return False


def scrape_ranking(page):
    page.goto(RANKING_URL, wait_until="networkidle")
    auto_scroll(page)
    games = extract_game_links(page)[:RANKING_TOP]
    d = today_str()
    ts = ts_str()
    rows = []
    for idx, g in enumerate(games, start=1):
        rows.append([d, "排行", idx, g["name"], g["url"], g["id"], ts])
    return rows


def scrape_newest(page):
    page.goto(NEWEST_URL, wait_until="networkidle")
    auto_scroll(page)
    games = extract_game_links(page)[:NEWEST_TOP]
    d = today_str()
    ts = ts_str()
    rows = []
    for idx, g in enumerate(games, start=1):
        rows.append([d, "最新", idx, g["name"], g["url"], g["id"], ts])
    return rows


def scrape_cn(page, limit=CN_LIMIT):
    page.goto(CN_URL, wait_until="networkidle")
    d = today_str()
    ts = ts_str()
    rows = []
    collected_ids = set()
    seq = 1
    page_no = 1
    while seq <= limit:
        auto_scroll(page)
        games = extract_game_links(page)
        for g in games:
            if seq > limit:
                break
            if g["id"] in collected_ids:
                continue
            rows.append([d, "中文支援清單", seq, g["name"], g["url"], g["id"], page_no, ts])
            collected_ids.add(g["id"])
            seq += 1
        if seq > limit:
            break
        if not click_next_if_exists(page):
            break
        page_no += 1
        time.sleep(0.4)
    return rows


def write_csv(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def read_csv_map(path: Path, key_col: str):
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        out = {}
        for row in reader:
            k = (row.get(key_col) or "").strip()
            if k:
                out[k] = row
        return out


def write_csv_dicts(path: Path, fieldnames, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def url_to_lang_fallbacks(game_url: str):
    m = re.search(r"https://www\.nutaku\.net/(?:cn/|zh/)?games/([^/]+)/", game_url)
    if not m:
        return [game_url]
    slug = m.group(1)
    return [
        f"https://www.nutaku.net/cn/games/{slug}/",
        f"https://www.nutaku.net/zh/games/{slug}/",
        f"https://www.nutaku.net/games/{slug}/",
    ]


def scrape_icon_pub_dev_from_game_page(page, game_url: str):
    page.goto(game_url, wait_until="networkidle")
    page.wait_for_timeout(600)
    auto_scroll(page, max_rounds=3, wait_ms=700)

<<<<<<< Updated upstream
=======
    # 先抓 og:image（最穩）
>>>>>>> Stashed changes
    icon_url = ""
    try:
        el = page.query_selector("meta[property='og:image']")
        if el:
<<<<<<< Updated upstream
            icon_url = (el.get_attribute("content") or "").strip()
            icon_url = normalize_url(icon_url)
=======
            icon_url = el.get_attribute("content") or ""
            icon_url = normalize_url(icon_url.strip())
>>>>>>> Stashed changes
    except Exception:
        icon_url = ""

    body = page.inner_text("body")

    def pick(patterns):
        for pat in patterns:
            m = re.search(pat, body)
            if m:
                v = m.group(1).strip()
                if v:
                    return v
        return ""

    pub = pick([
        r"Publisher:\s*([^\n\r]+)",
        r"发行商[:：]\s*([^\n\r]+)",
        r"發行商[:：]\s*([^\n\r]+)",
    ])

    dev = pick([
        r"Developer:\s*([^\n\r]+)",
        r"开发商[:：]\s*([^\n\r]+)",
        r"開發商[:：]\s*([^\n\r]+)",
    ])

    return icon_url, pub, dev


def build_master_targets(today_items, master_map, limit=20):
    targets = []
    seen = set()
    for it in today_items:
        u = it["url"]
        if not u or u in seen:
            continue
        seen.add(u)

        row = master_map.get(u)
        if not row:
            targets.append(u)
        else:
            icon = (row.get("圖示URL") or "").strip()
            pub = (row.get("發行商(原文)") or "").strip()
            dev = (row.get("開發商(原文)") or "").strip()
            if not icon or not pub or not dev:
                targets.append(u)

        if len(targets) >= limit:
            break
    return targets


def main():
    d = today_str()

    ranking_header = ["日期", "榜單來源", "名次", "遊戲名稱(原文)", "遊戲網址", "遊戲ID", "抓取時間(台北)"]
    newest_header = ["日期", "榜單來源", "排序序號", "遊戲名稱(原文)", "遊戲網址", "遊戲ID", "抓取時間(台北)"]
    cn_header = ["日期", "清單來源", "排序序號", "遊戲名稱(原文)", "遊戲網址", "遊戲ID", "頁碼", "抓取時間(台北)"]

    master_fields = ["遊戲網址", "遊戲名稱(原文)", "圖示URL", "發行商(原文)", "開發商(原文)", "最後更新日"]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})

        ranking_rows = scrape_ranking(page)
        newest_rows = scrape_newest(page)
        cn_rows = scrape_cn(page, CN_LIMIT)

        write_csv(DATA_DIR / "ranking_latest.csv", ranking_header, ranking_rows)
        write_csv(DATA_DIR / "newest_latest.csv", newest_header, newest_rows)
        write_csv(DATA_DIR / "cn_latest.csv", cn_header, cn_rows)

        write_csv(ARCHIVE_DIR / f"ranking_{d}.csv", ranking_header, ranking_rows)
        write_csv(ARCHIVE_DIR / f"newest_{d}.csv", newest_header, newest_rows)
        write_csv(ARCHIVE_DIR / f"cn_{d}.csv", cn_header, cn_rows)

        master_map = read_csv_map(MASTER_CSV, "遊戲網址")

        today_items = []
        seen_url = set()
        for rows in (ranking_rows, newest_rows, cn_rows):
            for r in rows:
                url = r[4]
                name = r[3]
                gid = r[5] if len(r) > 5 else ""
                if url and url not in seen_url:
                    today_items.append({"url": url, "name": name, "id": gid})
                    seen_url.add(url)

        targets = build_master_targets(today_items, master_map, limit=MASTER_LIMIT_PER_RUN)

        for u in targets:
<<<<<<< Updated upstream
            icon_url = ""
            pub = ""
            dev = ""
            for fu in url_to_lang_fallbacks(u):
                try:
                    icon_url, pub, dev = scrape_icon_pub_dev_from_game_page(page, fu)
                    if icon_url or pub or dev:
                        break
                except Exception:
                    continue

            name = ""
            for it in today_items:
                if it["url"] == u:
                    name = it["name"]
                    break
            name = name or master_map.get(u, {}).get("遊戲名稱(原文)", "") or u.rstrip("/").split("/")[-1]

            master_map[u] = {
                "遊戲網址": u,
                "遊戲名稱(原文)": name,
                "圖示URL": icon_url,
                "發行商(原文)": pub,
                "開發商(原文)": dev,
                "最後更新日": d,
            }
=======
          icon_url = ""
pub = ""
dev = ""
for fu in url_to_lang_fallbacks(u):
    try:
        icon_url, pub, dev = scrape_pub_dev_from_game_page(page, fu)
        if icon_url or pub or dev:
            break
    except Exception:
        continue

master_map[u] = {
    "遊戲網址": u,
    "遊戲名稱(原文)": name,
    "圖示URL": icon_url,
    "發行商(原文)": pub,
    "開發商(原文)": dev,
    "最後更新日": d,
}
>>>>>>> Stashed changes

        master_rows = [master_map[k] for k in sorted(master_map.keys())]
        write_csv_dicts(MASTER_CSV, master_fields, master_rows)

        browser.close()

    print(f"[OK] {d} wrote csv (ranking/newest/cn/master+icon). Please commit+push via GitHub Desktop (or upload via web).")


if __name__ == "__main__":
    main()
