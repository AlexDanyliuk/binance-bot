"""
Binance Web3 Resilience Lab — Scraper голосів → Telegram
=========================================================
Версія БЕЗ Playwright — працює на безкоштовному PythonAnywhere

Встановлення:
    pip install requests python-dotenv beautifulsoup4 --user

Налаштування (.env у домашній папці ~/ ):
    TELEGRAM_TOKEN=<токен від @BotFather>
    TELEGRAM_CHAT_ID=<ваш chat_id від @userinfobot>

Запуск:
    python3 binance_votes_bot.py
    python3 binance_votes_bot.py --interval 30   # кожні 30 хвилин
"""

import argparse
import os
import re
import time
import json
import requests
from datetime import datetime
from dotenv import load_dotenv

# Завантажуємо .env з домашньої папки (PythonAnywhere)
load_dotenv(os.path.expanduser("~/.env"))

PAGE_URL = "https://www.binance.com/uk-UA/events/resiliencelabvotingforstudents"
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Referer": "https://www.binance.com/",
    "Cache-Control": "no-cache",
}


# ── Telegram ────────────────────────────────────────────────────────────────────
def send_telegram(text: str) -> bool:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("⚠️  Задайте TELEGRAM_TOKEN і TELEGRAM_CHAT_ID у файлі ~/.env")
        return False
    api_url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(api_url, json=payload, timeout=15)
        resp.raise_for_status()
        print("✅ Повідомлення відправлено в Telegram")
        return True
    except Exception as e:
        print(f"❌ Помилка Telegram: {e}")
        return False


# ── Спроба 1: прямий API Binance CMS ────────────────────────────────────────────
def try_cms_api() -> list[dict]:
    """
    Binance event-сторінки часто завантажують дані через внутрішній CMS API.
    Пробуємо кілька можливих endpoint'ів.
    """
    candidates = [
        "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query",
        "https://www.binance.com/bapi/growth/v1/public/activity/project/list",
        "https://www.binance.com/bapi/kyc/v1/public/polling/result",
        "https://www.binance.com/bapi/composite/v1/friendly/pgc/poll/result",
    ]

    api_headers = {
        **HEADERS,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "clienttype": "web",
        "lang": "uk-UA",
    }

    for url in candidates:
        try:
            resp = requests.get(url, headers=api_headers, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                found = search_json_for_projects(data)
                if found:
                    print(f"  ✅ API знайдено проекти: {url}")
                    return found
        except Exception:
            pass
    return []


# ── Спроба 2: парсинг HTML сторінки ─────────────────────────────────────────────
def try_html_parse() -> list[dict]:
    """Завантажуємо HTML і шукаємо дані про голоси."""
    try:
        resp = requests.get(PAGE_URL, headers=HEADERS, timeout=30)
        html = resp.text
        print(f"  📄 HTML завантажено ({len(html)} байт)")

        projects = []

        # Шукаємо JSON у скриптах Next.js (__NEXT_DATA__)
        match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
        if match:
            print("  🔍 Знайдено __NEXT_DATA__, парсимо...")
            try:
                data = json.loads(match.group(1))
                projects = search_json_for_projects(data)
                if projects:
                    return projects
            except json.JSONDecodeError:
                pass

        # Шукаємо inline JSON з голосами
        json_blocks = re.findall(r'\{[^{}]*"poll_votes"\s*:\s*\d+[^{}]*\}', html)
        for block in json_blocks:
            try:
                obj = json.loads(block)
                name = obj.get("name") or obj.get("title") or obj.get("projectName")
                votes = obj.get("poll_votes") or obj.get("votes") or obj.get("voteCount")
                if name and votes is not None:
                    projects.append({"name": name, "votes": int(votes)})
            except Exception:
                pass

        if projects:
            return projects

        # Пробуємо з BeautifulSoup якщо встановлено
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")

            # Шукаємо патерни: число поруч з "голос" або "vote"
            texts = soup.get_text(separator="\n").split("\n")
            texts = [t.strip() for t in texts if t.strip()]

            for i, line in enumerate(texts):
                vote_match = re.search(r'(\d+)\s*(голос|vote)', line, re.IGNORECASE)
                if vote_match:
                    votes = int(vote_match.group(1))
                    # Шукаємо назву в попередніх рядках
                    for j in range(i - 1, max(0, i - 6), -1):
                        cand = texts[j]
                        if (2 < len(cand) < 100
                                and not re.match(r'^(\d+|https?:|Детальніше|More)$', cand, re.I)):
                            projects.append({"name": cand, "votes": votes})
                            break

        except ImportError:
            print("  ℹ️  beautifulsoup4 не встановлено — пропускаємо BS4 парсинг")

        return projects

    except Exception as e:
        print(f"  ⚠️  HTML помилка: {e}")
        return []


# ── Спроба 3: відомий Binance poll API ──────────────────────────────────────────
def try_known_poll_endpoints() -> list[dict]:
    """Пробуємо типові Binance poll/event endpoint'и з різними параметрами."""

    session = requests.Session()
    session.headers.update(HEADERS)

    # Спочатку відкриваємо головну щоб отримати cookies
    try:
        session.get("https://www.binance.com/", timeout=15)
    except Exception:
        pass

    endpoints = [
        {
            "url": "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query",
            "params": {"type": 1, "pageNo": 1, "pageSize": 20},
        },
        {
            "url": "https://www.binance.com/bapi/growth/v1/public/activity/online/listActivities",
            "params": {"pageIndex": 1, "pageSize": 20},
        },
        {
            "url": "https://www.binance.com/bapi/composite/v1/public/pgc/poll/list",
            "params": {},
        },
    ]

    api_headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "clienttype": "web",
        "lang": "uk-UA",
        "Referer": PAGE_URL,
    }
    session.headers.update(api_headers)

    for ep in endpoints:
        try:
            resp = session.get(ep["url"], params=ep["params"], timeout=10)
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    found = search_json_for_projects(data)
                    if found:
                        print(f"  ✅ Знайдено через: {ep['url']}")
                        return found
                except Exception:
                    pass
        except Exception:
            pass

    return []


# ── Рекурсивний пошук в JSON ─────────────────────────────────────────────────────
def search_json_for_projects(data, depth=0) -> list[dict]:
    results = []
    if depth > 12:
        return results

    if isinstance(data, dict):
        vote_keys = ["poll_votes", "votes", "voteCount", "voteNum", "totalVotes", "count"]
        name_keys = ["name", "title", "projectName", "label", "optionName", "teamName"]

        name = None
        votes = None
        for k in name_keys:
            if k in data and isinstance(data[k], str) and 2 <= len(data[k]) <= 100:
                name = data[k]
                break
        for k in vote_keys:
            if k in data and isinstance(data[k], (int, float)) and data[k] >= 0:
                votes = int(data[k])
                break

        if name and votes is not None:
            results.append({"name": name, "votes": votes})

        for v in data.values():
            results.extend(search_json_for_projects(v, depth + 1))

    elif isinstance(data, list):
        for item in data:
            results.extend(search_json_for_projects(item, depth + 1))

    return results


# ── Головна функція scrape ───────────────────────────────────────────────────────
def scrape_votes() -> list[dict]:
    projects = []

    print("\n  [1/3] Пробуємо CMS API...")
    projects = try_cms_api()

    if not projects:
        print("  [2/3] Пробуємо HTML парсинг...")
        projects = try_html_parse()

    if not projects:
        print("  [3/3] Пробуємо poll endpoints...")
        projects = try_known_poll_endpoints()

    # Дедублікація
    seen = set()
    unique = []
    for p in projects:
        key = p["name"].lower().strip()
        if key not in seen and len(key) > 1:
            seen.add(key)
            unique.append(p)

    unique.sort(key=lambda x: x["votes"], reverse=True)
    return unique


# ── Форматування ─────────────────────────────────────────────────────────────────
def format_message(projects: list[dict]) -> str:
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}

    lines = [
        "🏆 <b>Binance Web3 Resilience Lab</b>",
        "📊 Рейтинг проектів за голосами",
        f"🕐 {now}\n",
    ]

    for rank, proj in enumerate(projects, 1):
        medal = medals.get(rank, f"{rank}.")
        lines.append(f"{medal} {proj['name']} — <b>{proj['votes']}</b> голосів")

    total = sum(p["votes"] for p in projects)
    lines.append(f"\n👥 Всього голосів: {total}")
    lines.append(f"📋 Проектів: {len(projects)}")
    lines.append(f'🔗 <a href="{PAGE_URL}">Переглянути на Binance</a>')

    return "\n".join(lines)


# ── Run ──────────────────────────────────────────────────────────────────────────
def run():
    print(f"\n{'='*50}")
    print(f"🚀 Запуск: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}")
    print(f"{'='*50}")

    projects = scrape_votes()

    if not projects:
        msg = (
            "⚠️ <b>Не вдалося отримати дані</b>\n\n"
            "Binance захищає сторінку від автоматичних запитів.\n"
            f'🔗 <a href="{PAGE_URL}">Перевірте вручну</a>'
        )
        print("\n❌ Проекти не знайдено")
        send_telegram(msg)
        return

    print(f"\n✅ Знайдено {len(projects)} проектів:")
    for rank, p in enumerate(projects, 1):
        print(f"  {rank:2}. {p['name']} — {p['votes']} голосів")

    send_telegram(format_message(projects))


def main():
    parser = argparse.ArgumentParser(description="Binance Votes → Telegram (без Playwright)")
    parser.add_argument("--interval", type=int, default=0,
                        help="Інтервал в хвилинах (0 = один раз)")
    args = parser.parse_args()

    if args.interval > 0:
        print(f"⏰ Автооновлення кожні {args.interval} хв")
        while True:
            run()
            print(f"\n💤 Наступний запуск через {args.interval} хв...")
            time.sleep(args.interval * 60)
    else:
        run()


if __name__ == "__main__":
    main()
