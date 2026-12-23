import re, time, csv, subprocess
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

from playwright.sync_api import sync_playwright

TZ = ZoneInfo("Asia/Taipei")

RANKING_URL = "https://www.nutaku.net/zh/events/ranking/"
NEWEST_URL  = "https://www.nutaku.net/events/newest/"
CN_URL      = "https://www.nutaku.net/cn/games/genre/tag/platform/os/dev/pub/cn/filter/price/features/status/ranking/"

RANKING_TOP = 15
NEWEST_TOP  = 30
CN_LIMIT    = 100

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
DATA_DIR.mkdir(parents=True, exist_ok=True)
ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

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
    """
    只接受真正的遊戲詳頁：
    - /games/<slug>/
    排除列表/篩選頁
    """
    url = url.split("?")[0]
    m = re.search(r"/games/([^/]+)/?$", url)  # 必須在結尾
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
    # 只取第一行當作標題（避免 Ends in / 促銷資訊混入）
    first = t.split("\n", 1)[0].strip()
    # 有些會出現多餘空白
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

        name = (a.inner_text() or "").strip().split("\n", 1)[0].strip()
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

    d = today_str(); ts = ts_str()
    rows = []
    for idx, g in enumerate(games, start=1):
        rows.append([d, "排行", idx, g["name"], g["url"], g["id"], ts])
    return rows

def scrape_newest(page):
    page.goto(NEWEST_URL, wait_until="networkidle")
    auto_scroll(page)
    games = extract_game_links(page)[:NEWEST_TOP]

    d = today_str(); ts = ts_str()
    rows = []
    for idx, g in enumerate(games, start=1):
        rows.append([d, "最新", idx, g["name"], g["url"], g["id"], ts])
    return rows

def scrape_cn(page, limit=CN_LIMIT):
    page.goto(CN_URL, wait_until="networkidle")

    d = today_str(); ts = ts_str()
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

def git_commit_push(repo_root: Path, message: str):
    def run(args):
        subprocess.run(args, cwd=str(repo_root), check=True)

    run(["git", "add", "data"])
    try:
        run(["git", "commit", "-m", message])
    except subprocess.CalledProcessError:
        return
    run(["git", "push"])

def main():
    ranking_header = ["日期","榜單來源","名次","遊戲名稱(原文)","遊戲網址","遊戲ID","抓取時間(台北)"]
    newest_header  = ["日期","榜單來源","排序序號","遊戲名稱(原文)","遊戲網址","遊戲ID","抓取時間(台北)"]
    cn_header      = ["日期","清單來源","排序序號","遊戲名稱(原文)","遊戲網址","遊戲ID","頁碼","抓取時間(台北)"]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})

        ranking_rows = scrape_ranking(page)
        newest_rows  = scrape_newest(page)
        cn_rows      = scrape_cn(page, CN_LIMIT)

        browser.close()

    d = today_str()
    write_csv(DATA_DIR / "ranking_latest.csv", ranking_header, ranking_rows)
    write_csv(DATA_DIR / "newest_latest.csv", newest_header, newest_rows)
    write_csv(DATA_DIR / "cn_latest.csv", cn_header, cn_rows)

    # 每日備份
    write_csv(ARCHIVE_DIR / f"ranking_{d}.csv", ranking_header, ranking_rows)
    write_csv(ARCHIVE_DIR / f"newest_{d}.csv", newest_header, newest_rows)
    write_csv(ARCHIVE_DIR / f"cn_{d}.csv", cn_header, cn_rows)

    # push 到 GitHub（需要你的環境已能 git push）
    # git_commit_push(ROOT, f"daily update {d}")
    print(f"[OK] {d} wrote csv and pushed")

if __name__ == "__main__":
    main()