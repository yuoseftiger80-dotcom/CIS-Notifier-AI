# main.py
import os
import time
import requests
import re
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from difflib import unified_diff

# ---- إعدادات تُحمَّل من Environment Variables (على Render ستضعها في لوحة الإعدادات) ----
BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
USERNAME = os.getenv("USERNAME")
PASSWORD = os.getenv("PASSWORD")
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "300"))  # افتراضي 300 ثانية = 5 دقائق
BASE_URL = "https://lmscis.com"

# صفحات المراقبة (تأكد أنها كاملة)
URLS = {
    "لوحة التحكم": "https://lmscis.com/my/",
    "المقررات الدراسية": "https://lmscis.com/my/courses.php",
    "لغة أجنبية 1": "https://lmscis.com/course/view.php?id=293",
    "مبادئ إدارة الأعمال": "https://lmscis.com/course/view.php?id=294",
    "مبادئ اقتصاد": "https://lmscis.com/course/view.php?id=291",
    "مبادئ القانون / نظم معلومات / عربي": "https://lmscis.com/course/view.php?id=292",
    "مبادئ المحاسبة المالية": "https://lmscis.com/course/view.php?id=295"
}

DATA_DIR = "old_data"
os.makedirs(DATA_DIR, exist_ok=True)

# ---- دالة إرسال رسالة لتليجرام ----
def send_telegram(text: str):
    if not BOT_TOKEN or not CHAT_ID:
        print("Telegram token or chat_id not set.")
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={"chat_id": CHAT_ID, "text": text})
        print("Telegram:", r.status_code)
    except Exception as e:
        print("Error sending telegram:", e)

# ---- تنظيف HTML واستخراج النص المفيد فقط ----
def extract_visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "meta", "noscript", "header", "footer", "svg", "iframe"]):
        tag.decompose()
    # حاول التركيز على المنطقة الرئيسية إن وُجدت
    main = soup.find("main") or soup.find("div", {"id":"region-main"}) or soup
    text = main.get_text(separator="\n", strip=True)
    # إزالة فراغات زائدة والأسطر القصيرة جداً
    lines = [re.sub(r'\s+', ' ', ln).strip() for ln in text.splitlines() if ln.strip()]
    # إرجاع نص منسق سطراً بسطر
    return "\n".join(lines)

# ---- تسجيل الدخول عبر requests.Session (يتعامل مع أي حقول hidden تلقائياً) ----
def login_session(session: requests.Session) -> bool:
    login_url = urljoin(BASE_URL, "/login/index.php")
    try:
        r = session.get(login_url, timeout=15)
    except Exception as e:
        print("Error loading login page:", e)
        return False
    soup = BeautifulSoup(r.text, "html.parser")
    form = soup.find("form")
    if not form:
        print("Login form not found on login page.")
        return False
    action = form.get("action") or login_url
    if not action.startswith("http"):
        action = urljoin(BASE_URL, action)
    payload = {}
    # جلب كل الحقول داخل الفورم (hidden + others)
    for inp in form.find_all("input"):
        name = inp.get("name")
        if not name:
            continue
        payload[name] = inp.get("value", "")
    # ضع اسم المستخدم وكلمة المرور في الحقول المناسبة (غالبًا 'username' و 'password')
    # إذا صفحة LMS لديك تستخدم أسماء مختلفة غيّرها هنا.
    payload["username"] = USERNAME
    payload["password"] = PASSWORD
    try:
        resp = session.post(action, data=payload, timeout=15)
        # تحقق سطحي: غالبًا بعد تسجيل الدخول ستتغيّر url أو يظهر رابط "تسجيل الخروج"
        if "login" in resp.url or "تسجيل" in resp.text or resp.status_code >= 400:
            print("Login may have failed (check credentials or site protection).")
            return False
        print("Logged in (or login response OK).")
        return True
    except Exception as e:
        print("Login request failed:", e)
        return False

# ---- مقارنة سطر بسطر وإرجاع الأسطر الجديدة (excerpt) ----
def get_added_lines(old_text: str, new_text: str, max_lines=6):
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    diff = list(unified_diff(old_lines, new_lines, lineterm=""))
    # unified_diff يعطي سياق، لكن نريد الأسطر التي تبدأ بـ '+' (في حالنا نتحقق بطريقة بديلة)
    added = []
    for line in diff:
        if line.startswith("+") and not line.startswith("+++"):
            added.append(line[1:].strip())
            if len(added) >= max_lines:
                break
    # بديل أبسط لو لم يظهر diff مناسب: حساب السطور الجديدة غير الموجودة في القديم
    if not added:
        added = [ln for ln in new_lines if ln not in old_lines][:max_lines]
    return added

# ---- فحص كل صفحة ----
def check_pages(session: requests.Session):
    for name, url in URLS.items():
        try:
            r = session.get(url, timeout=15)
            if r.status_code != 200:
                print(f"Failed to load {name} ({r.status_code})")
                continue
            new_text = extract_visible_text(r.text)
            file_path = os.path.join(DATA_DIR, f"{name}.txt")
            if not os.path.exists(file_path):
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(new_text)
                print(f"Initialized: {name}")
                continue
            with open(file_path, "r", encoding="utf-8") as f:
                old_text = f.read()
            if old_text.strip() != new_text.strip():
                added = get_added_lines(old_text, new_text, max_lines=6)
                excerpt = "\n".join(added) if added else "(هناك تحديث لكن لم يتم تحديد السطور الجديدة)"
                msg = f"📢 تحديث جديد في: {name}\n🔗 {url}\n\n{excerpt}"
                print("CHANGE:", name)
                send_telegram(msg)
                # احفظ النسخة الجديدة
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(new_text)
            else:
                print("No change:", name)
        except Exception as e:
            print("Error checking", name, e)

# ---- البرنامج الرئيسي ----
def main():
    print("Starting notifier...")
    session = requests.Session()
    session.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    logged = login_session(session)
    if not logged:
        send_telegram("⚠️ CIS Notifier: تعذّر تسجيل الدخول — تحقق من بيانات ENV أو حماية الموقع.")
        # نستمر بمحاولة إعادة تسجيل الدخول لاحقًا
    while True:
        try:
            # إذا فقدت الجلسة، حاول تسجيل الدخول مجدداً
            if not logged:
                logged = login_session(session)
            check_pages(session)
        except Exception as e:
            print("Main loop error:", e)
        time.sleep(CHECK_INTERVAL)

if __name__ == "__main__":
    main()
