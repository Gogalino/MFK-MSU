import os
import sys
import time
import argparse
from datetime import datetime
from contextlib import suppress

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeoutError

LOGIN_URL = "https://lk.msu.ru/site/login"
REGISTER_TEXT = "Зарегистрироваться"
POLL_SECONDS = 10        # период опроса, сек, между полными раундами по всем курсам
INTRA_COURSE_DELAY = 3   # задержка между проверками соседних курсов, сек (вежливость)

def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def course_url(course_id: int | str) -> str:
    return f"https://lk.msu.ru/course/view?id={course_id}"

def fill_login_form(page, username: str, password: str):
    # 1) Наиболее общая попытка
    with suppress(PWTimeoutError):
        page.locator('input[type="email"], input[type="text"]').first.fill(username, timeout=3000)
        page.locator('input[type="password"]').first.fill(password, timeout=3000)
        with suppress(PWTimeoutError):
            page.locator('button[type="submit"]').first.click(timeout=2000)
            return
    # 2) Фолбэк по популярным селекторам
    candidates_user = [
        'input[name*="email"]', 'input[id*="email"]',
        'input[name*="login"]', 'input[id*="login"]',
        'input[name*="username"]', 'input[id*="username"]'
    ]
    candidates_pass = [
        'input[name*="pass"]', 'input[id*="pass"]',
        'input[name="password"]', 'input[id="password"]'
    ]
    filled = False
    for sel in candidates_user:
        with suppress(PWTimeoutError):
            page.locator(sel).first.fill(username, timeout=1500)
            filled = True
            break
    for sel in candidates_pass:
        with suppress(PWTimeoutError):
            page.locator(sel).first.fill(password, timeout=1500)
            break
    if not filled:
        raise RuntimeError("Не удалось найти поля логина/пароля. Обновите селекторы.")

    with suppress(PWTimeoutError):
        page.locator('button[type="submit"]').first.click(timeout=2000)
        return
    with suppress(PWTimeoutError):
        page.locator('form button').first.click(timeout=2000)

def is_logged_in(page) -> bool:
    with suppress(PWTimeoutError):
        if page.get_by_text("Выйти").first.is_visible(timeout=1000):
            return True
    with suppress(PWTimeoutError):
        if page.get_by_text("Личный кабинет").first.is_visible(timeout=1000):
            return True
    return False

def try_register(page) -> bool:
    btn = page.get_by_role("link", name=REGISTER_TEXT)
    if not btn.count():
        btn = page.get_by_text(REGISTER_TEXT, exact=True)
    if btn.count():
        btn.first.click()
        page.wait_for_load_state("networkidle", timeout=10_000)
        time.sleep(1)
        if page.get_by_text(REGISTER_TEXT, exact=True).count() == 0:
            return True
    return False

def check_one_course(page, course_id) -> bool:
    """
    Возвращает True, если удалось зарегистрироваться на указанный курс.
    Если кнопки нет — возвращает False.
    """
    url = course_url(course_id)
    print(f"[{now()}] Проверяю курс {course_id} → {url}")
    page.goto(url, wait_until="domcontentloaded")

    # Если кнопки нет, вероятно уже записаны или запись закрыта
    if page.get_by_text(REGISTER_TEXT, exact=True).count() == 0:
        print(f"[{now()}] Кнопки «{REGISTER_TEXT}» нет на курсе {course_id}.")
        return False

    print(f"[{now()}] Найдена кнопка «{REGISTER_TEXT}» на курсе {course_id}. Пытаюсь зарегистрироваться…")
    success = try_register(page)
    if success:
        print(f"[{now()}] Успех! Зарегистрирован на курс {course_id}.")
        return True
    else:
        print(f"[{now()}] Не удалось зарегистрироваться на курс {course_id} прямо сейчас.")
        return False

def parse_args():
    parser = argparse.ArgumentParser(description="MSU course auto-register")
    parser.add_argument("--ids", nargs="+", type=str, help="Список id курсов: 3813 4120 5001 ...")
    parser.add_argument("--keep", action="store_true",
                        help="Не выходить после первой удачной регистрации, продолжать мониторить все курсы.")
    parser.add_argument("--headful", action="store_true", help="Открыть браузер не в headless-режиме.")
    parser.add_argument("--poll", type=int, default=POLL_SECONDS,
                        help=f"Период опроса всех курсов (сек). По умолчанию {POLL_SECONDS}.")
    parser.add_argument("--intra-delay", type=int, default=INTRA_COURSE_DELAY,
                        help=f"Пауза между проверками соседних курсов (сек). По умолчанию {INTRA_COURSE_DELAY}.")
    return parser.parse_args()

def load_course_ids_from_env() -> list[str]:
    raw = os.getenv("MSU_COURSE_IDS", "").strip()
    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]

def main():
    load_dotenv()
    args = parse_args()

    username = os.getenv("MSU_LOGIN")
    password = os.getenv("MSU_PASSWORD")
    if not username or not password:
        print("Заполните MSU_LOGIN и MSU_PASSWORD в .env", file=sys.stderr)
        sys.exit(1)

    course_ids = args.ids or load_course_ids_from_env()
    if not course_ids:
        # Фолбэк на прежний одиночный сценарий (3813)
        course_ids = ["3813"]
    print(f"[init] Курсы к мониторингу: {', '.join(course_ids)}")

    headless = not args.headful
    poll_seconds = max(10, int(args.poll))
    intra_delay = max(0, int(args.intra_delay))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context()
        page = context.new_page()

        # Логин
        print(f"[{now()}] Открываю страницу логина…")
        page.goto(LOGIN_URL, wait_until="domcontentloaded")
        if not is_logged_in(page):
            fill_login_form(page, username, password)
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1000)
            if not is_logged_in(page):
                raise RuntimeError("Не удалось авторизоваться. Проверьте логин/пароль или селекторы.")
        print(f"[{now()}] Успешный вход.")

        # Главный цикл
        while True:
            any_success = False
            for i, cid in enumerate(course_ids, start=1):
                try:
                    success = check_one_course(page, cid)
                    any_success = any_success or success
                except Exception as e:
                    print(f"[{now()}] Ошибка при проверке курса {cid}: {e}")
                # Вежливая пауза между курсами
                if i < len(course_ids) and intra_delay:
                    time.sleep(intra_delay)

            if any_success and not args.keep:
                print(f"[{now()}] Есть успешная регистрация. Завершаю работу (без --keep).")
                break

            print(f"[{now()}] Раунд проверки завершён. Следующий через {poll_seconds} сек.")
            time.sleep(poll_seconds)

        context.close()
        browser.close()

if __name__ == "__main__":
    main()