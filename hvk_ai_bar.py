import bisect
import bz2
import configparser
import ctypes
from ctypes import wintypes
import functools
import heapq
import logging
import logging.handlers
import os
import queue
import re
import sqlite3
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import winreg
import requests
import win32con
import win32gui
import win32process
from pynput import keyboard, mouse

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))



def _writable_dir(path):
    """True, якщо в теці можна створювати файли (Program Files - зазвичай ні)."""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".hvk_write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False


APPDATA_DIR = os.path.join(
    os.environ.get("APPDATA") or os.path.expanduser("~"), "HVK_AI_Bar"
)
# Дані (конфіг, база, словники) лежать поруч із програмою, а якщо там
# заборонено писати - у %APPDATA%\HVK_AI_Bar.
DATA_DIR = BASE_DIR if _writable_dir(BASE_DIR) else APPDATA_DIR
CONFIG_PATH = os.path.join(DATA_DIR, "config.ini")
LEGACY_CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")

log = logging.getLogger("hvk_ai_bar")


def setup_logging():
    """Журнал помилок. Набраний текст у журнал НЕ пишеться."""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            os.path.join(DATA_DIR, "hvk_ai_bar.log"),
            maxBytes=300_000,
            backupCount=1,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        log.addHandler(handler)
    except OSError:
        log.addHandler(logging.NullHandler())
    log.setLevel(logging.INFO)


def guarded(fn):
    """Виняток у callback pynput зупиняє слухача назавжди - не допускаємо."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            log.exception("%s failed", getattr(fn, "__name__", "callback"))
            return None

    return wrapper

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "HVK_AI_Bar"

BG_COLOR = "#1E1E1E"
BTN_BG = "#2D2D30"
BTN_CENTER_BG = "#36363A"
BTN_HOVER = "#3E3E42"
CLOSE_HOVER = "#C42B1C"
TEXT_COLOR = "#F3F3F3"
ACCENT_COLOR = "#4FC3F7"
AI_COLOR = "#C792EA"
HVK_PROCESS_NAMES = ("hvk.exe", "hotvirtualkeyboard.exe", "hvk32.exe")

# --- джерела словників (кожне має запасні дзеркала) --------------------------
_FW_RAW = (
    "https://raw.githubusercontent.com/hermitdave/"
    "FrequencyWords/master/content/2018/{lang}/{name}"
)
_FW_HF = (
    "https://huggingface.co/datasets/StephanAkkerman/"
    "frequency-words-2018/resolve/main/{lang}/{name}"
)
FREQ_URLS = {
    "uk": [
        _FW_RAW.format(lang="uk", name="uk_full.txt"),
        _FW_HF.format(lang="uk", name="uk_full.txt"),
    ],
    "en": [
        _FW_RAW.format(lang="en", name="en_50k.txt"),
        _FW_HF.format(lang="en", name="en_50k.txt"),
    ],
}
# Google Books (письмова мова): чистий список 10k для перевірки/підсилення EN
GOOGLE_EN_URLS = [
    "https://raw.githubusercontent.com/first20hours/google-10000-english/"
    "master/google-10000-english-usa-no-swears.txt",
]
VESUM_URL = (
    "https://raw.githubusercontent.com/brown-uk/"
    "dict_uk/master/data/dict/base.lst"
)

SHORT_WORDS = {
    "uk": {"я", "в", "у", "з", "і", "й", "а", "о"},
    "en": {"a", "i"},
}
ALL_SHORT = SHORT_WORDS["uk"] | SHORT_WORDS["en"]
UK_WORD_RE = re.compile(r"^[а-яіїєґ][а-яіїєґ'-]{0,34}$")
EN_WORD_RE = re.compile(r"^[a-z][a-z'-]{0,34}$")
BAD_CHARS_RE = re.compile(r"[ыэъёЫЭЪЁ0-9]")
# уламки токенізації субтитрів («didn't» → «didn» + «t»)
EN_JUNK = {
    "ll", "ve", "re", "didn", "don", "isn", "doesn", "wasn", "couldn",
    "wouldn", "shouldn", "aren", "haven", "hasn", "weren", "hadn", "ain",
    "em", "mm", "hmm", "uh", "um", "ah", "oh", "ha", "huh", "ya", "yeah",
}
UK_MAX_WORDS = 60000
EN_MAX_WORDS = 50000
DIC_WORD_RE = re.compile(r"^[a-zа-яіїєґ][a-zа-яіїєґ'-]*$")
WORD_CHAR_RE = re.compile(r"[а-яіїєґА-ЯІЇЄҐa-zA-Z'’ʼ-]")
APOS_TABLE = str.maketrans({"’": "'", "ʼ": "'", "`": "'"})

BOS = "<s>"
NG_USER_INC = 5
NG_STARTER = 8
LEARN_NEW_FREQ = 60
LEARN_BOOST = 40
MAX_NGRAMS = 250000
SMOOTH_K = 8              # згладжування n-грам користувача
CORPUS_K = 3              # згладжування n-грам корпусу
USER_MIX = 0.7            # вага особистих n-грам у суміші
CORPUS_MIX = 0.45         # вага n-грам корпусу
RECENT_WINDOW = 60        # скільки останніх слів вважаємо «свіжими»
RECENT_BONUS = 400
WORD_FREQ_CAP = 20000
NG_IMPORT_INC = 2         # вага n-грам при імпорті тексту
CORPUS_FILE = "hvk_corpus.db"
CORPUS_MAX_SENTENCES = 120000
# Tatoeba перенасичена прикладами про «Тома» і «Мері» - такі речення пропускаємо
CORPUS_SKIP_TOKENS = {"tom", "mary", "tom's", "mary's", "том", "мері"}
CONTEXT_LIMIT = 30
SENT_END = ".!?"
MID_PUNCT = ",;:"

DEFAULTS = {
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
    "ua_dict_path": "",
    "en_dict_path": "",
    "bar_height": "38",
    "num_suggestions": "3",
    "learn_enabled": "1",
    "smart_punct": "1",
}

STARTER_PHRASES = [
    "привіт як справи",
    "привіт як ти",
    "привіт що робиш",
    "привіт друже як справи",
    "привіт підкажи будь ласка",
    "доброго ранку як спалося",
    "доброго ранку гарного дня",
    "добрий день підкажіть будь ласка",
    "добрий вечір як пройшов день",
    "дякую велике за допомогу",
    "дякую за швидку відповідь",
    "дякую все добре",
    "будь ласка звертайся якщо що",
    "як справи що нового",
    "все добре а у тебе",
    "все нормально працюю потроху",
    "що робиш сьогодні ввечері",
    "які плани на сьогодні",
    "коли будеш вдома",
    "де ти зараз знаходишся",
    "я зараз зайнятий передзвоню пізніше",
    "вибач зараз не можу говорити",
    "напиши мені коли звільнишся",
    "домовилися тоді до зустрічі",
    "добре я тебе зрозумів",
    "згоден з тобою повністю",
    "немає проблем зараз зроблю",
    "секунду зараз подивлюся",
    "хвилину зараз перевірю інформацію",
    "на жаль зараз не вийде",
    "можливо трохи пізніше",
    "підкажи будь ласка скільки коштує",
    "скинь будь ласка посилання",
    "надішли мені номер телефону",
    "я вже на місці",
    "буду через десять хвилин",
    "трохи запізнюся вибач",
    "на добраніч солодких снів",
    "до завтра гарного вечора",
]

STARTER_PHRASES_EN = [
    "hi how are you",
    "hello how are you doing",
    "i am fine thank you",
    "thank you very much",
    "thanks for your help",
    "see you later",
    "good morning have a nice day",
    "good night sweet dreams",
    "what are you doing",
    "i will call you later",
    "sorry i can't talk right now",
    "let me know when you are free",
    "i am on my way",
    "i will be there in ten minutes",
    "please send me the link",
    "can you help me please",
    "no problem i will do it",
    "sounds good to me",
    "i don't know",
    "i think so",
    "what do you think",
    "how was your day",
    "talk to you soon",
    "have a great weekend",
    "i am at home",
]

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_BACK = 0x08

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_LOCATIONCHANGE = 0x800B
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002

ULONG_PTR = (
    ctypes.c_uint64
    if ctypes.sizeof(ctypes.c_void_p) == 8
    else ctypes.c_uint32
)

WinEventProcType = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_USER32 = None


def _u32():
    """Власний екземпляр user32 з правильними сигнатурами (64-біт safe).
    Окремий WinDLL, щоб не змінювати argtypes, які виставляє pynput."""
    global _USER32
    if _USER32 is None:
        u = ctypes.WinDLL("user32")
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetParent.argtypes = [wintypes.HWND]
        u.GetParent.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetKeyboardLayout.argtypes = [wintypes.DWORD]
        u.GetKeyboardLayout.restype = wintypes.HKL
        u.MapVirtualKeyExW.argtypes = [
            wintypes.UINT,
            wintypes.UINT,
            wintypes.HKL,
        ]
        u.MapVirtualKeyExW.restype = wintypes.UINT
        u.ToUnicodeEx.argtypes = [
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_ubyte),
            wintypes.LPWSTR,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.HKL,
        ]
        u.ToUnicodeEx.restype = ctypes.c_int
        u.GetKeyState.argtypes = [ctypes.c_int]
        u.GetKeyState.restype = ctypes.c_short
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = ctypes.c_short
        u.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(INPUT),
            ctypes.c_int,
        ]
        u.SendInput.restype = wintypes.UINT
        u.SetWinEventHook.argtypes = [
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HMODULE,
            WinEventProcType,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        u.SetWinEventHook.restype = wintypes.HANDLE
        u.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        u.UnhookWinEvent.restype = wintypes.BOOL
        _USER32 = u
    return _USER32


VK_LCTRL, VK_RCTRL, VK_LALT, VK_RALT = 0xA2, 0xA3, 0xA4, 0xA5
VK_LWIN, VK_RWIN = 0x5B, 0x5C


def shortcut_active():
    """True, якщо затиснуто Ctrl/Alt/Win (але не AltGr). Читаємо реальний стан
    клавіш, а не ведемо власний набір: пропущений keyup не «залипає»."""
    try:
        u = _u32()
        down = lambda vk: bool(u.GetAsyncKeyState(vk) & 0x8000)
        lctrl, rctrl = down(VK_LCTRL), down(VK_RCTRL)
        lalt, ralt = down(VK_LALT), down(VK_RALT)
        if down(VK_LWIN) or down(VK_RWIN):
            return True
        altgr = ralt and lctrl and not rctrl
        if altgr:
            return False
        return lctrl or rctrl or lalt or ralt
    except Exception:
        return False


# ----------------------------------------------------------------------------
# Допоміжні функції
# ----------------------------------------------------------------------------
def _make_vk_input(vk, flags=0):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = vk
    inp.union.ki.wScan = 0
    inp.union.ki.dwFlags = flags
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = 0
    return inp


def _make_unicode_input(ch, flags=0):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = 0
    inp.union.ki.wScan = ord(ch)
    inp.union.ki.dwFlags = KEYEVENTF_UNICODE | flags
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = 0
    return inp


def clean_token(word):
    """Нормалізує слово: нижній регістр, єдиний апостроф, без сміття."""
    if word == BOS:
        return BOS
    w = word.translate(APOS_TABLE).lower()
    w = re.sub(r"[^а-яіїєґa-z'-]", "", w)
    return w.strip("'-")


def detect_word_lang(word):
    return "uk" if re.search(r"[а-яА-ЯіІїЇєЄґҐ]", word) else "en"


def cap_first(text):
    return text[:1].upper() + text[1:] if text else text


def is_autostart_enabled():
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, APP_REG_NAME)
            return bool(val)
    except Exception:
        return False


def set_autostart(enable):
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enable:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    script = os.path.abspath(__file__)
                    cmd = f'"{sys.executable}" "{script}"'
                winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_REG_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


def get_active_language():
    try:
        user32 = _u32()
        hwnd = user32.GetForegroundWindow()
        thread_id = user32.GetWindowThreadProcessId(hwnd, None)
        klid = user32.GetKeyboardLayout(thread_id) or 0
        return "uk" if (klid & 0xFFFF) == 0x0422 else "en"
    except Exception:
        return "uk"


def paste_text_instantly(text_to_paste, backspace_count=0):
    events = []
    for _ in range(backspace_count):
        events.append(_make_vk_input(VK_BACK, 0))
        events.append(_make_vk_input(VK_BACK, KEYEVENTF_KEYUP))

    for ch in text_to_paste:
        code = ord(ch)
        if code > 0xFFFF:
            high = 0xD800 + ((code - 0x10000) >> 10)
            low = 0xDC00 + ((code - 0x10000) & 0x3FF)
            for surrogate in (chr(high), chr(low)):
                events.append(_make_unicode_input(surrogate, 0))
                events.append(_make_unicode_input(surrogate, KEYEVENTF_KEYUP))
        else:
            events.append(_make_unicode_input(ch, 0))
            events.append(_make_unicode_input(ch, KEYEVENTF_KEYUP))

    if not events:
        return
    arr = (INPUT * len(events))(*events)
    sent = _u32().SendInput(len(events), arr, ctypes.sizeof(INPUT))
    if sent != len(events):
        log.warning("SendInput: sent %s of %s events", sent, len(events))


# ----------------------------------------------------------------------------
# Конфіг і база
# ----------------------------------------------------------------------------
def load_config():
    data = dict(DEFAULTS)
    cfg = configparser.ConfigParser(interpolation=None)
    cfg_file = CONFIG_PATH if os.path.exists(CONFIG_PATH) else LEGACY_CONFIG_PATH
    if os.path.exists(cfg_file):
        try:
            cfg.read(cfg_file, encoding="utf-8")
            if "SETTINGS" in cfg:
                data.update(dict(cfg["SETTINGS"]))
        except Exception:
            pass
    try:
        n = int(data.get("num_suggestions", "3"))
        data["num_suggestions"] = str(max(3, min(5, n)))
    except ValueError:
        data["num_suggestions"] = "3"
    return data


def save_config(settings_dict):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["SETTINGS"] = {k: str(v) for k, v in settings_dict.items()}
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        cfg.write(f)


def resolve_db_path(ua_dict_path, en_dict_path):
    ref_path = ua_dict_path or en_dict_path
    candidates = []
    if ref_path:
        candidates.append(os.path.dirname(os.path.abspath(ref_path)))
    candidates.append(DATA_DIR)
    for d in candidates:
        if os.path.isdir(d) and _writable_dir(d):
            return os.path.join(d, "hvk_context_memory.db")
    return os.path.join(DATA_DIR, "hvk_context_memory.db")


def init_schema(conn):
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS user_words "
        "(word TEXT PRIMARY KEY, freq INTEGER)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS ngrams "
        "(ctx TEXT, next TEXT, freq INTEGER, PRIMARY KEY (ctx, next))"
    )
    c.execute("CREATE TABLE IF NOT EXISTS blocked (word TEXT PRIMARY KEY)")
    c.execute(
        "CREATE TABLE IF NOT EXISTS word_case "
        "(word TEXT PRIMARY KEY, cap INTEGER, low INTEGER)"
    )
    conn.commit()


def clear_learned_memory(ua_dict_path, en_dict_path):
    db_path = resolve_db_path(ua_dict_path, en_dict_path)
    if not os.path.exists(db_path):
        return
    conn = sqlite3.connect(db_path)
    try:
        init_schema(conn)
        for table in (
            "user_words", "ngrams", "blocked", "word_case",
            "word_pairs", "word_trigrams",
        ):
            try:
                conn.execute(f"DELETE FROM {table}")
            except sqlite3.Error:
                pass
        conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()


def valid_len(word):
    return (2 <= len(word) <= 35) or word in ALL_SHORT


def _http_get_text(urls, timeout=30, retries=2):
    """Пробує джерела по черзі; повертає текст (UTF-8) або None."""
    for url in urls:
        for attempt in range(retries):
            try:
                resp = requests.get(url, timeout=timeout)
                if resp.status_code == 200 and resp.content:
                    resp.encoding = "utf-8"
                    return resp.text
            except requests.RequestException:
                pass
            if attempt + 1 < retries:
                time.sleep(0.6)
    return None


def _parse_freq_lines(text, word_re, min_count, extra_bad=()):
    """Рядки «слово кількість» -> [(слово, кількість)]; файл уже відсортований."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        w = parts[0].translate(APOS_TABLE).lower()
        if (
            not word_re.match(w)
            or BAD_CHARS_RE.search(w)
            or w.endswith(("'", "-"))
            or w in extra_bad
            or not valid_len(w)
        ):
            continue
        try:
            cnt = int(parts[1])
        except ValueError:
            continue
        if cnt >= min_count:
            out.append((w, cnt))
    return out


def _weight(count, top):
    """5..5000, повільне спадання: рідкі слова не «тонуть» нижче навчених."""
    return 5 + int(4995 * (count / top) ** 0.35)


def _parse_lemmas(text):
    lemmas = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tok = re.split(r"[\s/]", line, maxsplit=1)[0].lower().translate(APOS_TABLE)
        if UK_WORD_RE.match(tok) and not BAD_CHARS_RE.search(tok):
            lemmas.add(tok)
    return lemmas


def _lemma_stems(lemmas):
    """Основи лем (без 0-3 останніх літер) - дешева перевірка відмінкових форм."""
    stems = set()
    for lemma in lemmas:
        if len(lemma) < 4:
            continue
        for cut in range(4):
            s = lemma[: len(lemma) - cut]
            if len(s) >= 4:
                stems.add(s)
    return stems


def _is_inflection(word, stems):
    for cut in range(0, 4):
        s = word[: len(word) - cut]
        if len(s) >= 4 and s in stems:
            return True
    return False


def build_uk_scores(progress_cb=None):
    """Українська: частоти OpenSubtitles + перевірка за ВЕСУМ (леми й форми)."""
    if progress_cb:
        progress_cb("UA: завантаження частотного словника...")
    text = _http_get_text(FREQ_URLS["uk"])
    if not text:
        return {}
    freq = _parse_freq_lines(text, UK_WORD_RE, min_count=3)
    if not freq:
        return {}

    if progress_cb:
        progress_cb("UA: завантаження ВЕСУМ (перевірка слів)...")
    lemma_text = _http_get_text([VESUM_URL])
    lemmas = _parse_lemmas(lemma_text) if lemma_text else set()
    stems = _lemma_stems(lemmas) if lemmas else set()

    top = freq[0][1]
    scores = {}
    for w, cnt in freq:
        if lemmas:
            if w in lemmas:
                bonus = 15
            elif cnt >= 25:
                bonus = 0
            elif _is_inflection(w, stems):
                bonus = 5
            else:
                continue
        else:
            # без ВЕСУМ суворіший поріг, щоб не пропустити сміття
            if cnt < 10:
                continue
            bonus = 0
        scores[w] = max(scores.get(w, 0), _weight(cnt, top) + bonus)
        if len(scores) >= UK_MAX_WORDS:
            break

    for lemma in lemmas:
        if len(scores) >= UK_MAX_WORDS:
            break
        if lemma not in scores and valid_len(lemma):
            scores[lemma] = 4
    return scores


def build_en_scores(progress_cb=None):
    """Англійська: розмовна частота (субтитри) + письмова (Google 10k)."""
    if progress_cb:
        progress_cb("EN: завантаження частотного словника...")
    text = _http_get_text(FREQ_URLS["en"])
    if not text:
        return {}
    freq = _parse_freq_lines(text, EN_WORD_RE, min_count=20, extra_bad=EN_JUNK)
    if not freq:
        return {}

    if progress_cb:
        progress_cb("EN: завантаження списку популярних слів...")
    g_text = _http_get_text(GOOGLE_EN_URLS)
    google = []
    if g_text:
        for line in g_text.splitlines():
            w = line.strip().lower()
            if EN_WORD_RE.match(w) and valid_len(w) and w not in EN_JUNK:
                google.append(w)
    google_set = set(google)

    top = freq[0][1]
    scores = {}
    for w, cnt in freq:
        bonus = 150 if w in google_set else 0
        scores[w] = max(scores.get(w, 0), _weight(cnt, top) + bonus)
        if len(scores) >= EN_MAX_WORDS:
            break
    # слова зі списку Google, яких немає в субтитрах (формальна лексика)
    for rank, w in enumerate(google):
        if w not in scores:
            scores[w] = 40 + max(0, 200 - rank // 50)
    return scores


def _write_dic(path, scores):
    ordered = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for w, weight in ordered:
            f.write(f"{w}\t{weight}\n")
    os.replace(tmp, path)


def _seed_context_db(db_path):
    """Стартові фрази -> n-грами (MAX, тому повторне завантаження не
    затирає й не роздуває те, що вже вивчено)."""
    conn = sqlite3.connect(db_path)
    try:
        init_schema(conn)
        word_rows = []
        ngram_rows = {}
        for phrases, tok_re in (
            (STARTER_PHRASES, r"[а-яіїєґ'-]{1,35}"),
            (STARTER_PHRASES_EN, r"[a-z'-]{1,35}"),
        ):
            for phrase in phrases:
                tokens = [BOS] + re.findall(tok_re, phrase.lower())
                for i in range(1, len(tokens)):
                    w = tokens[i]
                    if valid_len(w):
                        word_rows.append((w, 300))
                    for n in (1, 2, 3):
                        if i - n < 0:
                            break
                        key = (" ".join(tokens[i - n:i]), w)
                        ngram_rows[key] = ngram_rows.get(key, 0) + NG_STARTER
        conn.executemany(
            "INSERT INTO user_words (word, freq) VALUES (?, ?) "
            "ON CONFLICT(word) DO UPDATE SET freq = MAX(freq, excluded.freq)",
            word_rows,
        )
        conn.executemany(
            "INSERT INTO ngrams (ctx, next, freq) VALUES (?, ?, ?) "
            "ON CONFLICT(ctx, next) DO UPDATE SET freq = MAX(freq, excluded.freq)",
            [(k[0], k[1], f) for k, f in ngram_rows.items()],
        )
        conn.commit()
    finally:
        conn.close()


def download_and_build_best_dict(target_dir, progress_cb=None):
    """Будує best_uk_custom.dic і best_en_custom.dic (слово<TAB>вага) та
    стартову базу фраз. Повертає dict з шляхами й кількістю слів.
    Якщо одне з джерел недоступне - решта все одно зберігається."""
    if not _writable_dir(target_dir):
        target_dir = DATA_DIR
        os.makedirs(target_dir, exist_ok=True)
    result = {
        "uk_path": "", "en_path": "", "uk_count": 0, "en_count": 0,
        "corpus_rows": 0,
    }

    uk_scores = build_uk_scores(progress_cb)
    if uk_scores:
        result["uk_path"] = os.path.join(target_dir, "best_uk_custom.dic")
        _write_dic(result["uk_path"], uk_scores)
        result["uk_count"] = len(uk_scores)

    en_scores = build_en_scores(progress_cb)
    if en_scores:
        result["en_path"] = os.path.join(target_dir, "best_en_custom.dic")
        _write_dic(result["en_path"], en_scores)
        result["en_count"] = len(en_scores)

    if not uk_scores and not en_scores:
        raise RuntimeError(
            "не вдалося завантажити жоден словник (перевірте інтернет/доступ до GitHub)"
        )

    if progress_cb:
        progress_cb("Формування бази контексту...")
    _seed_context_db(os.path.join(target_dir, "hvk_context_memory.db"))

    # Корпус речень - необов'язковий: без нього все працює, просто з меншою
    # «попередньою освітою» у передбаченні фраз.
    try:
        if progress_cb:
            progress_cb("Корпус: завантаження речень (Tatoeba)...")
        sources = {
            lang: _safe_iter(iter_tatoeba_sentences(code))
            for lang, code in CORPUS_CODES.items()
        }
        result["corpus_rows"] = build_corpus_db(
            os.path.join(target_dir, CORPUS_FILE), sources, progress_cb
        )
    except Exception:
        log.exception("corpus build failed")
    return result


# ----------------------------------------------------------------------------
# Попередньо навчена мовна модель (корпус речень) + імпорт власних текстів
# ----------------------------------------------------------------------------
TATOEBA_URL = (
    "https://downloads.tatoeba.org/exports/per_language/"
    "{code}/{code}_sentences.tsv.bz2"
)
CORPUS_CODES = {"uk": "ukr", "en": "eng"}
SENT_TOKEN_RE = re.compile(r"[a-zа-яіїєґ'’ʼ-]+")
URL_RE = re.compile(r"https?://\S+|www\.\S+|\S+@\S+\.\S+|[@#]\w+")


def sentence_tokens(text):
    """Речення -> список очищених слів (нижній регістр)."""
    out = []
    for m in SENT_TOKEN_RE.findall(text.lower().translate(APOS_TABLE)):
        tok = clean_token(m)
        if tok:
            out.append(tok)
    return out


def _usable_sentence(toks):
    if not (2 <= len(toks) <= 30):
        return False
    for t in toks:
        if not valid_len(t) or BAD_CHARS_RE.search(t) or t in CORPUS_SKIP_TOKENS:
            return False
    return True


def iter_tatoeba_sentences(code, max_lines=CORPUS_MAX_SENTENCES, timeout=30):
    """Стрімить .tsv.bz2 і віддає речення, не вантажачи весь файл."""
    resp = requests.get(
        TATOEBA_URL.format(code=code), stream=True, timeout=timeout
    )
    try:
        if resp.status_code != 200:
            return
        dec = bz2.BZ2Decompressor()
        buf = b""
        count = 0
        for chunk in resp.iter_content(65536):
            try:
                data = dec.decompress(chunk)
            except (OSError, EOFError, ValueError):
                break
            buf += data
            lines = buf.split(b"\n")
            buf = lines.pop()
            for line in lines:
                parts = line.decode("utf-8", "replace").rstrip("\r").split("\t")
                if len(parts) >= 3:
                    yield parts[2]
                    count += 1
                    if count >= max_lines:
                        return
            if dec.eof:
                break
    finally:
        resp.close()


def _safe_iter(gen):
    """Помилка мережі посеред стріму не повинна валити всю збірку."""
    try:
        yield from gen
    except Exception:
        log.exception("corpus source failed")


def build_corpus_db(db_path, sentences_by_lang, progress_cb=None):
    """Рахує n-грами (контекст 1-3 слова -> наступне) і пише у SQLite.
    Рядки з частотою < 2 відкидаються. Повертає кількість рядків."""
    tmp = db_path + ".tmp"
    for suffix in ("", "-journal"):
        try:
            os.remove(tmp + suffix)
        except OSError:
            pass
    conn = sqlite3.connect(tmp)
    rows = 0
    try:
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute(
            "CREATE TABLE corpus (ctx TEXT NOT NULL, next TEXT NOT NULL, "
            "freq INTEGER NOT NULL, PRIMARY KEY (ctx, next)) WITHOUT ROWID"
        )
        upsert = (
            "INSERT INTO corpus (ctx, next, freq) VALUES (?, ?, ?) "
            "ON CONFLICT(ctx, next) DO UPDATE SET freq = freq + excluded.freq"
        )
        batch = {}

        def flush():
            conn.executemany(
                upsert, [(c, n, f) for (c, n), f in batch.items()]
            )
            batch.clear()

        used = 0
        for lang, sentences in sentences_by_lang.items():
            for text in sentences:
                toks = sentence_tokens(text)
                if not _usable_sentence(toks):
                    continue
                seq = [BOS] + toks
                for i in range(1, len(seq)):
                    for n in (1, 2, 3):
                        if i - n < 0:
                            break
                        key = (" ".join(seq[i - n:i]), seq[i])
                        batch[key] = batch.get(key, 0) + 1
                used += 1
                if used % 5000 == 0:
                    flush()
                    conn.commit()
                    if progress_cb:
                        progress_cb(f"Корпус: оброблено {used} речень...")
        flush()
        conn.commit()
        conn.execute("DELETE FROM corpus WHERE freq < 2")
        conn.execute(
            "CREATE TABLE corpus_tot (ctx TEXT PRIMARY KEY, tot INTEGER NOT NULL) "
            "WITHOUT ROWID"
        )
        conn.execute(
            "INSERT INTO corpus_tot SELECT ctx, SUM(freq) FROM corpus GROUP BY ctx"
        )
        conn.commit()
        rows = conn.execute("SELECT COUNT(*) FROM corpus").fetchone()[0]
        conn.execute("VACUUM")  # без цього видалені рядки лишають файл величезним
    finally:
        conn.close()
    if rows == 0:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return 0
    os.replace(tmp, db_path)
    return rows


def import_text_into_db(db_path, text, max_chars=20_000_000):
    """Навчання зі свого тексту (експорт чатів, листи). Вагу має меншу, ніж
    живий набір. Повертає (кількість слів, кількість n-грам)."""
    text = URL_RE.sub(" ", text[:max_chars])
    word_counts = {}
    ng = {}
    for sentence in re.split(r"[.!?\u2026\n\r]+", text):
        toks = [
            t
            for t in sentence_tokens(sentence)
            if valid_len(t) and not BAD_CHARS_RE.search(t)
        ]
        if not toks:
            continue
        seq = [BOS] + toks[:60]
        for i in range(1, len(seq)):
            w = seq[i]
            word_counts[w] = word_counts.get(w, 0) + 1
            for n in (1, 2, 3):
                if i - n < 0:
                    break
                key = (" ".join(seq[i - n:i]), w)
                ng[key] = ng.get(key, 0) + NG_IMPORT_INC
        if len(ng) > 1_500_000:  # не даємо розростатись: прибираємо одиничні
            ng = {k: v for k, v in ng.items() if v > NG_IMPORT_INC}
    word_rows = [
        (w, LEARN_NEW_FREQ + min(c, 40) * 10)
        for w, c in word_counts.items()
        if c >= 2
    ]
    ng_rows = [(k[0], k[1], f) for k, f in ng.items() if f >= 2 * NG_IMPORT_INC]
    ng_rows.sort(key=lambda r: -r[2])
    ng_rows = ng_rows[:150000]
    conn = sqlite3.connect(db_path)
    try:
        init_schema(conn)
        conn.executemany(
            "INSERT INTO user_words (word, freq) VALUES (?, ?) "
            "ON CONFLICT(word) DO UPDATE SET freq = MAX(freq, excluded.freq)",
            word_rows,
        )
        conn.executemany(
            "INSERT INTO ngrams (ctx, next, freq) VALUES (?, ?, ?) "
            "ON CONFLICT(ctx, next) DO UPDATE SET freq = MAX(freq, excluded.freq)",
            ng_rows,
        )
        conn.commit()
    finally:
        conn.close()
    return len(word_rows), len(ng_rows)


# ----------------------------------------------------------------------------
# Діалог налаштувань
# ----------------------------------------------------------------------------
def _label(parent, text, size=10, pady=(12, 4)):
    tk.Label(
        parent,
        text=text,
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", size, "bold"),
    ).pack(anchor="w", padx=20, pady=pady)


def _flat_button(parent, text, command, fg=ACCENT_COLOR, padx=10):
    return tk.Button(
        parent,
        text=text,
        command=command,
        bg=BTN_BG,
        fg=fg,
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=padx,
        cursor="hand2",
    )


def _entry_row(parent, var, btn_text, btn_cmd):
    row = tk.Frame(parent, bg=BG_COLOR)
    row.pack(fill="x", padx=20)
    tk.Entry(
        row,
        textvariable=var,
        bg=BTN_BG,
        fg="#FFFFFF",
        insertbackground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10),
    ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
    _flat_button(row, btn_text, btn_cmd).pack(side="right", ipady=3)


def _option_menu(parent, var, values, width):
    menu = tk.OptionMenu(parent, var, *values)
    menu.config(
        bg=BTN_BG,
        fg="#FFFFFF",
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        highlightthickness=0,
        font=("Segoe UI", 9),
        width=width,
    )
    menu["menu"].config(bg=BTN_BG, fg="#FFFFFF")
    return menu


def _check(parent, text, var):
    tk.Checkbutton(
        parent,
        text=text,
        variable=var,
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        selectcolor=BTN_BG,
        activebackground=BG_COLOR,
        activeforeground="#FFFFFF",
        font=("Segoe UI", 9),
        cursor="hand2",
    ).pack(anchor="w", padx=20, pady=(6, 0))


def show_setup_dialog(current_settings, force_open=False, parent=None):
    s = dict(DEFAULTS)
    s.update(current_settings)
    api_key = s["gemini_api_key"].strip()
    ua_path = s["ua_dict_path"].strip()
    en_path = s["en_dict_path"].strip()
    cur_model = s["gemini_model"].strip() or DEFAULTS["gemini_model"]
    cur_num = s["num_suggestions"].strip()

    has_valid_dict = bool(
        (ua_path and os.path.isfile(ua_path))
        or (en_path and os.path.isfile(en_path))
    )
    if not force_open and has_valid_dict:
        return current_settings

    dialog = tk.Toplevel(parent) if parent else tk.Tk()
    dialog.title("Налаштування HVK AI Bar")
    dialog.geometry("560x640")
    dialog.resizable(False, False)
    dialog.configure(bg=BG_COLOR)
    dialog.attributes("-topmost", True)
    dialog.update_idletasks()
    x = (dialog.winfo_screenwidth() // 2) - 280
    y = (dialog.winfo_screenheight() // 2) - 320
    dialog.geometry(f"+{x}+{max(0, y)}")

    result = {}
    cancelled = {"flag": False}
    msgs = queue.Queue()
    busy = {"n": 0}  # скільки фонових операцій зараз виконується

    def on_close():
        if busy["n"]:
            status_var.set("Зачекайте: триває завантаження/навчання...")
            return
        cancelled["flag"] = True
        dialog.destroy()

    dialog.protocol("WM_DELETE_WINDOW", on_close)

    def poll():
        while True:
            try:
                fn = msgs.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                log.exception("dialog callback failed")
        try:
            if dialog.winfo_exists():
                dialog.after(100, poll)
        except tk.TclError:
            pass

    api_var = tk.StringVar(master=dialog, value=api_key)
    ua_var = tk.StringVar(master=dialog, value=ua_path)
    en_var = tk.StringVar(master=dialog, value=en_path)

    def paste_api():
        try:
            api_var.set(dialog.clipboard_get().strip())
        except Exception:
            pass

    def browse_ua():
        file_path = filedialog.askopenfilename(
            parent=dialog,
            title="Оберіть український словник",
            filetypes=[("Словники HVK", "*.dic;*.txt"), ("Усі файли", "*.*")],
        )
        if file_path:
            norm_path = os.path.normpath(file_path)
            ua_var.set(norm_path)
            if not en_var.get().strip():
                candidate_en = os.path.join(os.path.dirname(norm_path), "en.dic")
                if os.path.isfile(candidate_en):
                    en_var.set(candidate_en)

    def browse_en():
        file_path = filedialog.askopenfilename(
            parent=dialog,
            title="Оберіть англійський словник",
            filetypes=[("Словники HVK", "*.dic;*.txt"), ("Усі файли", "*.*")],
        )
        if file_path:
            en_var.set(os.path.normpath(file_path))

    _label(dialog, "1. Google Gemini API ключ (необов'язково):", pady=(14, 4))
    _entry_row(dialog, api_var, "Вставити", paste_api)
    _label(dialog, "2. Український словник (ua.dic):")
    _entry_row(dialog, ua_var, "Обрати файл...", browse_ua)
    _label(dialog, "3. Англійський словник (en.dic):")
    _entry_row(dialog, en_var, "Обрати файл...", browse_en)

    extra = tk.Frame(dialog, bg=BG_COLOR)
    extra.pack(fill="x", padx=20, pady=(14, 4))
    left = tk.Frame(extra, bg=BG_COLOR)
    left.pack(side="left", fill="x", expand=True)
    _label_small = lambda p, t: tk.Label(
        p, text=t, bg=BG_COLOR, fg=TEXT_COLOR, font=("Segoe UI", 9, "bold")
    ).pack(anchor="w")
    _label_small(left, "4. Кількість підказок:")
    num_var = tk.StringVar(
        master=dialog, value=cur_num if cur_num in ("3", "4", "5") else "3"
    )
    _option_menu(left, num_var, ("3", "4", "5"), 8).pack(anchor="w", pady=(4, 0))

    right = tk.Frame(extra, bg=BG_COLOR)
    right.pack(side="right", fill="x", expand=True)
    _label_small(right, "5. Модель Gemini:")
    models = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"]
    if cur_model not in models:
        models.insert(0, cur_model)
    model_var = tk.StringVar(master=dialog, value=cur_model)
    _option_menu(right, model_var, models, 22).pack(anchor="w", pady=(4, 0))

    autostart_var = tk.BooleanVar(master=dialog, value=is_autostart_enabled())
    learn_var = tk.BooleanVar(master=dialog, value=s["learn_enabled"] == "1")
    punct_var = tk.BooleanVar(master=dialog, value=s["smart_punct"] == "1")
    _check(dialog, "Запускати HVK AI Bar разом із Windows", autostart_var)
    _check(
        dialog,
        "Вчитися з того, що я пишу (слова та фрази, лише локально)",
        learn_var,
    )
    _check(
        dialog,
        "Розумна пунктуація (після підказки «слово ,» → «слово, »)",
        punct_var,
    )

    status_var = tk.StringVar(master=dialog, value="")
    tk.Label(
        dialog,
        textvariable=status_var,
        bg=BG_COLOR,
        fg=ACCENT_COLOR,
        font=("Segoe UI", 9),
        wraplength=520,
        justify="left",
    ).pack(anchor="w", padx=20, pady=(10, 0))

    btn_row = tk.Frame(dialog, bg=BG_COLOR)
    btn_row.pack(fill="x", padx=20, pady=(10, 4))
    btn_row2 = tk.Frame(dialog, bg=BG_COLOR)
    btn_row2.pack(fill="x", padx=20, pady=(4, 10))

    def on_download_best():
        cur_ua = ua_var.get().strip()
        if cur_ua and os.path.isdir(os.path.dirname(cur_ua)):
            target_dir = os.path.dirname(cur_ua)
        else:
            target_dir = DATA_DIR
        dl_btn.config(state="disabled")
        save_btn.config(state="disabled")
        busy["n"] += 1

        def worker():
            try:
                res = download_and_build_best_dict(
                    target_dir,
                    progress_cb=lambda m: msgs.put(lambda: status_var.set(m)),
                )

                def on_done():
                    parts = []
                    if res["uk_path"]:
                        ua_var.set(res["uk_path"])
                        parts.append(f"UA: {res['uk_count']}")
                    else:
                        parts.append("UA: не завантажено")
                    if res["en_path"]:
                        en_var.set(res["en_path"])
                        parts.append(f"EN: {res['en_count']}")
                    else:
                        parts.append("EN: не завантажено")
                    rows = res.get("corpus_rows", 0)
                    parts.append(
                        f"корпус фраз: {rows}" if rows else "корпус фраз: немає"
                    )
                    status_var.set("Готово! " + ", ".join(parts))
                    busy["n"] -= 1
                    dl_btn.config(state="normal")
                    save_btn.config(state="normal")

                msgs.put(on_done)
            except Exception as err:
                log.exception("dictionary download failed")
                err_text = str(err)  # `err` зникає після блоку except

                def on_err():
                    status_var.set(f"Помилка: {err_text}")
                    busy["n"] -= 1
                    dl_btn.config(state="normal")
                    save_btn.config(state="normal")

                msgs.put(on_err)

        threading.Thread(target=worker, daemon=True).start()

    def on_reset_memory():
        if not messagebox.askyesno(
            "Скинути пам'ять",
            "Видалити всі вивчені слова та фрази?\n"
            "Словники та стартову базу можна завантажити знову кнопкою вище.",
            parent=dialog,
        ):
            return
        try:
            clear_learned_memory(ua_var.get().strip(), en_var.get().strip())
            status_var.set("Навчену пам'ять скинуто.")
        except Exception as err:
            status_var.set(f"Не вдалося скинути: {err}")

    def on_save_and_start():
        entered_ua = ua_var.get().strip()
        entered_en = en_var.get().strip()
        if not entered_ua and not entered_en:
            messagebox.showwarning(
                "Увага", "Оберіть хоча б один словник!", parent=dialog
            )
            return
        new_cfg = dict(s)
        new_cfg["gemini_api_key"] = api_var.get().strip()
        new_cfg["gemini_model"] = model_var.get().strip()
        new_cfg["ua_dict_path"] = entered_ua
        new_cfg["en_dict_path"] = entered_en
        new_cfg["num_suggestions"] = num_var.get().strip()
        new_cfg["learn_enabled"] = "1" if learn_var.get() else "0"
        new_cfg["smart_punct"] = "1" if punct_var.get() else "0"
        try:
            save_config(new_cfg)
        except (OSError, ValueError) as err:
            messagebox.showerror(
                "Помилка", f"Не вдалося зберегти налаштування:\n{err}", parent=dialog
            )
            return
        set_autostart(autostart_var.get())
        result.update(new_cfg)
        dialog.destroy()

    dl_btn = _flat_button(
        btn_row,
        "Завантажити UA + EN словники та базу фраз",
        on_download_best,
    )
    dl_btn.pack(side="left", ipadx=4, ipady=6)

    save_btn = tk.Button(
        btn_row,
        text="Зберегти та запустити",
        command=on_save_and_start,
        bg="#007ACC",
        fg="#FFFFFF",
        activebackground="#005A9E",
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10, "bold"),
        cursor="hand2",
    )
    save_btn.pack(side="right", ipadx=14, ipady=5)

    def on_import_text():
        path = filedialog.askopenfilename(
            parent=dialog,
            title="Текст для навчання (експорт чатів, листи)",
            filetypes=[
                ("Текст", "*.txt;*.md;*.csv;*.json;*.log"),
                ("Усі файли", "*.*"),
            ],
        )
        if not path:
            return
        try:
            with open(path, "rb") as f:
                raw = f.read(20_000_000)
        except OSError as err:
            status_var.set(f"Не вдалося прочитати файл: {err}")
            return
        text = SwiftPredictor._decode_dic_bytes(raw)
        db = resolve_db_path(ua_var.get().strip(), en_var.get().strip())
        import_btn.config(state="disabled")
        status_var.set("Навчання з файлу...")
        busy["n"] += 1

        def worker():
            try:
                words, grams = import_text_into_db(db, text)
                msg = f"Навчено: {words} слів, {grams} фраз з файлу."
            except Exception as err:
                log.exception("import failed")
                msg = f"Помилка імпорту: {err}"

            def done():
                status_var.set(msg)
                busy["n"] -= 1
                import_btn.config(state="normal")

            msgs.put(done)

        threading.Thread(target=worker, daemon=True).start()

    _flat_button(
        btn_row2, "Скинути навчену пам'ять", on_reset_memory, fg="#FF8A80"
    ).pack(side="left", ipady=4)
    import_btn = _flat_button(
        btn_row2, "Навчити з текстового файлу...", on_import_text
    )
    import_btn.pack(side="left", padx=(8, 0), ipady=4)

    dialog.after(100, poll)
    if parent:
        try:
            dialog.wait_visibility()
            dialog.grab_set()
        except tk.TclError:
            pass
        dialog.wait_window(dialog)
    else:
        dialog.mainloop()

    if cancelled["flag"] and not force_open:
        sys.exit(0)
    return result if result else current_settings


# ----------------------------------------------------------------------------
# Предиктор (n-грами 2/3/4 + словник + нечіткий пошук)
# ----------------------------------------------------------------------------
class SwiftPredictor:
    """Мовна модель: словник + n-грами користувача + n-грами корпусу
    (SQLite, читається на льоту) + кеш недавніх слів + регістр слів."""

    def __init__(self, ua_dict_path, en_dict_path):
        self.ua_dict_path = ua_dict_path
        self.en_dict_path = en_dict_path
        self.db_path = resolve_db_path(ua_dict_path, en_dict_path)
        self.storage_dir = os.path.dirname(self.db_path)
        self.corpus_path = os.path.join(self.storage_dir, CORPUS_FILE)

        self.lock = threading.RLock()
        self.freq = {"uk": {}, "en": {}}
        self.display = {"uk": {}, "en": {}}
        self.sorted_words = {"uk": [], "en": []}
        self._bucket_cache = {}
        self._top_cache = {}
        self.ngrams = {}
        self.ngram_tot = {}
        self.pending = {}
        self.blocked = set()
        self.case_votes = {}
        self.recent = {}
        self._seq = 0
        self.corpus_conn = None
        self._corpus_cache = {}

        self._load()
        self._open_corpus()
        self.db_q = queue.Queue()
        self._writer = threading.Thread(target=self._writer_loop, daemon=True)
        self._writer.start()

    # ---- допоміжні статичні --------------------------------------------------
    @staticmethod
    def _detect_word_lang(word):
        return detect_word_lang(word)

    @staticmethod
    def _clean_token(word):
        return clean_token(word)

    # ---- словник ----------------------------------------------------------------
    def _set_word(self, lang, w, f, keep_max=False, insort=True):
        cur = self.freq[lang].get(w)
        if cur is None:
            self.freq[lang][w] = f
            if insort:
                bisect.insort(self.sorted_words[lang], w)
            self._bucket_cache.pop((lang, w[0]), None)
        elif (not keep_max) or f > cur:
            self.freq[lang][w] = f
            self._bucket_cache.pop((lang, w[0]), None)

    @staticmethod
    def _decode_dic_bytes(raw):
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw.decode("utf-16", errors="replace")
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError as err:
            if err.start >= len(raw) - 4:
                # файл обрізано посеред символу - це все ще UTF-8
                return raw[: err.start].decode("utf-8-sig", errors="replace")
            return raw.decode("cp1251", errors="replace")

    def _read_dic_file(self, file_path, forced_lang=None, base_boost=0):
        if not file_path or not os.path.isfile(file_path):
            return
        try:
            with open(file_path, "rb") as f:
                raw = f.read()
        except OSError:
            log.exception("cannot read dictionary")
            return
        lines = [
            ln.strip() for ln in self._decode_dic_bytes(raw).splitlines()
            if ln.strip()
        ]
        if not lines:
            return

        head = lines[:50]
        flat = lines[0].isdigit() or any("/" in ln for ln in head)
        total = len(lines)
        for idx, raw_line in enumerate(lines):
            parts = raw_line.split("\t")
            orig = parts[0].split("/")[0].strip().translate(APOS_TABLE)
            low = orig.lower()
            if not valid_len(low) or orig.isdigit():
                continue
            if not DIC_WORD_RE.match(low):
                continue
            lang = forced_lang or detect_word_lang(low)
            if len(parts) > 1 and parts[1].strip().isdigit():
                freq = int(parts[1]) + base_boost
            elif flat:
                freq = 5 + base_boost
            else:
                freq = max(1, (total - idx) // 500) + base_boost
            self._set_word(lang, low, freq, keep_max=True, insort=False)
            if orig != low and orig[:1].isupper():
                self.display[lang].setdefault(low, orig)
            elif orig == low:
                self.display[lang].pop(low, None)

    # ---- завантаження/відновлення БД --------------------------------------------
    def _load(self):
        self._read_dic_file(self.ua_dict_path, forced_lang="uk")
        self._read_dic_file(self.en_dict_path, forced_lang="en")
        custom_dic = os.path.join(self.storage_dir, "custom.dic")
        self._read_dic_file(custom_dic, forced_lang=None, base_boost=50)

        try:
            self._load_db()
        except sqlite3.OperationalError:
            # «database is locked», «unable to open» - файл не псуємо і не
            # перейменовуємо, просто працюємо без збереження
            log.exception("user database unavailable; running without saving")
            self.db_path = ":memory:"
            self._load_db()
        except sqlite3.DatabaseError:
            log.exception("user database is damaged; moving it aside")
            self._quarantine_db()
            try:
                self._load_db()
            except sqlite3.Error:
                log.exception("user database unusable; running without saving")
                self.db_path = ":memory:"
                self._load_db()

        for lang in ("uk", "en"):
            self.sorted_words[lang] = sorted(self.freq[lang])

    def _quarantine_db(self):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            src = self.db_path + suffix
            if os.path.exists(src):
                try:
                    os.replace(src, f"{self.db_path}.corrupt-{stamp}{suffix}")
                except OSError:
                    pass

    def _load_db(self):
        conn = sqlite3.connect(self.db_path)
        try:
            init_schema(conn)
            self._migrate_old_tables(conn)
            self._prune_ngrams(conn)
            c = conn.cursor()
            for w, f in c.execute("SELECT word, freq FROM user_words").fetchall():
                w = clean_token(w or "")
                if valid_len(w):
                    self._set_word(
                        detect_word_lang(w), w, f or 0, keep_max=True, insort=False
                    )
            for ctx, nxt, f in c.execute(
                "SELECT ctx, next, freq FROM ngrams"
            ).fetchall():
                if ctx and nxt:
                    self._ng_add_mem(ctx, nxt, f, replace=True)
            for (w,) in c.execute("SELECT word FROM blocked").fetchall():
                self.blocked.add(w)
            for w, cap, low in c.execute(
                "SELECT word, cap, low FROM word_case"
            ).fetchall():
                self.case_votes[w] = [cap or 0, low or 0]
                self._apply_case(w)
        finally:
            conn.close()

    @staticmethod
    def _migrate_old_tables(conn):
        c = conn.cursor()
        if c.execute("SELECT COUNT(*) FROM ngrams").fetchone()[0] > 0:
            return
        names = {
            r[0]
            for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "word_pairs" in names:
            c.execute(
                "INSERT OR IGNORE INTO ngrams (ctx, next, freq) "
                "SELECT prev_word, next_word, freq FROM word_pairs"
            )
        if "word_trigrams" in names:
            c.execute(
                "INSERT OR IGNORE INTO ngrams (ctx, next, freq) "
                "SELECT w1 || ' ' || w2, w3, freq FROM word_trigrams"
            )
        conn.commit()

    @staticmethod
    def _prune_ngrams(conn):
        """Лишає MAX_NGRAMS*0.8 найчастіших записів (а не «все нижче медіани»)."""
        c = conn.cursor()
        n = c.execute("SELECT COUNT(*) FROM ngrams").fetchone()[0]
        if n > MAX_NGRAMS:
            drop = n - int(MAX_NGRAMS * 0.8)
            c.execute(
                "DELETE FROM ngrams WHERE rowid IN "
                "(SELECT rowid FROM ngrams ORDER BY freq ASC LIMIT ?)",
                (drop,),
            )
            conn.commit()

    # ---- корпус (лише читання) -----------------------------------------------------
    def _open_corpus(self):
        self.corpus_conn = None
        if not os.path.isfile(self.corpus_path):
            return
        try:
            # лише SELECT-и; під self.lock, тому одне з'єднання на кілька потоків безпечне
            conn = sqlite3.connect(self.corpus_path, check_same_thread=False)
            conn.execute("SELECT 1 FROM corpus_tot LIMIT 1")
            self.corpus_conn = conn
        except sqlite3.Error:
            log.exception("corpus database unusable; ignoring it")
            self.corpus_conn = None

    def _corpus_lookup(self, ctx):
        """(сума, [(слово, частота)...]) для контексту; з кешем."""
        conn = self.corpus_conn
        if conn is None:
            return None
        hit = self._corpus_cache.get(ctx)
        if hit is not None:
            return hit
        try:
            row = conn.execute(
                "SELECT tot FROM corpus_tot WHERE ctx = ?", (ctx,)
            ).fetchone()
            if row:
                rows = conn.execute(
                    "SELECT next, freq FROM corpus WHERE ctx = ? "
                    "ORDER BY freq DESC LIMIT 40",
                    (ctx,),
                ).fetchall()
                res = (row[0], rows)
            else:
                res = (0, [])
        except sqlite3.Error:
            res = (0, [])
        if len(self._corpus_cache) > 4000:
            self._corpus_cache.clear()
        self._corpus_cache[ctx] = res
        return res

    # ---- запис у БД (один фоновий потік, пакетні коміти) ---------------------
    def _writer_loop(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            pass
        if self.db_path == ":memory:":
            try:
                init_schema(conn)
            except sqlite3.Error:
                pass
        pending = 0
        sql = {
            "word": (
                "INSERT INTO user_words (word, freq) VALUES (?, ?) "
                "ON CONFLICT(word) DO UPDATE SET freq = excluded.freq"
            ),
            "ngram": (
                "INSERT INTO ngrams (ctx, next, freq) VALUES (?, ?, ?) "
                "ON CONFLICT(ctx, next) DO UPDATE SET freq = excluded.freq"
            ),
            "case": (
                "INSERT INTO word_case (word, cap, low) VALUES (?, ?, ?) "
                "ON CONFLICT(word) DO UPDATE SET "
                "cap = excluded.cap, low = excluded.low"
            ),
            "block": "INSERT OR IGNORE INTO blocked (word) VALUES (?)",
        }
        while True:
            try:
                item = self.db_q.get(timeout=2)
            except queue.Empty:
                item = None
            if item is not None:
                kind = item[0]
                if kind == "stop":
                    try:
                        conn.commit()
                    except sqlite3.Error:
                        log.exception("final commit failed")
                    break
                try:
                    conn.execute(sql[kind], item[1:])
                    pending += 1
                except (sqlite3.Error, KeyError):
                    log.exception("db write failed (%s)", kind)
            if pending and (item is None or pending >= 50):
                try:
                    conn.commit()
                except sqlite3.Error:
                    log.exception("commit failed")
                pending = 0
        conn.close()

    def close(self):
        self.db_q.put(("stop",))
        self._writer.join(timeout=3)
        with self.lock:
            if self.corpus_conn is not None:
                try:
                    self.corpus_conn.close()
                except sqlite3.Error:
                    pass
                self.corpus_conn = None

    # ---- n-грами користувача --------------------------------------------------------
    def _ng_add_mem(self, ctx, nxt, value, replace=False):
        d = self.ngrams.setdefault(ctx, {})
        old = d.get(nxt, 0)
        new = value if replace else old + value
        d[nxt] = new
        self.ngram_tot[ctx] = self.ngram_tot.get(ctx, 0) + (new - old)
        return new

    def _is_known(self, tok):
        if tok == BOS:
            return True
        return tok in self.freq["uk"] or tok in self.freq["en"]

    # ---- регістр слів («Київ», «Іван») -------------------------------------------
    def _apply_case(self, w):
        cap, low = self.case_votes.get(w, (0, 0))
        lang = detect_word_lang(w)
        if cap >= 2 and cap > low:
            self.display[lang][w] = cap_first(w)
        elif low > cap:
            self.display[lang].pop(w, None)

    def _vote_case(self, w, raw):
        letters = re.sub(r"[^A-Za-zА-Яа-яІіЇїЄєҐґ]", "", raw)
        if len(letters) < 2:
            return
        if letters[0].isupper() and letters[1:].islower():
            idx = 0
        elif letters.islower():
            idx = 1
        else:
            return
        v = self.case_votes.setdefault(w, [0, 0])
        v[idx] += 1
        self._apply_case(w)
        self.db_q.put(("case", w, v[0], v[1]))

    # ---- недавні слова ---------------------------------------------------------------
    def _touch_recent(self, w):
        self._seq += 1
        self.recent[w] = self._seq
        if len(self.recent) > 600:
            cutoff = self._seq - RECENT_WINDOW
            self.recent = {k: v for k, v in self.recent.items() if v > cutoff}

    def _recent_bonus(self, w):
        v = self.recent.get(w)
        if v is None:
            return 0
        age = self._seq - v
        if age >= RECENT_WINDOW:
            return 0
        return int(RECENT_BONUS * (1 - age / RECENT_WINDOW))

    # ---- навчання ------------------------------------------------------------------------
    def learn(self, word, history, raw=None, sentence_start=False):
        """Вчить слово і n-грами (контекст 1..3 слів). history - попередні токени."""
        w = clean_token(word)
        if not valid_len(w):
            return False
        lang = detect_word_lang(w)
        with self.lock:
            self._touch_recent(w)
            if raw and not sentence_start and w not in ALL_SHORT:
                self._vote_case(w, raw)
            cur = self.freq[lang].get(w)
            if cur is None:
                cnt = self.pending.get(w, 0) + 1
                if cnt < 2:
                    self.pending[w] = cnt
                    if len(self.pending) > 3000:
                        self.pending.clear()
                    return False
                self.pending.pop(w, None)
                new_f = LEARN_NEW_FREQ
            else:
                new_f = min(cur + LEARN_BOOST, WORD_FREQ_CAP)
            self._set_word(lang, w, new_f)
            self._top_cache.clear()
            self.db_q.put(("word", w, new_f))

            hist = list(history[-3:])
            for n in (1, 2, 3):
                if len(hist) < n:
                    break
                ctx_tokens = hist[-n:]
                if not all(self._is_known(t) for t in ctx_tokens):
                    continue
                ctx = " ".join(ctx_tokens)
                new_val = self._ng_add_mem(ctx, w, NG_USER_INC)
                self.db_q.put(("ngram", ctx, w, new_val))
        return True

    def block_word(self, word):
        """«Більше не пропонувати»: слово зникає з підказок (і лишається у БД)."""
        w = clean_token(word)
        if not w:
            return False
        with self.lock:
            self.blocked.add(w)
            self._top_cache.clear()
            self.db_q.put(("block", w))
        return True

    # ---- передбачення наступного слова -----------------------------------------------
    def _next_dist(self, context):
        """Суміш: n-грами користувача (вага вища) + n-грами корпусу, з
        згладжуванням: контекст, побачений один раз, не дає «100 %»."""
        ctx = list(context[-3:])
        dist = {}
        weights = {3: 0.5, 2: 0.3, 1: 0.2}
        for n, wt in weights.items():
            if len(ctx) < n:
                continue
            key = " ".join(ctx[-n:])
            d = self.ngrams.get(key)
            if d:
                total = self.ngram_tot.get(key, 0)
                scale = wt * USER_MIX / (total + SMOOTH_K)
                for w, c in d.items():
                    dist[w] = dist.get(w, 0.0) + scale * c
            cp = self._corpus_lookup(key)
            if cp and cp[0]:
                tot, rows = cp
                scale = wt * CORPUS_MIX / (tot + CORPUS_K)
                for w, c in rows:
                    dist[w] = dist.get(w, 0.0) + scale * c
        return dist

    def _fmt(self, w, cap=False):
        if w == BOS:
            return w
        lang = detect_word_lang(w)
        form = self.display[lang].get(w, w)
        return cap_first(form) if cap else form

    def _extend_phrase(self, context, first, max_extra=2):
        """Продовжує слово до фрази, якщо користувач писав її кілька разів."""
        chain = list(context) + [first]
        extra = []
        for _ in range(max_extra):
            key = " ".join(chain[-2:])
            d = self.ngrams.get(key)
            if not d:
                break
            total = self.ngram_tot.get(key) or 1
            w, cnt = max(d.items(), key=lambda kv: kv[1])
            if (
                w == BOS
                or w in self.blocked
                or cnt < NG_STARTER
                or cnt / total < 0.6
            ):
                break
            extra.append(w)
            chain.append(w)
        return extra

    def predict_next(self, context, limit=3):
        if not context:
            return []
        max_extra = 2 if limit <= 3 else (1 if limit == 4 else 0)
        with self.lock:
            dist = self._next_dist(context)
            dist.pop(BOS, None)
            blocked = self.blocked
            ranked = heapq.nlargest(
                limit * 2 + min(len(blocked), 50),
                dist.items(),
                key=lambda kv: kv[1],
            )
            out, seen = [], set()
            for w, _ in ranked:
                if w in seen or w in blocked:
                    continue
                seen.add(w)
                rest = self._extend_phrase(context, w, max_extra)
                phrase = " ".join([self._fmt(w)] + [self._fmt(r) for r in rest])
                out.append(phrase)
                if len(out) >= limit:
                    break
        return out

    def top_words(self, lang, n, exclude=()):
        """Найчастіші слова мови - щоб кнопки не лишались порожніми."""
        with self.lock:
            cache = self._top_cache.get(lang)
            if cache is None:
                freq = self.freq[lang]
                cache = heapq.nlargest(80, freq, key=freq.get)
                self._top_cache[lang] = cache
            ex = {e.lower() for e in exclude}
            out = []
            for w in cache:
                if len(w) < 2 or w in ex or w in self.blocked:
                    continue
                out.append(self._fmt(w))
                if len(out) >= n:
                    break
        return out

    # ---- підказки по префіксу ---------------------------------------------------------
    @staticmethod
    def _osa(a, b, max_d=2):
        la, lb = len(a), len(b)
        if abs(la - lb) > max_d:
            return max_d + 1
        prev2 = None
        prev = list(range(lb + 1))
        for i in range(1, la + 1):
            cur = [i] + [0] * lb
            row_min = i
            for j in range(1, lb + 1):
                cost = 0 if a[i - 1] == b[j - 1] else 1
                v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
                if (
                    i > 1
                    and j > 1
                    and a[i - 1] == b[j - 2]
                    and a[i - 2] == b[j - 1]
                ):
                    v = min(v, prev2[j - 2] + 1)
                cur[j] = v
                if v < row_min:
                    row_min = v
            if row_min > max_d:
                return max_d + 1
            prev2, prev = prev, cur
        return prev[lb]

    def _bucket(self, lang, ch):
        key = (lang, ch)
        b = self._bucket_cache.get(key)
        if b is None:
            freq = self.freq[lang]
            words = [w for w in self.sorted_words[lang] if w[0] == ch]
            words.sort(key=lambda w: -freq[w])
            b = words[:6000]
            self._bucket_cache[key] = b
        return b

    def get_prefix_matches(
        self, prefix, context_words=None, lang=None, limit=3, cap_start=False
    ):
        p = clean_token(prefix)
        if not p:
            return []
        is_cap = prefix[:1].isupper() or cap_start
        lang = lang or detect_word_lang(p)
        with self.lock:
            dist = self._next_dist(context_words) if context_words else {}
            freq = self.freq[lang]
            words = self.sorted_words[lang]
            blocked = self.blocked
            recent = self.recent
            recent_bonus = self._recent_bonus

            def score(w):
                s = freq[w] + 20000 * dist.get(w, 0.0)
                if w in recent:
                    s += recent_bonus(w)
                return s

            lo = bisect.bisect_left(words, p)
            hi = bisect.bisect_left(words, p + "\uffff", lo)
            cand = words[lo:hi]
            if blocked:
                cand = [w for w in cand if w not in blocked]
            top = heapq.nlargest(limit, cand, key=score)
            results = [self._fmt(w, is_cap) for w in top]
            seen = set(top)

            if len(results) < limit and len(p) >= 2:
                max_d = 1 if len(p) <= 4 else 2
                lp = len(p)
                fuzzy = []
                for w in self._bucket(lang, p[0]):
                    if w in seen or w in blocked:
                        continue
                    lw = len(w)
                    d = None
                    if abs(lw - lp) <= max_d:
                        dd = self._osa(p, w, max_d)
                        if dd <= max_d:
                            d = dd
                    if d is None and lw > lp:
                        if self._osa(p, w[:lp], 1) == 1:
                            d = 1.5
                    if d is not None:
                        fuzzy.append((d, -score(w), w))
                fuzzy.sort()
                for _, _, w in fuzzy:
                    if len(results) >= limit:
                        break
                    results.append(self._fmt(w, is_cap))
                    seen.add(w)
        return results


# ----------------------------------------------------------------------------
# Пошук вікна HVK (з кешем PID)
# ----------------------------------------------------------------------------
_kernel32 = None
_PID_CACHE = {}


def _get_kernel32():
    global _kernel32
    if _kernel32 is None:
        k = ctypes.WinDLL("kernel32")
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        _kernel32 = k
    return _kernel32


def _pid_is_hvk(pid):
    now = time.monotonic()
    hit = _PID_CACHE.get(pid)
    if hit and now - hit[1] < 60:
        return hit[0]
    k = _get_kernel32()
    is_hvk = False
    h_proc = k.OpenProcess(0x1000, False, pid)
    if h_proc:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if k.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
            exe_name = os.path.basename(buf.value).lower()
            is_hvk = exe_name in HVK_PROCESS_NAMES or (
                "hvk" in exe_name and "svc" not in exe_name
            )
        k.CloseHandle(h_proc)
    _PID_CACHE[pid] = (is_hvk, now)
    return is_hvk


def find_hvk_window():
    found = {"hwnd": None, "rect": None, "pid": None}

    def enum_cb(hwnd, _):
        if found["hwnd"] or not win32gui.IsWindowVisible(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid == os.getpid() or not _pid_is_hvk(pid):
                return
            rect = win32gui.GetWindowRect(hwnd)
            if (rect[2] - rect[0]) > 200 and (rect[3] - rect[1]) > 80:
                found.update(hwnd=hwnd, rect=rect, pid=pid)
        except Exception:
            pass

    try:
        win32gui.EnumWindows(enum_cb, None)
    except Exception:
        pass
    return found["hwnd"], found["rect"], found["pid"]


# ----------------------------------------------------------------------------
# Оверлей-бар
# ----------------------------------------------------------------------------
class HVKOverlayBar:
    def __init__(self, settings, predictor):
        self.settings = settings
        self.predictor = predictor
        try:
            self.bar_height = int(settings.get("bar_height", "38"))
        except ValueError:
            self.bar_height = 38
        self.num_suggestions = max(
            3, min(5, int(settings.get("num_suggestions", "3")))
        )
        self.learning = settings.get("learn_enabled", "1") == "1"
        self.smart_punct = settings.get("smart_punct", "1") == "1"

        self.context_words = []
        self.current_prefix = ""
        self.current_lang = get_active_language()
        self.last_fg_hwnd = _u32().GetForegroundWindow()
        self.hvk_hwnd = None
        self.hvk_rect = None
        self.hvk_pid = None
        self.last_geometry = None
        self._last_scan = 0.0

        self.state_lock = threading.Lock()
        self.ai_request_id = 0
        self.kb_listener = None
        self.mouse_listener = None
        self._fg_hook = None
        self._fg_cb = None
        self._loc_hook = None
        self._loc_cb = None
        self._loc_pid = None
        self.is_injecting = False
        self.suspended = False
        self.after_space = False
        self.auto_space = False
        self.last_raw_word = ""
        self.reopened = ""
        self.ui_q = queue.SimpleQueue()
        self.http = requests.Session()
        self._ai_cache = {}

        K = keyboard.Key
        self._shift_keys = {
            getattr(K, n)
            for n in ("shift", "shift_l", "shift_r", "caps_lock")
            if hasattr(K, n)
        }
        self._mod_keys = {
            getattr(K, n)
            for n in (
                "ctrl", "ctrl_l", "ctrl_r", "alt", "alt_l", "alt_r",
                "alt_gr", "cmd", "cmd_l", "cmd_r",
            )
            if hasattr(K, n)
        }
        self._nav_keys = {
            getattr(K, n)
            for n in (
                "left", "right", "up", "down", "home", "end",
                "page_up", "page_down", "esc", "tab", "delete",
            )
            if hasattr(K, n)
        }

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG_COLOR)

        self.root.update_idletasks()
        self.bar_hwnd = _u32().GetParent(self.root.winfo_id())
        ex_style = win32gui.GetWindowLong(self.bar_hwnd, win32con.GWL_EXSTYLE)
        win32gui.SetWindowLong(
            self.bar_hwnd,
            win32con.GWL_EXSTYLE,
            ex_style | win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW,
        )

        self.lang_label = tk.Label(
            self.root,
            text="UA" if self.current_lang == "uk" else "EN",
            bg="#252526",
            fg=ACCENT_COLOR,
            font=("Segoe UI", 9, "bold"),
            width=3,
        )
        self.lang_label.pack(side="left", fill="y", padx=(2, 0), pady=3)

        self.buttons_frame = tk.Frame(self.root, bg=BG_COLOR)
        self.buttons_frame.pack(side="left", fill="both", expand=True)

        self.close_btn = tk.Button(
            self.root,
            text="✕",
            bg=BTN_BG,
            fg="#AAAAAA",
            activebackground=CLOSE_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10, "bold"),
            width=3,
            cursor="hand2",
            command=self.exit_app,
        )
        self.close_btn.pack(side="right", fill="y", padx=(2, 2), pady=3)
        self.close_btn.bind(
            "<Enter>",
            lambda _: self.close_btn.config(bg=CLOSE_HOVER, fg="#FFFFFF"),
        )
        self.close_btn.bind(
            "<Leave>",
            lambda _: self.close_btn.config(bg=BTN_BG, fg="#AAAAAA"),
        )

        self.settings_btn = tk.Button(
            self.root,
            text="⚙",
            bg=BTN_BG,
            fg="#AAAAAA",
            activebackground=BTN_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            font=("Segoe UI", 11),
            width=3,
            cursor="hand2",
            command=self.reopen_settings,
        )
        self.settings_btn.pack(side="right", fill="y", padx=(0, 0), pady=3)

        self.learn_btn = tk.Button(
            self.root,
            text="🧠" if self.learning else "⏸",
            bg=BTN_BG,
            fg=ACCENT_COLOR if self.learning else "#FF8A80",
            activebackground=BTN_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            font=("Segoe UI Emoji", 10),
            width=3,
            cursor="hand2",
            command=self.toggle_learning,
        )
        self.learn_btn.pack(side="right", fill="y", padx=(0, 0), pady=3)

        self.buttons = []
        self.current_suggestions = []
        self._build_suggestion_buttons()

        self.is_visible = False
        self.root.withdraw()  # з'явиться, коли знайдемо вікно HVK
        self._job = None
        self._job_lock = threading.Lock()
        self._job_evt = threading.Event()
        threading.Thread(target=self._job_loop, daemon=True).start()
        self._install_foreground_hook()
        self._pump_ui()
        self._track_hvk_position()

    # ---- робітник передбачень: важке не виконується у хуку клавіатури -------
    def _submit(self, fn):
        """Лишається лише остання задача: застарілі результати нікому не потрібні."""
        with self._job_lock:
            self._job = fn
        self._job_evt.set()

    def _job_loop(self):
        while True:
            self._job_evt.wait()
            self._job_evt.clear()
            with self._job_lock:
                fn, self._job = self._job, None
            if fn:
                try:
                    fn()
                except Exception:
                    log.exception("prediction job failed")

    # ---- UI-черга (усі зміни Tk тільки з головного потоку) -------------------
    def _ui(self, fn):
        self.ui_q.put(fn)

    def _pump_ui(self):
        try:
            while True:
                fn = self.ui_q.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        self.root.after(15, self._pump_ui)

    def toggle_learning(self):
        self.learning = not self.learning
        self.learn_btn.config(
            text="🧠" if self.learning else "⏸",
            fg=ACCENT_COLOR if self.learning else "#FF8A80",
        )

    def _build_suggestion_buttons(self):
        for btn in self.buttons:
            btn.destroy()
        self.buttons = []
        self.current_suggestions = [""] * self.num_suggestions
        center_idx = self.num_suggestions // 2
        for i in range(self.num_suggestions):
            base_bg = BTN_CENTER_BG if i == center_idx else BTN_BG
            btn = tk.Button(
                self.buttons_frame,
                text="",
                bg=base_bg,
                fg=TEXT_COLOR,
                activebackground=BTN_HOVER,
                activeforeground="#FFFFFF",
                relief="flat",
                bd=0,
                font=("Segoe UI", 11, "bold"),
                cursor="hand2",
                command=lambda idx=i: self.on_suggestion_click(idx),
            )
            btn.pack(side="left", fill="both", expand=True, padx=2, pady=3)
            btn.bind(
                "<Button-3>", lambda _e, idx=i: self.on_suggestion_rightclick(idx)
            )
            self.buttons.append(btn)

    # ---- хуки вікон ---------------------------------------------------------------
    def _install_foreground_hook(self):
        user32 = _u32()
        self._fg_cb = WinEventProcType(self._on_foreground_event)
        self._fg_hook = user32.SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND,
            EVENT_SYSTEM_FOREGROUND,
            0,
            self._fg_cb,
            0,
            0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        )

    def _ensure_location_hook(self, pid):
        """Підписка на рух вікна лише для процесу HVK (а не всієї системи)."""
        if pid == self._loc_pid:
            return
        user32 = _u32()
        if self._loc_hook:
            try:
                user32.UnhookWinEvent(self._loc_hook)
            except Exception:
                pass
            self._loc_hook = None
        self._loc_pid = pid
        if not pid:
            return
        self._loc_cb = WinEventProcType(self._on_location_event)
        self._loc_hook = user32.SetWinEventHook(
            EVENT_OBJECT_LOCATIONCHANGE,
            EVENT_OBJECT_LOCATIONCHANGE,
            0,
            self._loc_cb,
            pid,
            0,
            WINEVENT_OUTOFCONTEXT,
        )
        if not self._loc_hook:
            self._loc_pid = None  # спробуємо ще раз на наступному тику

    @guarded
    def _on_foreground_event(
        self, hHook, event, hwnd, idObject, idChild, tid, ms
    ):
        if (
            hwnd
            and hwnd != self.bar_hwnd
            and hwnd != self.hvk_hwnd
            and hwnd != self.last_fg_hwnd
        ):
            self.last_fg_hwnd = hwnd
            self._reset_context_buffer(clear_history=True)

    @guarded
    def _on_location_event(
        self, hHook, event, hwnd, idObject, idChild, tid, ms
    ):
        if hwnd and hwnd == self.hvk_hwnd and idObject == 0:
            self.root.after_idle(self._sync_position_fast)

    # ---- стан --------------------------------------------------------------------------
    def _reset_context_buffer(self, clear_history=False):
        with self.state_lock:
            self.current_prefix = ""
            if clear_history:
                self.context_words.clear()
            self.ai_request_id += 1
            self.after_space = False
            self.auto_space = False
            self.reopened = ""
        self._ui(lambda: self.update_buttons([]))

    def exit_app(self):
        user32 = _u32()
        for h in (self._fg_hook, self._loc_hook):
            if h:
                try:
                    user32.UnhookWinEvent(h)
                except Exception:
                    pass
        for listener in (self.kb_listener, self.mouse_listener):
            if listener:
                try:
                    listener.stop()
                except Exception:
                    pass
        try:
            self.predictor.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    def reopen_settings(self):
        self.suspended = True
        self.root.withdraw()
        self.is_visible = False
        self.last_geometry = None
        self._reset_context_buffer(clear_history=True)
        try:
            self.predictor.close()
        except Exception:
            pass
        try:
            updated = show_setup_dialog(
                self.settings, force_open=True, parent=self.root
            )
            self.settings.update(updated)
        finally:
            new_num = max(
                3, min(5, int(self.settings.get("num_suggestions", "3")))
            )
            if new_num != self.num_suggestions:
                self.num_suggestions = new_num
                self._build_suggestion_buttons()
            self.learning = self.settings.get("learn_enabled", "1") == "1"
            self.smart_punct = self.settings.get("smart_punct", "1") == "1"
            self.learn_btn.config(
                text="🧠" if self.learning else "⏸",
                fg=ACCENT_COLOR if self.learning else "#FF8A80",
            )
            try:
                self.predictor = SwiftPredictor(
                    self.settings.get("ua_dict_path", ""),
                    self.settings.get("en_dict_path", ""),
                )
            except Exception:
                log.exception("cannot rebuild predictor after settings")
                self.predictor = SwiftPredictor("", "")
            self._ai_cache.clear()
            self.suspended = False

    # ---- позиціонування ---------------------------------------------------------
    def _apply_rect_geometry(self, rect):
        left, top, right, bottom = rect
        width = right - left
        bar_y = top - self.bar_height
        if bar_y < 0:
            bar_y = bottom  # місця зверху немає - ставимо під клавіатурою
        geom = f"{width}x{self.bar_height}+{left}+{bar_y}"
        if geom != self.last_geometry:
            self.root.geometry(geom)
            self.last_geometry = geom
        if not self.is_visible:
            self.root.deiconify()
            self.is_visible = True

    def _sync_position_fast(self):
        if self.suspended:
            return
        if self.hvk_hwnd and win32gui.IsWindowVisible(self.hvk_hwnd):
            try:
                rect = win32gui.GetWindowRect(self.hvk_hwnd)
                if (rect[2] - rect[0]) > 200 and (rect[3] - rect[1]) > 80:
                    self.hvk_rect = rect
                    self._apply_rect_geometry(rect)
            except Exception:
                pass

    def _locate_hvk(self):
        hwnd = self.hvk_hwnd
        if hwnd:
            try:
                if win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd):
                    rect = win32gui.GetWindowRect(hwnd)
                    if (rect[2] - rect[0]) > 200 and (rect[3] - rect[1]) > 80:
                        return hwnd, rect, self.hvk_pid
            except Exception:
                pass
        now = time.monotonic()
        if now - self._last_scan < 0.4:
            return None, None, None
        self._last_scan = now
        return find_hvk_window()

    def _track_hvk_position(self):
        if not self.suspended:
            active_lang = get_active_language()
            if active_lang != self.current_lang:
                self.current_lang = active_lang
                self.lang_label.config(
                    text="UA" if active_lang == "uk" else "EN"
                )
            hwnd, rect, pid = self._locate_hvk()
            self.hvk_hwnd, self.hvk_rect, self.hvk_pid = hwnd, rect, pid
            self._ensure_location_hook(pid)
            if rect:
                self._apply_rect_geometry(rect)
            elif self.is_visible:
                self.root.withdraw()
                self.is_visible = False
                self.last_geometry = None
        self.root.after(120, self._track_hvk_position)

    # ---- кнопки підказок ---------------------------------------------------------
    def _arrange_swift_slots(self, ranked_words):
        slots = [""] * self.num_suggestions
        center = self.num_suggestions // 2
        order = [center]
        for offset in range(1, self.num_suggestions):
            if center - offset >= 0:
                order.append(center - offset)
            if center + offset < self.num_suggestions:
                order.append(center + offset)
        for rank_idx, slot_idx in enumerate(order):
            if rank_idx < len(ranked_words):
                slots[slot_idx] = ranked_words[rank_idx]
        return slots

    def update_buttons(self, ranked_words, ai_words=()):
        slots = self._arrange_swift_slots(ranked_words)
        center = self.num_suggestions // 2
        ai_set = {w.lower() for w in ai_words}
        for i in range(self.num_suggestions):
            word = slots[i]
            self.current_suggestions[i] = word
            if word and word.lower() in ai_set:
                fg = AI_COLOR
            elif i == center and word:
                fg = ACCENT_COLOR
            else:
                fg = TEXT_COLOR
            self.buttons[i].config(text=word, fg=fg)

    # ---- AI-підказки (Gemini) --------------------------------------------------
    @guarded
    def fetch_ai_fallback_words(self, recent_words, req_id, existing_local, caps):
        api_key = self.settings.get("gemini_api_key", "").strip()
        model = (
            self.settings.get("gemini_model", "gemini-2.5-flash").strip()
            or "gemini-2.5-flash"
        )
        words = [w for w in recent_words if w != BOS][-8:]
        needed = self.num_suggestions - len(existing_local)
        if not words or not api_key or needed <= 0:
            return

        time.sleep(0.3)  # debounce: швидкий набір не засипає API запитами
        if req_id != self.ai_request_id:
            return

        lang = detect_word_lang(words[-1])
        lang_name = (
            "українською мовою" if lang == "uk" else "англійською мовою (English)"
        )
        phrase = " ".join(words)
        exclude = [w.split()[0] for w in existing_local]
        cache_key = (phrase, lang, needed, tuple(exclude))
        ai_words = self._ai_cache.get(cache_key)

        if ai_words is None:
            exclude_note = f" Не повторюй: {', '.join(exclude)}." if exclude else ""
            prompt = (
                f"Ти клавіатура SwiftKey. Написано: «{phrase}».\n"
                f"Назви рівно {needed} наступних слова {lang_name}."
                f"{exclude_note}\n"
                f"Виведи ТІЛЬКИ {needed} слів через кому без пояснень."
            )
            gen_cfg = {"temperature": 0.3, "maxOutputTokens": 100}
            if "2.5-pro" in model:
                # Pro не вміє вимикати «роздуми» (мінімум 128 токенів),
                # а вони входять у maxOutputTokens
                gen_cfg["maxOutputTokens"] = 600
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 128}
            elif "2.5" in model:
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": gen_cfg,
            }
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model}:generateContent"
            )
            ai_words = []
            try:
                resp = self.http.post(
                    url,
                    json=payload,
                    headers={"x-goog-api-key": api_key},
                    timeout=5,
                )
                if resp.status_code == 200:
                    cands = resp.json().get("candidates", [])
                    if cands:
                        parts = cands[0].get("content", {}).get("parts", [])
                        raw = " ".join(p.get("text", "") for p in parts)
                        for tok in re.split(r"[,;\n]+", raw):
                            w = re.sub(r"[^\w'-]", "", tok.strip()).lower()
                            if w and " " not in w:
                                ai_words.append(w)
            except Exception:
                ai_words = []
            if ai_words:
                if len(self._ai_cache) > 200:
                    self._ai_cache.clear()
                self._ai_cache[cache_key] = ai_words

        blocked = self.predictor.blocked
        ai_words = [w for w in ai_words if w not in blocked]
        if not ai_words:
            return

        merged = list(existing_local)
        seen = {w.split()[0].lower() for w in merged}
        added = []
        for w in ai_words:
            if w in seen:
                continue
            w_fmt = cap_first(w) if caps else w
            merged.append(w_fmt)
            added.append(w_fmt)
            seen.add(w)
            if len(merged) >= self.num_suggestions:
                break

        with self.state_lock:
            valid = req_id == self.ai_request_id and not self.current_prefix
        if valid:
            self._ui(lambda: self.update_buttons(merged, ai_words=added))

    def _trigger_next_word_prediction(self, snapshot, req_id):
        if req_id != self.ai_request_id:
            return
        caps = bool(snapshot) and snapshot[-1] == BOS
        n = self.num_suggestions
        has_key = bool(self.settings.get("gemini_api_key", "").strip())
        local = self.predictor.predict_next(snapshot, limit=n)
        if len(local) < n and not has_key:
            # без Gemini порожні кнопки заповнюємо найчастішими словами
            last = next((t for t in reversed(snapshot) if t != BOS), "")
            lang = detect_word_lang(last) if last else self.current_lang
            local = local + self.predictor.top_words(
                lang, n - len(local), exclude=[w.split()[0] for w in local]
            )
        if caps:
            local = [cap_first(w) for w in local]
        self._ui(lambda: self.update_buttons(local))

        if len(local) < n and has_key:
            threading.Thread(
                target=self.fetch_ai_fallback_words,
                args=(snapshot, req_id, local, caps),
                daemon=True,
            ).start()

    # ---- контекст / навчання --------------------------------------------------
    def _append_context_locked(self, tok, raw=None, learn=True):
        if self.learning and learn:
            start = not self.context_words or self.context_words[-1] == BOS
            self.predictor.learn(
                tok, self.context_words[-3:], raw=raw, sentence_start=start
            )
        self.context_words.append(tok)
        if len(self.context_words) > CONTEXT_LIMIT:
            del self.context_words[0]

    def _commit_word(self, word, boundary):
        """boundary: space | sentence | punct | other"""
        tok = clean_token(word) if word else ""
        with self.state_lock:
            self.current_prefix = ""
            if tok:
                self._append_context_locked(
                    tok, raw=word, learn=(tok != self.reopened)
                )
            self.reopened = ""
            if boundary == "sentence" and (
                not self.context_words or self.context_words[-1] != BOS
            ):
                if self.context_words:
                    self.context_words.append(BOS)
            self.ai_request_id += 1
            req_id = self.ai_request_id
            snapshot = list(self.context_words)

        if boundary in ("space", "sentence") and snapshot:
            self._submit(
                lambda s=snapshot, r=req_id: self._trigger_next_word_prediction(s, r)
            )
        else:
            self._ui(lambda: self.update_buttons([]))

    def on_suggestion_click(self, idx):
        chosen = self.current_suggestions[idx]
        if not chosen:
            return
        tokens = [clean_token(t) for t in chosen.split()]
        tokens = [t for t in tokens if t]

        with self.state_lock:
            typed = self.current_prefix
            self.current_prefix = ""
            for tok in tokens:
                self._append_context_locked(tok)
            if tokens:
                self.last_raw_word = tokens[-1]
            self.ai_request_id += 1
            req_id = self.ai_request_id
            snapshot = list(self.context_words)
            self.after_space = True
            self.auto_space = self.smart_punct

        self.is_injecting = True
        try:
            if typed and chosen.startswith(typed):
                paste_text_instantly(chosen[len(typed):] + " ")
            else:
                paste_text_instantly(chosen + " ", backspace_count=len(typed))
        finally:
            self.root.after(80, lambda: setattr(self, "is_injecting", False))

        self._submit(
                lambda s=snapshot, r=req_id: self._trigger_next_word_prediction(s, r)
            )

    def on_suggestion_rightclick(self, idx):
        chosen = self.current_suggestions[idx]
        word = clean_token(chosen.split()[0]) if chosen else ""
        if not word:
            return
        if messagebox.askyesno(
            "Більше не пропонувати",
            f"Більше не пропонувати слово «{word}»?",
            parent=self.root,
        ):
            self.predictor.block_word(word)
            self._reset_context_buffer(clear_history=False)

    # ---- вхідні події ------------------------------------------------------------
    def _is_point_in_hvk_or_bar(self, x, y):
        rect = self.hvk_rect
        if rect:
            l, t, r, b = rect
            if l <= x <= r and t <= y <= b:
                return True
        if self.is_visible and self.bar_hwnd:
            try:
                l, t, r, b = win32gui.GetWindowRect(self.bar_hwnd)
                if l <= x <= r and t <= y <= b:
                    return True
            except Exception:
                pass
        return False

    @guarded
    def on_mouse_click(self, x, y, button, pressed):
        if not pressed or self.suspended:
            return
        if not self._is_point_in_hvk_or_bar(x, y):
            self._reset_context_buffer(clear_history=True)

    @staticmethod
    def _extract_char_from_key(key):
        ch = getattr(key, "char", None)
        if ch and ord(ch) >= 32:
            return ch
        vk = getattr(key, "vk", None)
        if not vk:
            return ""
        user32 = _u32()
        hwnd = user32.GetForegroundWindow()
        thread_id = user32.GetWindowThreadProcessId(hwnd, None)
        hkl = user32.GetKeyboardLayout(thread_id)
        scan_code = user32.MapVirtualKeyExW(vk, 0, hkl)
        key_state = (ctypes.c_ubyte * 256)()
        if user32.GetAsyncKeyState(0x10) & 0x8000:
            key_state[0x10] = 0x80
        if user32.GetKeyState(0x14) & 0x0001:
            key_state[0x14] = 0x01
        buf = ctypes.create_unicode_buffer(8)
        # прапорець 4: не змінювати стан «мертвих» клавіш у системі
        res = user32.ToUnicodeEx(vk, scan_code, key_state, buf, len(buf), 4, hkl)
        if res == 1:
            return buf.value[0]
        return ""

    def _show_prefix_matches(self, prefix, ctx):
        if self.current_prefix != prefix:
            return  # користувач уже набрав далі
        cap_start = bool(ctx) and ctx[-1] == BOS
        matches = self.predictor.get_prefix_matches(
            prefix,
            context_words=ctx,
            limit=self.num_suggestions,
            cap_start=cap_start,
        )
        self._ui(lambda: self.update_buttons(matches))

    def _fix_spacing_after_suggestion(self, punct):
        """Після підказки стоїть пробіл: «слово ,» → «слово, »."""

        def fix():
            self.is_injecting = True
            try:
                paste_text_instantly(punct + " ", backspace_count=2)
            finally:
                threading.Timer(
                    0.06, lambda: setattr(self, "is_injecting", False)
                ).start()

        threading.Timer(0.03, fix).start()

    @guarded
    def on_key_press(self, key):
        if self.suspended or self.is_injecting:
            return
        if key in self._mod_keys or key in self._shift_keys:
            return

        if shortcut_active():
            self._reset_context_buffer(clear_history=False)
            return

        auto_space = self.auto_space
        after_space = self.after_space
        self.auto_space = False
        self.after_space = False

        if key in self._nav_keys:
            self._reset_context_buffer(clear_history=False)
            return

        if key == keyboard.Key.backspace:
            with self.state_lock:
                if self.current_prefix:
                    self.current_prefix = self.current_prefix[:-1]
                elif (
                    after_space
                    and self.context_words
                    and self.context_words[-1] != BOS
                ):
                    # як у SwiftKey: Backspace після пробілу знову відкриває слово
                    popped = self.context_words.pop()
                    self.reopened = popped
                    raw = self.last_raw_word
                    self.current_prefix = (
                        raw if clean_token(raw) == popped else popped
                    )
                prefix = self.current_prefix
                ctx = list(self.context_words)
                self.ai_request_id += 1
            if prefix:
                self._submit(lambda p=prefix, c=ctx: self._show_prefix_matches(p, c))
            else:
                self._ui(lambda: self.update_buttons([]))
            return

        if key in (keyboard.Key.space, keyboard.Key.enter):
            with self.state_lock:
                word = self.current_prefix
                if word:
                    self.last_raw_word = word
            is_enter = key == keyboard.Key.enter
            self._commit_word(word, "sentence" if is_enter else "space")
            self.after_space = (not is_enter) and bool(word)
            return

        ch = self._extract_char_from_key(key)
        if not ch:
            return

        if ch in SENT_END or ch in MID_PUNCT:
            if auto_space:
                self._fix_spacing_after_suggestion(ch)
            with self.state_lock:
                word = self.current_prefix
            self._commit_word(word, "sentence" if ch in SENT_END else "punct")
            return

        if WORD_CHAR_RE.fullmatch(ch):
            with self.state_lock:
                if not self.current_prefix and ch in "'’ʼ-":
                    prefix = ""
                else:
                    self.current_prefix += ch
                    prefix = self.current_prefix
                ctx = list(self.context_words)
                self.ai_request_id += 1
            if prefix:
                self._submit(lambda p=prefix, c=ctx: self._show_prefix_matches(p, c))
            return

        # цифри, дужки та інші символи завершують слово
        with self.state_lock:
            word = self.current_prefix
        self._commit_word(word, "other")

    def run(self):
        self.kb_listener = keyboard.Listener(
            on_press=self.on_key_press
        )
        self.kb_listener.daemon = True
        self.kb_listener.start()

        self.mouse_listener = mouse.Listener(on_click=self.on_mouse_click)
        self.mouse_listener.daemon = True
        self.mouse_listener.start()

        self.root.mainloop()


def run_check(out=print):
    """Самоперевірка джерел даних: python hvk_ai_bar.py --check
    Нічого не змінює в налаштуваннях; збірку робить у тимчасову теку.
    Повертає 0, якщо обов'язкові джерела (словники) працюють."""
    import tempfile

    failures = []

    def fetch(name, urls, required=True):
        for url in urls:
            t0 = time.time()
            try:
                resp = requests.get(url, timeout=30)
            except requests.RequestException as err:
                out(f"[FAIL] {name}: {type(err).__name__}: {url}")
                continue
            if resp.status_code == 200 and resp.content:
                resp.encoding = "utf-8"
                out(
                    f"[ OK ] {name}: {len(resp.content) // 1024} КБ за "
                    f"{time.time() - t0:.1f} с  <- {url}"
                )
                return resp.text
            out(f"[FAIL] {name}: HTTP {resp.status_code}: {url}")
        (failures if required else []).append(name)
        return None

    text = fetch("UA частоти", FREQ_URLS["uk"])
    if text:
        rows = _parse_freq_lines(text, UK_WORD_RE, 3)
        out(f"       придатних слів: {len(rows)}; перші: "
            f"{', '.join(w for w, _ in rows[:8])}")
    text = fetch("EN частоти", FREQ_URLS["en"])
    if text:
        rows = _parse_freq_lines(text, EN_WORD_RE, 20, extra_bad=EN_JUNK)
        out(f"       придатних слів: {len(rows)}; перші: "
            f"{', '.join(w for w, _ in rows[:8])}")
    text = fetch("ВЕСУМ (леми)", [VESUM_URL], required=False)
    if text:
        lemmas = _parse_lemmas(text)
        out(f"       лем: {len(lemmas)}")
        if not lemmas:
            out("       [!] формат base.lst не розпізнано - перевірте _parse_lemmas")
    text = fetch("EN Google 10k", GOOGLE_EN_URLS, required=False)
    if text:
        out(f"       рядків: {len(text.splitlines())}")
    for lang, code in CORPUS_CODES.items():
        try:
            sents = list(iter_tatoeba_sentences(code, max_lines=2000))
            usable = sum(1 for t in sents if _usable_sentence(sentence_tokens(t)))
            tag = " OK " if sents else "FAIL"
            out(f"[{tag}] Tatoeba {lang}: прочитано {len(sents)}, придатних {usable}")
        except Exception as err:
            out(f"[FAIL] Tatoeba {lang}: {type(err).__name__}: {err}")

    out("--- пробна збірка у тимчасову теку ---")
    tmp = tempfile.mkdtemp(prefix="hvk_check_")
    try:
        res = download_and_build_best_dict(tmp, progress_cb=lambda m: out("  " + m))
    except Exception as err:
        out(f"[FAIL] збірка: {err}")
        return 1
    out(f"       результат: {res}")
    pred = SwiftPredictor(res["uk_path"], res["en_path"])
    for ctx in ([BOS, "how", "are"], [BOS, "привіт", "як"]):
        out(f"       після {ctx[1:]}: {pred.predict_next(ctx, 3)}")
    out(f"       префікс 'he': {pred.get_prefix_matches('he', limit=3, lang='en')}")
    out(f"       префікс 'при': {pred.get_prefix_matches('при', limit=3, lang='uk')}")
    pred.close()
    out("ПІДСУМОК: " + ("усе гаразд" if not failures else "проблеми: " + ", ".join(failures)))
    return 1 if failures else 0


_MUTEX_HANDLE = None


def already_running():
    """Другий екземпляр подвоїв би хуки й писав би в ту саму БД."""
    global _MUTEX_HANDLE
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.argtypes = [
            ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR
        ]
        k.CreateMutexW.restype = wintypes.HANDLE
        _MUTEX_HANDLE = k.CreateMutexW(None, False, "HVK_AI_Bar_single_instance")
        return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(run_check())
    if already_running():
        sys.exit(0)
    setup_logging()
    log.info("start")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    settings = load_config()
    settings = show_setup_dialog(settings, force_open=False)
    predictor = SwiftPredictor(
        settings.get("ua_dict_path", ""),
        settings.get("en_dict_path", ""),
    )
    app = HVKOverlayBar(settings, predictor)
    app.run()
