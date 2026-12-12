import configparser
import ctypes
from ctypes import wintypes
import os
import re
import sqlite3
import sys
import threading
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

CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "HVK_AI_Bar"

BG_COLOR = "#1E1E1E"
BTN_BG = "#2D2D30"
BTN_CENTER_BG = "#36363A"
BTN_HOVER = "#3E3E42"
CLOSE_HOVER = "#C42B1C"
TEXT_COLOR = "#F3F3F3"
ACCENT_COLOR = "#4FC3F7"
HVK_PROCESS_NAMES = ("hvk.exe", "hotvirtualkeyboard.exe", "hvk32.exe")

FREQ_URL = (
    "https://raw.githubusercontent.com/hermitdave/"
    "FrequencyWords/master/content/2018/uk/uk_full.txt"
)
VESUM_URL = (
    "https://raw.githubusercontent.com/brown-uk/"
    "dict_uk/master/data/dict/base.lst"
)

UK_WORD_RE = re.compile(r"^[а-яіїєґ][а-яіїєґ'-]{1,34}$")
BAD_CHARS_RE = re.compile(r"[ыэъёЫЭЪЁ0-9]")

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
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        thread_id = user32.GetWindowThreadProcessId(hwnd, None)
        klid = user32.GetKeyboardLayout(thread_id)
        lang_id = klid & 0xFFFF
        if lang_id == 0x0422:
            return "uk"
        return "en"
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
    ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def download_and_build_best_dict(target_dir, progress_cb=None):
    os.makedirs(target_dir, exist_ok=True)
    db_path = os.path.join(target_dir, "hvk_context_memory.db")
    custom_dic_path = os.path.join(target_dir, "best_uk_custom.dic")

    vesum_valid = set()
    if progress_cb:
        progress_cb("Завантаження словника ВЕСУМ...")
    try:
        resp_v = requests.get(VESUM_URL, timeout=25)
        if resp_v.status_code == 200:
            for line in resp_v.text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                token = line.split()[0].lower()
                if not BAD_CHARS_RE.search(token) and UK_WORD_RE.match(token):
                    vesum_valid.add(token)
    except Exception:
        pass

    word_scores = {}
    if progress_cb:
        progress_cb("Завантаження частотного словника...")
    resp_f = requests.get(FREQ_URL, timeout=25)
    resp_f.raise_for_status()
    for line in resp_f.text.splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        word = parts[0].lower().replace("’", "'")
        if BAD_CHARS_RE.search(word) or not UK_WORD_RE.match(word):
            continue
        try:
            raw_count = int(parts[1])
        except ValueError:
            continue

        if raw_count < 3:
            continue

        is_verified = (
            (not vesum_valid)
            or (word in vesum_valid)
            or (raw_count >= 25)
        )
        if not is_verified:
            continue

        weight = min(5000, max(5, int(raw_count ** 0.55) * 3))
        if word in vesum_valid:
            weight += 15
        word_scores[word] = max(word_scores.get(word, 0), weight)
        if len(word_scores) >= 45000:
            break

    for w in vesum_valid:
        if w not in word_scores and len(word_scores) < 60000:
            word_scores[w] = 4

    if progress_cb:
        progress_cb("Формування бази контексту...")

    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS user_words "
        "(word TEXT PRIMARY KEY, freq INTEGER)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS word_pairs "
        "(prev_word TEXT, next_word TEXT, freq INTEGER, "
        "PRIMARY KEY (prev_word, next_word))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS word_trigrams "
        "(w1 TEXT, w2 TEXT, w3 TEXT, freq INTEGER, "
        "PRIMARY KEY (w1, w2, w3))"
    )

    c.executemany(
        "INSERT INTO user_words (word, freq) VALUES (?, ?) "
        "ON CONFLICT(word) DO UPDATE SET freq = MAX(freq, ?)",
        [(w, f, f) for w, f in word_scores.items()],
    )

    for phrase in STARTER_PHRASES:
        tokens = re.findall(r"[а-яіїєґ'-]{2,35}", phrase.lower())
        for i, w in enumerate(tokens):
            c.execute(
                "INSERT INTO user_words (word, freq) VALUES (?, 300) "
                "ON CONFLICT(word) DO UPDATE SET freq = freq + 100",
                (w,),
            )
            if i >= 1 and tokens[i - 1] != w:
                c.execute(
                    "INSERT INTO word_pairs "
                    "(prev_word, next_word, freq) VALUES (?, ?, 8) "
                    "ON CONFLICT(prev_word, next_word) "
                    "DO UPDATE SET freq = freq + 8",
                    (tokens[i - 1], w),
                )
            if i >= 2 and not (tokens[i - 2] == tokens[i - 1] == w):
                c.execute(
                    "INSERT INTO word_trigrams "
                    "(w1, w2, w3, freq) VALUES (?, ?, ?, 8) "
                    "ON CONFLICT(w1, w2, w3) "
                    "DO UPDATE SET freq = freq + 8",
                    (tokens[i - 2], tokens[i - 1], w),
                )

    conn.commit()
    conn.close()

    sorted_words = sorted(word_scores.items(), key=lambda x: (-x[1], x[0]))
    with open(custom_dic_path, "w", encoding="utf-8") as f:
        for w, _ in sorted_words:
            f.write(w + "\n")

    return custom_dic_path, len(word_scores)


def load_config():
    cfg = configparser.ConfigParser()
    if os.path.exists(CONFIG_PATH):
        cfg.read(CONFIG_PATH, encoding="utf-8")
        if "SETTINGS" in cfg:
            data = dict(cfg["SETTINGS"])
            try:
                n = int(data.get("num_suggestions", "3"))
                data["num_suggestions"] = str(max(3, min(5, n)))
            except ValueError:
                data["num_suggestions"] = "3"
            return data
    return {
        "gemini_api_key": "",
        "gemini_model": "gemini-2.5-flash",
        "ua_dict_path": "",
        "en_dict_path": "",
        "bar_height": "38",
        "num_suggestions": "3",
    }


def save_config(settings_dict):
    cfg = configparser.ConfigParser()
    cfg["SETTINGS"] = settings_dict
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        cfg.write(f)


def show_setup_dialog(current_settings, force_open=False):
    api_key = current_settings.get("gemini_api_key", "").strip()
    ua_path = current_settings.get("ua_dict_path", "").strip()
    en_path = current_settings.get("en_dict_path", "").strip()
    cur_model = current_settings.get("gemini_model", "gemini-2.5-flash").strip()
    cur_num = current_settings.get("num_suggestions", "3").strip()

    has_valid_dict = (
        (ua_path and os.path.isfile(ua_path))
        or (en_path and os.path.isfile(en_path))
    )
    if not force_open and api_key and has_valid_dict:
        return current_settings

    dialog = tk.Tk()
    dialog.title("Налаштування HVK AI Bar")
    dialog.geometry("560x485")
    dialog.resizable(False, False)
    dialog.configure(bg=BG_COLOR)
    dialog.attributes("-topmost", True)

    dialog.update_idletasks()
    x = (dialog.winfo_screenwidth() // 2) - 280
    y = (dialog.winfo_screenheight() // 2) - 242
    dialog.geometry(f"+{x}+{y}")

    result = {}
    cancelled = {"flag": False}

    def on_close():
        cancelled["flag"] = True
        dialog.destroy()

    dialog.protocol("WM_DELETE_WINDOW", on_close)

    tk.Label(
        dialog,
        text="1. Google Gemini API ключ:",
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", 10, "bold"),
    ).pack(anchor="w", padx=20, pady=(14, 4))

    api_frame = tk.Frame(dialog, bg=BG_COLOR)
    api_frame.pack(fill="x", padx=20)

    api_var = tk.StringVar(value=api_key)
    tk.Entry(
        api_frame,
        textvariable=api_var,
        bg=BTN_BG,
        fg="#FFFFFF",
        insertbackground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10),
    ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))

    def paste_api():
        try:
            api_var.set(dialog.clipboard_get().strip())
        except Exception:
            pass

    tk.Button(
        api_frame,
        text="Вставити",
        command=paste_api,
        bg=BTN_BG,
        fg=ACCENT_COLOR,
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=12,
        cursor="hand2",
    ).pack(side="right", ipady=3)

    tk.Label(
        dialog,
        text="2. Український словник (ua.dic):",
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", 10, "bold"),
    ).pack(anchor="w", padx=20, pady=(12, 4))

    ua_frame = tk.Frame(dialog, bg=BG_COLOR)
    ua_frame.pack(fill="x", padx=20)

    ua_var = tk.StringVar(value=ua_path)
    tk.Entry(
        ua_frame,
        textvariable=ua_var,
        bg=BTN_BG,
        fg="#FFFFFF",
        insertbackground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10),
    ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))

    def browse_ua():
        file_path = filedialog.askopenfilename(
            title="Оберіть український словник",
            filetypes=[("Словники HVK", "*.dic;*.txt"), ("Усі файли", "*.*")],
        )
        if file_path:
            norm_path = os.path.normpath(file_path)
            ua_var.set(norm_path)
            if not en_var.get().strip():
                candidate_en = os.path.join(
                    os.path.dirname(norm_path), "en.dic"
                )
                if os.path.isfile(candidate_en):
                    en_var.set(candidate_en)

    tk.Button(
        ua_frame,
        text="Обрати файл...",
        command=browse_ua,
        bg=BTN_BG,
        fg=ACCENT_COLOR,
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=10,
        cursor="hand2",
    ).pack(side="right", ipady=3)

    tk.Label(
        dialog,
        text="3. Англійський словник (en.dic):",
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", 10, "bold"),
    ).pack(anchor="w", padx=20, pady=(12, 4))

    en_frame = tk.Frame(dialog, bg=BG_COLOR)
    en_frame.pack(fill="x", padx=20)

    en_var = tk.StringVar(value=en_path)
    tk.Entry(
        en_frame,
        textvariable=en_var,
        bg=BTN_BG,
        fg="#FFFFFF",
        insertbackground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10),
    ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))

    def browse_en():
        file_path = filedialog.askopenfilename(
            title="Оберіть англійський словник",
            filetypes=[("Словники HVK", "*.dic;*.txt"), ("Усі файли", "*.*")],
        )
        if file_path:
            en_var.set(os.path.normpath(file_path))

    tk.Button(
        en_frame,
        text="Обрати файл...",
        command=browse_en,
        bg=BTN_BG,
        fg=ACCENT_COLOR,
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=10,
        cursor="hand2",
    ).pack(side="right", ipady=3)

    extra_frame = tk.Frame(dialog, bg=BG_COLOR)
    extra_frame.pack(fill="x", padx=20, pady=(14, 4))

    left_opt = tk.Frame(extra_frame, bg=BG_COLOR)
    left_opt.pack(side="left", fill="x", expand=True)
    tk.Label(
        left_opt,
        text="4. Кількість підказок:",
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", 9, "bold"),
    ).pack(anchor="w")

    num_var = tk.StringVar(value=cur_num if cur_num in ("3", "4", "5") else "3")
    num_menu = tk.OptionMenu(left_opt, num_var, "3", "4", "5")
    num_menu.config(
        bg=BTN_BG,
        fg="#FFFFFF",
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        highlightthickness=0,
        font=("Segoe UI", 9),
        width=8,
    )
    num_menu["menu"].config(bg=BTN_BG, fg="#FFFFFF")
    num_menu.pack(anchor="w", pady=(4, 0))

    right_opt = tk.Frame(extra_frame, bg=BG_COLOR)
    right_opt.pack(side="right", fill="x", expand=True)
    tk.Label(
        right_opt,
        text="5. Модель Gemini:",
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", 9, "bold"),
    ).pack(anchor="w")

    models = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"]
    if cur_model not in models:
        models.insert(0, cur_model)
    model_var = tk.StringVar(value=cur_model)
    model_menu = tk.OptionMenu(right_opt, model_var, *models)
    model_menu.config(
        bg=BTN_BG,
        fg="#FFFFFF",
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        highlightthickness=0,
        font=("Segoe UI", 9),
        width=22,
    )
    model_menu["menu"].config(bg=BTN_BG, fg="#FFFFFF")
    model_menu.pack(anchor="w", pady=(4, 0))

    autostart_var = tk.BooleanVar(value=is_autostart_enabled())
    tk.Checkbutton(
        dialog,
        text="Запускати HVK AI Bar автоматично разом із Windows",
        variable=autostart_var,
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        selectcolor=BTN_BG,
        activebackground=BG_COLOR,
        activeforeground="#FFFFFF",
        font=("Segoe UI", 9),
        cursor="hand2",
    ).pack(anchor="w", padx=20, pady=(10, 0))

    status_var = tk.StringVar(value="")
    status_label = tk.Label(
        dialog,
        textvariable=status_var,
        bg=BG_COLOR,
        fg=ACCENT_COLOR,
        font=("Segoe UI", 9),
    )
    status_label.pack(anchor="w", padx=20, pady=(8, 0))

    def on_download_best():
        cur_ua = ua_var.get().strip()
        if cur_ua and os.path.exists(os.path.dirname(cur_ua)):
            target_dir = os.path.dirname(cur_ua)
        else:
            target_dir = BASE_DIR
        dl_btn.config(state="disabled")
        save_btn.config(state="disabled")

        def worker():
            try:
                dic_path, count = download_and_build_best_dict(
                    target_dir,
                    progress_cb=lambda msg: dialog.after(
                        0, lambda m=msg: status_var.set(m)
                    ),
                )

                def on_done():
                    ua_var.set(dic_path)
                    status_var.set(f"Готово! Завантажено {count} слів.")
                    dl_btn.config(state="normal")
                    save_btn.config(state="normal")

                dialog.after(0, on_done)
            except Exception as err:
                def on_err():
                    status_var.set(f"Помилка: {err}")
                    dl_btn.config(state="normal")
                    save_btn.config(state="normal")

                dialog.after(0, on_err)

        threading.Thread(target=worker, daemon=True).start()

    btn_row = tk.Frame(dialog, bg=BG_COLOR)
    btn_row.pack(fill="x", padx=20, pady=(14, 10))

    dl_btn = tk.Button(
        btn_row,
        text="Завантажити найкращий UA словник + базу",
        command=on_download_best,
        bg=BTN_BG,
        fg=ACCENT_COLOR,
        activebackground=BTN_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        cursor="hand2",
    )
    dl_btn.pack(side="left", ipadx=10, ipady=6)

    def on_save_and_start():
        entered_api = api_var.get().strip()
        entered_ua = ua_var.get().strip()
        entered_en = en_var.get().strip()

        if not entered_ua and not entered_en:
            messagebox.showwarning(
                "Увага",
                "Оберіть хоча б один словник!",
                parent=dialog,
            )
            return

        new_cfg = dict(current_settings)
        new_cfg["gemini_api_key"] = entered_api
        new_cfg["gemini_model"] = model_var.get().strip()
        new_cfg["ua_dict_path"] = entered_ua
        new_cfg["en_dict_path"] = entered_en
        new_cfg["num_suggestions"] = num_var.get().strip()
        save_config(new_cfg)
        set_autostart(autostart_var.get())
        result.update(new_cfg)
        dialog.destroy()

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

    dialog.mainloop()

    if cancelled["flag"] and not force_open:
        sys.exit(0)
    return result if result else current_settings


class SwiftPredictor:
    def __init__(self, ua_dict_path, en_dict_path):
        self.ua_dict_path = ua_dict_path
        self.en_dict_path = en_dict_path

        ref_path = ua_dict_path if ua_dict_path else en_dict_path
        if ref_path and os.path.exists(os.path.dirname(ref_path)):
            storage_dir = os.path.dirname(ref_path)
        else:
            storage_dir = BASE_DIR
        self.db_path = os.path.join(storage_dir, "hvk_context_memory.db")

        self.words_freq = {"uk": {}, "en": {}}
        self.prefix_index = {"uk": {}, "en": {}}
        self.bigrams = {}
        self.trigrams = {}
        self._init_db(storage_dir)

    @staticmethod
    def _detect_word_lang(word):
        return "uk" if re.search(r"[а-яА-ЯіІїЇєЄґҐ]", word) else "en"

    @staticmethod
    def _clean_token(word):
        return re.sub(r"[^а-яА-ЯіІїЇєЄґҐa-zA-Z'-]", "", word).lower()

    def _add_word_to_memory(self, word, freq):
        lang = self._detect_word_lang(word)
        w_low = word.lower()
        cur = self.words_freq[lang].get(w_low)
        if cur is None or freq > cur[1]:
            self.words_freq[lang][w_low] = (w_low, freq)
            self.prefix_index[lang].setdefault(w_low[0], set()).add(w_low)

    def _read_dic_file(self, file_path, forced_lang=None, base_boost=0):
        if not file_path or not os.path.isfile(file_path):
            return
        lines = []
        for enc in ("utf-8-sig", "utf-16", "cp1251"):
            try:
                with open(file_path, "r", encoding=enc) as f:
                    lines = [line.strip() for line in f if line.strip()]
                if lines:
                    break
            except Exception:
                continue

        total = len(lines)
        for idx, raw_line in enumerate(lines):
            word = raw_line.split("\t")[0].strip()
            if not word or len(word) < 2 or word.isdigit():
                continue
            lang = forced_lang if forced_lang else self._detect_word_lang(word)
            w_low = word.lower()
            if w_low not in self.words_freq[lang]:
                freq = max(1, (total - idx) // 500) + base_boost
                self.words_freq[lang][w_low] = (word, freq)
                self.prefix_index[lang].setdefault(w_low[0], set()).add(w_low)

    def _init_db(self, storage_dir):
        self._read_dic_file(self.ua_dict_path, forced_lang="uk", base_boost=0)
        self._read_dic_file(self.en_dict_path, forced_lang="en", base_boost=0)

        custom_dic = os.path.join(storage_dir, "custom.dic")
        if os.path.isfile(custom_dic):
            self._read_dic_file(custom_dic, forced_lang=None, base_boost=50)

        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            "CREATE TABLE IF NOT EXISTS user_words "
            "(word TEXT PRIMARY KEY, freq INTEGER)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS word_pairs "
            "(prev_word TEXT, next_word TEXT, freq INTEGER, "
            "PRIMARY KEY (prev_word, next_word))"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS word_trigrams "
            "(w1 TEXT, w2 TEXT, w3 TEXT, freq INTEGER, "
            "PRIMARY KEY (w1, w2, w3))"
        )
        c.execute("SELECT word, freq FROM user_words")
        for w, f in c.fetchall():
            if w and len(w) >= 2:
                self._add_word_to_memory(w, f)

        c.execute("SELECT prev_word, next_word, freq FROM word_pairs")
        for pw, nw, f in c.fetchall():
            if pw and nw:
                self.bigrams.setdefault(pw.lower(), {})[nw.lower()] = f

        c.execute("SELECT w1, w2, w3, freq FROM word_trigrams")
        for w1, w2, w3, f in c.fetchall():
            if w1 and w2 and w3:
                self.trigrams.setdefault((w1.lower(), w2.lower()), {})[
                    w3.lower()
                ] = f
        conn.close()

    def learn_sequence(self, word, prev_word=None, prev_prev_word=None):
        w_low = self._clean_token(word)
        if len(w_low) < 2 or len(w_low) > 35:
            return
        lang = self._detect_word_lang(w_low)
        cur = self.words_freq[lang].get(w_low)
        current_freq = cur[1] if cur else 10
        new_freq = current_freq + 80
        self._add_word_to_memory(w_low, new_freq)

        pair_to_save = None
        trigram_to_save = None

        p1 = self._clean_token(prev_word) if prev_word else ""
        p2 = self._clean_token(prev_prev_word) if prev_prev_word else ""

        if len(p1) >= 2 and p1 != w_low:
            pair_dict = self.bigrams.setdefault(p1, {})
            pair_freq = pair_dict.get(w_low, 0) + 2
            pair_dict[w_low] = pair_freq
            pair_to_save = (p1, w_low, pair_freq)

        if len(p2) >= 2 and len(p1) >= 2 and not (p2 == p1 == w_low):
            tri_dict = self.trigrams.setdefault((p2, p1), {})
            tri_freq = tri_dict.get(w_low, 0) + 3
            tri_dict[w_low] = tri_freq
            trigram_to_save = (p2, p1, w_low, tri_freq)

        threading.Thread(
            target=self._save_to_db,
            args=(w_low, new_freq, pair_to_save, trigram_to_save),
            daemon=True,
        ).start()

    def _save_to_db(self, word, freq, pair_to_save=None, trigram_to_save=None):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            "INSERT INTO user_words (word, freq) VALUES (?, ?) "
            "ON CONFLICT(word) DO UPDATE SET freq = ?",
            (word, freq, freq),
        )
        if pair_to_save:
            pw, nw, pf = pair_to_save
            c.execute(
                "INSERT INTO word_pairs "
                "(prev_word, next_word, freq) VALUES (?, ?, ?) "
                "ON CONFLICT(prev_word, next_word) "
                "DO UPDATE SET freq = ?",
                (pw, nw, pf, pf),
            )
        if trigram_to_save:
            w1, w2, w3, tf = trigram_to_save
            c.execute(
                "INSERT INTO word_trigrams "
                "(w1, w2, w3, freq) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(w1, w2, w3) DO UPDATE SET freq = ?",
                (w1, w2, w3, tf, tf),
            )
        conn.commit()
        conn.close()

    def get_swift_next_predictions(self, context_words, limit=3):
        if not context_words:
            return []

        results = []
        seen = set()

        w_last = self._clean_token(context_words[-1])
        w_prev = (
            self._clean_token(context_words[-2])
            if len(context_words) >= 2
            else ""
        )

        if w_prev and w_last:
            tri_candidates = self.trigrams.get((w_prev, w_last), {})
            sorted_tri = sorted(
                tri_candidates.items(), key=lambda x: x[1], reverse=True
            )
            for next_w, _ in sorted_tri:
                if next_w not in seen:
                    results.append(next_w)
                    seen.add(next_w)
                if len(results) >= limit:
                    return results

        if w_last:
            bi_candidates = self.bigrams.get(w_last, {})
            sorted_bi = sorted(
                bi_candidates.items(), key=lambda x: x[1], reverse=True
            )
            for next_w, bi_freq in sorted_bi:
                if next_w not in seen:
                    tri_cont = self.trigrams.get((w_last, next_w), {})
                    if tri_cont:
                        top_w3, top_f3 = max(
                            tri_cont.items(), key=lambda x: x[1]
                        )
                        if top_f3 >= 4 and bi_freq >= 4:
                            phrase = f"{next_w} {top_w3}"
                            results.append(phrase)
                            seen.add(next_w)
                            seen.add(phrase)
                            if len(results) >= limit:
                                return results
                            continue

                    results.append(next_w)
                    seen.add(next_w)
                if len(results) >= limit:
                    return results

        return results[:limit]

    @staticmethod
    def _damerau_levenshtein(s1, s2):
        len1, len2 = len(s1), len(s2)
        if abs(len1 - len2) > 2:
            return 99
        dp = list(range(len2 + 1))
        for i in range(1, len1 + 1):
            prev = dp[0]
            dp[0] = i
            for j in range(1, len2 + 1):
                temp = dp[j]
                cost = 0 if s1[i - 1] == s2[j - 1] else 1
                dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
                prev = temp
        if len1 >= 2 and len2 >= 2:
            for k in range(min(len1, len2) - 1):
                if s1[k] == s2[k + 1] and s1[k + 1] == s2[k]:
                    swapped = s1[:k] + s1[k + 1] + s1[k] + s1[k + 2 :]
                    if swapped == s2:
                        return 1
        return dp[len2]

    def get_prefix_matches(
        self, prefix, context_words=None, lang=None, limit=3
    ):
        if not prefix:
            return []
        detected_lang = lang if lang else self._detect_word_lang(prefix)
        p_low = prefix.lower()
        is_cap = prefix[0].isupper()
        target_dict = self.words_freq.get(detected_lang, {})
        candidates = self.prefix_index.get(detected_lang, {}).get(
            p_low[0], set()
        )

        context_boost_words = set()
        if context_words:
            for w in self.get_swift_next_predictions(context_words, limit=5):
                first_token = w.split()[0].lower()
                context_boost_words.add(first_token)

        exact_matches = []
        for w_low in candidates:
            if w_low.startswith(p_low):
                orig_word, freq = target_dict[w_low]
                boost = 5000 if w_low in context_boost_words else 0
                exact_matches.append((orig_word, freq + boost, w_low == p_low))

        exact_matches.sort(key=lambda x: (-x[1], not x[2], len(x[0])))
        results = []
        seen = set()
        for orig_word, _, _ in exact_matches[:limit]:
            formatted = orig_word.capitalize() if is_cap else orig_word
            results.append(formatted)
            seen.add(orig_word.lower())

        if len(results) < limit and len(p_low) >= 2:
            max_dist = 1 if len(p_low) <= 4 else 2
            fuzzy_matches = []
            for w_low in candidates:
                if w_low in seen:
                    continue
                if abs(len(w_low) - len(p_low)) > max_dist + 2:
                    continue
                dist = self._damerau_levenshtein(p_low, w_low)
                if dist <= max_dist:
                    orig_word, freq = target_dict[w_low]
                    fuzzy_matches.append((orig_word, dist, freq))
                elif len(w_low) > len(p_low):
                    pref_slice = w_low[: len(p_low)]
                    dist_pref = self._damerau_levenshtein(p_low, pref_slice)
                    if dist_pref == 1:
                        orig_word, freq = target_dict[w_low]
                        fuzzy_matches.append((orig_word, 1.5, freq))

            fuzzy_matches.sort(key=lambda x: (x[1], -x[2], len(x[0])))
            for orig_word, _, _ in fuzzy_matches:
                if len(results) >= limit:
                    break
                if orig_word.lower() not in seen:
                    formatted = orig_word.capitalize() if is_cap else orig_word
                    results.append(formatted)
                    seen.add(orig_word.lower())

        return results


def find_hvk_window():
    target_hwnd = None
    target_rect = None
    kernel32 = ctypes.windll.kernel32

    def enum_cb(hwnd, _):
        nonlocal target_hwnd, target_rect
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            h_proc = kernel32.OpenProcess(0x1000, False, pid)
            if h_proc:
                buf = ctypes.create_unicode_buffer(512)
                size = ctypes.c_ulong(512)
                if kernel32.QueryFullProcessImageNameW(
                    h_proc, 0, buf, ctypes.byref(size)
                ):
                    exe_name = os.path.basename(buf.value).lower()
                    is_hvk = exe_name in HVK_PROCESS_NAMES or (
                        "hvk" in exe_name and "svc" not in exe_name
                    )
                    if is_hvk:
                        rect = win32gui.GetWindowRect(hwnd)
                        if (rect[2] - rect[0]) > 200 and (
                            rect[3] - rect[1]
                        ) > 80:
                            target_hwnd = hwnd
                            target_rect = rect
                kernel32.CloseHandle(h_proc)
        except Exception:
            pass

    win32gui.EnumWindows(enum_cb, None)
    return target_hwnd, target_rect


class HVKOverlayBar:
    def __init__(self, settings, predictor):
        self.settings = settings
        self.predictor = predictor
        self.bar_height = int(settings.get("bar_height", "38"))
        self.num_suggestions = max(
            3, min(5, int(settings.get("num_suggestions", "3")))
        )

        self.context_words = []
        self.current_prefix = ""
        self.current_lang = get_active_language()
        self.last_fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
        self.hvk_hwnd = None
        self.hvk_rect = None
        self.last_geometry = None

        self.state_lock = threading.Lock()
        self.ai_request_id = 0
        self.kb_listener = None
        self.mouse_listener = None
        self.win_event_hook = None
        self.win_event_cb = None
        self.is_injecting = False

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG_COLOR)

        self.root.update_idletasks()
        self.bar_hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
        ex_style = win32gui.GetWindowLong(
            self.bar_hwnd, win32con.GWL_EXSTYLE
        )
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

        self.buttons = []
        self.current_suggestions = []
        self._build_suggestion_buttons()

        self.is_visible = False
        self._install_win_event_hook()
        self._track_hvk_position()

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
            self.buttons.append(btn)

    def _install_win_event_hook(self):
        user32 = ctypes.windll.user32

        def _callback(
            hHook, event, hwnd, idObject, idChild, dwEventThread, dwmsTime
        ):
            if event == EVENT_SYSTEM_FOREGROUND:
                if hwnd and hwnd != self.bar_hwnd and hwnd != self.hvk_hwnd:
                    if hwnd != self.last_fg_hwnd:
                        self.last_fg_hwnd = hwnd
                        self._reset_context_buffer(clear_history=True)
            elif event == EVENT_OBJECT_LOCATIONCHANGE:
                if hwnd and hwnd == self.hvk_hwnd and idObject == 0:
                    self.root.after_idle(self._sync_position_fast)

        self.win_event_cb = WinEventProcType(_callback)
        self.win_event_hook = user32.SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND,
            EVENT_OBJECT_LOCATIONCHANGE,
            0,
            self.win_event_cb,
            0,
            0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        )

    def _reset_context_buffer(self, clear_history=False):
        with self.state_lock:
            self.current_prefix = ""
            if clear_history:
                self.context_words.clear()
            self.ai_request_id += 1
        self.root.after(0, lambda: self.update_buttons([], is_ai=False))

    def exit_app(self):
        if self.win_event_hook:
            try:
                ctypes.windll.user32.UnhookWinEvent(self.win_event_hook)
            except Exception:
                pass
        for listener in (self.kb_listener, self.mouse_listener):
            if listener:
                try:
                    listener.stop()
                except Exception:
                    pass
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    def reopen_settings(self):
        self.root.withdraw()
        self.is_visible = False
        self.last_geometry = None
        updated = show_setup_dialog(self.settings, force_open=True)
        self.settings.update(updated)
        new_num = max(
            3, min(5, int(self.settings.get("num_suggestions", "3")))
        )
        if new_num != self.num_suggestions:
            self.num_suggestions = new_num
            self._build_suggestion_buttons()
        self.predictor = SwiftPredictor(
            self.settings.get("ua_dict_path", ""),
            self.settings.get("en_dict_path", ""),
        )

    def _apply_rect_geometry(self, rect):
        left, top, right, _ = rect
        width = right - left
        bar_y = max(0, top - self.bar_height)
        geom = f"{width}x{self.bar_height}+{left}+{bar_y}"
        if geom != self.last_geometry:
            self.root.geometry(geom)
            self.last_geometry = geom
        if not self.is_visible:
            self.root.deiconify()
            self.is_visible = True

    def _sync_position_fast(self):
        if self.hvk_hwnd and win32gui.IsWindowVisible(self.hvk_hwnd):
            try:
                rect = win32gui.GetWindowRect(self.hvk_hwnd)
                if (rect[2] - rect[0]) > 200 and (rect[3] - rect[1]) > 80:
                    self.hvk_rect = rect
                    self._apply_rect_geometry(rect)
            except Exception:
                pass

    def _track_hvk_position(self):
        fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
        if (
            fg_hwnd
            and fg_hwnd != self.bar_hwnd
            and fg_hwnd != self.hvk_hwnd
            and fg_hwnd != self.last_fg_hwnd
        ):
            self.last_fg_hwnd = fg_hwnd
            self._reset_context_buffer(clear_history=True)

        active_lang = get_active_language()
        if active_lang != self.current_lang:
            self.current_lang = active_lang
            self.lang_label.config(text="UA" if active_lang == "uk" else "EN")

        hwnd, rect = find_hvk_window()
        self.hvk_hwnd = hwnd
        self.hvk_rect = rect
        if rect:
            self._apply_rect_geometry(rect)
        else:
            if self.is_visible:
                self.root.withdraw()
                self.is_visible = False
                self.last_geometry = None
        self.root.after(35, self._track_hvk_position)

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

    def update_buttons(self, ranked_words, is_ai=False):
        slots = self._arrange_swift_slots(ranked_words)
        center = self.num_suggestions // 2
        for i in range(self.num_suggestions):
            word = slots[i]
            self.current_suggestions[i] = word
            if i == center and word:
                fg_color = ACCENT_COLOR
            else:
                fg_color = ACCENT_COLOR if is_ai else TEXT_COLOR
            self.buttons[i].config(text=word, fg=fg_color)

    def fetch_ai_fallback_words(
        self, recent_words, req_id, lang, existing_local
    ):
        api_key = self.settings.get("gemini_api_key", "").strip()
        model = (
            self.settings.get("gemini_model", "gemini-2.5-flash").strip()
            or "gemini-2.5-flash"
        )

        if not recent_words or not api_key:
            return

        needed = self.num_suggestions - len(existing_local)
        if needed <= 0:
            return

        lang_name = (
            "українською мовою"
            if lang == "uk"
            else "англійською мовою (English)"
        )
        phrase = " ".join(recent_words[-8:])
        exclude_note = (
            f" Не повторюй: {', '.join(existing_local)}."
            if existing_local
            else ""
        )
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        prompt = (
            f"Ти клавіатура SwiftKey. Написано: «{phrase}».\n"
            f"Назви рівно {needed} наступних слова {lang_name}.{exclude_note}\n"
            f"Виведи ТІЛЬКИ {needed} слів через кому без пояснень."
        )
        gen_cfg = {"temperature": 0.3, "maxOutputTokens": 100}
        if "2.5" in model:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        ai_words = []
        try:
            resp = requests.post(url, json=payload, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                candidates = data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    raw = " ".join(p.get("text", "") for p in parts)
                    parsed = [
                        re.sub(r"[^\w'-]", "", w.strip())
                        for w in re.split(r"[,;\n]+", raw)
                    ]
                    ai_words = [w.lower() for w in parsed if len(w) >= 1]
        except Exception:
            ai_words = []

        if not ai_words:
            return

        merged = list(existing_local)
        seen = {w.lower() for w in merged}
        for w in ai_words:
            if w not in seen:
                merged.append(w)
                seen.add(w)
            if len(merged) >= self.num_suggestions:
                break

        with self.state_lock:
            if req_id == self.ai_request_id and self.current_prefix == "":
                self.root.after(
                    0, lambda: self.update_buttons(merged, is_ai=True)
                )

    def _trigger_next_word_prediction(self, recent_snapshot, req_id, lang):
        local_ranked = self.predictor.get_swift_next_predictions(
            recent_snapshot, limit=self.num_suggestions
        )
        self.root.after(
            0,
            lambda: self.update_buttons(
                local_ranked, is_ai=bool(local_ranked)
            ),
        )

        if len(local_ranked) < self.num_suggestions:
            api_key = self.settings.get("gemini_api_key", "").strip()
            if api_key and recent_snapshot:
                threading.Thread(
                    target=self.fetch_ai_fallback_words,
                    args=(recent_snapshot, req_id, lang, local_ranked),
                    daemon=True,
                ).start()

    def on_suggestion_click(self, idx):
        chosen = self.current_suggestions[idx]
        if not chosen:
            return
        lang = self.predictor._detect_word_lang(chosen)
        chosen_tokens = chosen.split()

        with self.state_lock:
            typed = self.current_prefix
            self.current_prefix = ""
            for tok in chosen_tokens:
                p1 = (
                    self.context_words[-1]
                    if len(self.context_words) >= 1
                    else None
                )
                p2 = (
                    self.context_words[-2]
                    if len(self.context_words) >= 2
                    else None
                )
                self.predictor.learn_sequence(
                    tok, prev_word=p1, prev_prev_word=p2
                )
                self.context_words.append(tok)
                if len(self.context_words) > 15:
                    self.context_words.pop(0)
            self.ai_request_id += 1
            req_id = self.ai_request_id
            recent_snapshot = list(self.context_words)

        self.is_injecting = True
        try:
            if typed and chosen.lower().startswith(typed.lower()):
                tail = chosen[len(typed) :] + " "
                paste_text_instantly(tail, backspace_count=0)
            else:
                paste_text_instantly(chosen + " ", backspace_count=len(typed))
        finally:
            self.root.after(60, lambda: setattr(self, "is_injecting", False))

        self._trigger_next_word_prediction(recent_snapshot, req_id, lang)

    def _is_point_in_hvk_or_bar(self, x, y):
        if self.hvk_rect:
            l, t, r, b = self.hvk_rect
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

    def on_mouse_click(self, x, y, button, pressed):
        if not pressed:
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
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        thread_id = user32.GetWindowThreadProcessId(hwnd, None)
        hkl = user32.GetKeyboardLayout(thread_id)
        scan_code = user32.MapVirtualKeyExW(vk, 0, hkl)
        key_state = (ctypes.c_ubyte * 256)()
        if user32.GetKeyState(0x10) & 0x8000:
            key_state[0x10] = 0x80
        if user32.GetKeyState(0x14) & 0x0001:
            key_state[0x14] = 0x01
        buf = ctypes.create_unicode_buffer(8)
        res = user32.ToUnicodeEx(vk, scan_code, key_state, buf, len(buf), 0, hkl)
        if res == 1:
            return buf.value[0]
        return ""

    def _commit_word(self, finished_word, trigger_next=True):
        with self.state_lock:
            self.current_prefix = ""
            if finished_word:
                p1 = (
                    self.context_words[-1]
                    if len(self.context_words) >= 1
                    else None
                )
                p2 = (
                    self.context_words[-2]
                    if len(self.context_words) >= 2
                    else None
                )
                self.predictor.learn_sequence(
                    finished_word, prev_word=p1, prev_prev_word=p2
                )
                self.context_words.append(finished_word)
                if len(self.context_words) > 15:
                    self.context_words.pop(0)
            self.ai_request_id += 1
            req_id = self.ai_request_id
            recent_snapshot = list(self.context_words)

        if trigger_next and recent_snapshot:
            lang = self.predictor._detect_word_lang(recent_snapshot[-1])
            self._trigger_next_word_prediction(recent_snapshot, req_id, lang)
        elif not recent_snapshot:
            self.root.after(0, lambda: self.update_buttons([], is_ai=False))

    def on_key_press(self, key):
        if self.is_injecting:
            return

        nav_keys = (
            keyboard.Key.left,
            keyboard.Key.right,
            keyboard.Key.up,
            keyboard.Key.down,
            keyboard.Key.home,
            keyboard.Key.end,
            keyboard.Key.page_up,
            keyboard.Key.page_down,
            keyboard.Key.esc,
            keyboard.Key.tab,
            keyboard.Key.delete,
        )
        if key in nav_keys:
            self._reset_context_buffer(clear_history=False)
            return

        if key == keyboard.Key.backspace:
            with self.state_lock:
                if self.current_prefix:
                    self.current_prefix = self.current_prefix[:-1]
                    prefix_snapshot = self.current_prefix
                else:
                    prefix_snapshot = ""
                ctx_snapshot = list(self.context_words)

            if prefix_snapshot:
                matches = self.predictor.get_prefix_matches(
                    prefix_snapshot,
                    context_words=ctx_snapshot,
                    limit=self.num_suggestions,
                )
                self.root.after(
                    0, lambda: self.update_buttons(matches, is_ai=False)
                )
            else:
                self.root.after(
                    0, lambda: self.update_buttons([], is_ai=False)
                )
            return

        if key in (keyboard.Key.space, keyboard.Key.enter):
            with self.state_lock:
                finished_word = self.current_prefix.strip()
            self._commit_word(finished_word, trigger_next=True)
            return

        ch = self._extract_char_from_key(key)
        if not ch:
            return

        if ch in (",", ".", "!", "?", ";", ":"):
            with self.state_lock:
                finished_word = self.current_prefix.strip()
            self._commit_word(finished_word, trigger_next=False)
            return

        if re.match(r"[а-яА-ЯіІїЇєЄґҐa-zA-Z'-]", ch):
            with self.state_lock:
                self.current_prefix += ch
                prefix_snapshot = self.current_prefix
                ctx_snapshot = list(self.context_words)
                self.ai_request_id += 1
            matches = self.predictor.get_prefix_matches(
                prefix_snapshot,
                context_words=ctx_snapshot,
                limit=self.num_suggestions,
            )
            self.root.after(
                0, lambda: self.update_buttons(matches, is_ai=False)
            )

    def run(self):
        self.kb_listener = keyboard.Listener(on_press=self.on_key_press)
        self.kb_listener.daemon = True
        self.kb_listener.start()

        self.mouse_listener = mouse.Listener(on_click=self.on_mouse_click)
        self.mouse_listener.daemon = True
        self.mouse_listener.start()

        self.root.mainloop()


if __name__ == "__main__":
    settings = load_config()
    settings = show_setup_dialog(settings, force_open=False)
    predictor = SwiftPredictor(
        settings.get("ua_dict_path", ""),
        settings.get("en_dict_path", ""),
    )
    app = HVKOverlayBar(settings, predictor)
    app.run()