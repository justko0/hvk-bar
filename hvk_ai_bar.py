import configparser
import ctypes
from ctypes import wintypes
import os
import re
import sqlite3
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import requests
import win32clipboard
import win32con
import win32gui
import win32process

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")

BG_COLOR = "#1E1E1E"
BTN_BG = "#2D2D30"
BTN_HOVER = "#3E3E42"
CLOSE_HOVER = "#C42B1C"
TEXT_COLOR = "#F3F3F3"
ACCENT_COLOR = "#4FC3F7"
HVK_PROCESS_NAMES = ("hvk.exe", "hotvirtualkeyboard.exe", "hvk32.exe")

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_PACKET = 0xE7
VK_BACK = 0x08
VK_RETURN = 0x0D
VK_SPACE = 0x20


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, ctypes.POINTER(KBDLLHOOKSTRUCT)
)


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
    user32 = ctypes.windll.user32

    for _ in range(backspace_count):
        user32.keybd_event(0x08, 0, 0, 0)
        user32.keybd_event(0x08, 0, 2, 0)

    old_clipboard = None
    try:
        win32clipboard.OpenClipboard()
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            old_clipboard = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text_to_paste)
        win32clipboard.CloseClipboard()
    except Exception:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass
        return

    user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(0x56, 0, 0, 0)
    user32.keybd_event(0x56, 0, 2, 0)
    user32.keybd_event(0x11, 0, 2, 0)

    if old_clipboard is not None:
        def restore_cb():
            time.sleep(0.12)
            try:
                win32clipboard.OpenClipboard()
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, old_clipboard)
                win32clipboard.CloseClipboard()
            except Exception:
                try:
                    win32clipboard.CloseClipboard()
                except Exception:
                    pass

        threading.Thread(target=restore_cb, daemon=True).start()


def load_config():
    cfg = configparser.ConfigParser()
    if os.path.exists(CONFIG_PATH):
        cfg.read(CONFIG_PATH, encoding="utf-8")
        if "SETTINGS" in cfg:
            return dict(cfg["SETTINGS"])
    return {
        "gemini_api_key": "",
        "gemini_model": "gemini-2.5-flash",
        "ua_dict_path": "",
        "en_dict_path": "",
        "bar_height": "38",
        "num_suggestions": "4",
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

    has_valid_dict = (ua_path and os.path.isfile(ua_path)) or (en_path and os.path.isfile(en_path))
    if not force_open and api_key and has_valid_dict:
        return current_settings

    dialog = tk.Tk()
    dialog.title("Налаштування HVK AI Bar")
    dialog.geometry("540x330")
    dialog.resizable(False, False)
    dialog.configure(bg=BG_COLOR)
    dialog.attributes("-topmost", True)

    dialog.update_idletasks()
    x = (dialog.winfo_screenwidth() // 2) - 270
    y = (dialog.winfo_screenheight() // 2) - 165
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
    ).pack(anchor="w", padx=20, pady=(15, 4))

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
    ).pack(anchor="w", padx=20, pady=(14, 4))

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
            title="Оберіть файл українського словника (ua.dic)",
            filetypes=[("Словники HVK", "*.dic;*.txt"), ("Усі файли", "*.*")],
        )
        if file_path:
            norm_path = os.path.normpath(file_path)
            ua_var.set(norm_path)
            if not en_var.get().strip():
                candidate_en = os.path.join(os.path.dirname(norm_path), "en.dic")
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
    ).pack(anchor="w", padx=20, pady=(14, 4))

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
            title="Оберіть файл англійського словника (en.dic)",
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

    def on_save_and_start():
        entered_api = api_var.get().strip()
        entered_ua = ua_var.get().strip()
        entered_en = en_var.get().strip()

        if not entered_ua and not entered_en:
            messagebox.showwarning("Увага", "Оберіть хоча б один файл словника (UA або EN)!", parent=dialog)
            return

        new_cfg = dict(current_settings)
        new_cfg["gemini_api_key"] = entered_api
        new_cfg["ua_dict_path"] = entered_ua
        new_cfg["en_dict_path"] = entered_en
        save_config(new_cfg)
        result.update(new_cfg)
        dialog.destroy()

    tk.Button(
        dialog,
        text="Зберегти та запустити панель",
        command=on_save_and_start,
        bg="#007ACC",
        fg="#FFFFFF",
        activebackground="#005A9E",
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10, "bold"),
        cursor="hand2",
    ).pack(pady=(22, 10), ipadx=20, ipady=6)

    dialog.mainloop()

    if cancelled["flag"] and not force_open:
        sys.exit(0)
    return result if result else current_settings


class SmartPredictor:
    def __init__(self, ua_dict_path, en_dict_path):
        self.ua_dict_path = ua_dict_path
        self.en_dict_path = en_dict_path

        ref_path = ua_dict_path if ua_dict_path else en_dict_path
        storage_dir = os.path.dirname(ref_path) if ref_path and os.path.exists(os.path.dirname(ref_path)) else BASE_DIR
        self.db_path = os.path.join(storage_dir, "hvk_context_memory.db")

        self.words_freq = {"uk": {}, "en": {}}
        self._init_db(storage_dir)

    @staticmethod
    def _detect_word_lang(word):
        return "uk" if re.search(r"[а-яА-ЯіІїЇєЄґҐ]", word) else "en"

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
            if word not in self.words_freq[lang]:
                self.words_freq[lang][word] = max(1, (total - idx) // 500) + base_boost

    def _init_db(self, storage_dir):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("CREATE TABLE IF NOT EXISTS user_words (word TEXT PRIMARY KEY, freq INTEGER)")
        c.execute("SELECT word, freq FROM user_words")
        for w, f in c.fetchall():
            lang = self._detect_word_lang(w)
            self.words_freq[lang][w] = f
        conn.close()

        self._read_dic_file(self.ua_dict_path, forced_lang="uk", base_boost=0)
        self._read_dic_file(self.en_dict_path, forced_lang="en", base_boost=0)

        custom_dic = os.path.join(storage_dir, "custom.dic")
        if os.path.isfile(custom_dic):
            self._read_dic_file(custom_dic, forced_lang=None, base_boost=50)

    def learn_word(self, word):
        clean = re.sub(r"[^а-яА-ЯіІїЇєЄґҐa-zA-Z'-]", "", word)
        if len(clean) < 3 or len(clean) > 35:
            return
        lang = self._detect_word_lang(clean)
        self.words_freq[lang][clean] = self.words_freq[lang].get(clean, 0) + 5
        threading.Thread(
            target=self._save_to_db, args=(clean, self.words_freq[lang][clean]), daemon=True
        ).start()

    def _save_to_db(self, word, freq):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute(
            "INSERT INTO user_words (word, freq) VALUES (?, ?) ON CONFLICT(word) DO UPDATE SET freq = ?",
            (word, freq, freq),
        )
        conn.commit()
        conn.close()

    def get_prefix_matches(self, prefix, lang=None, limit=4):
        if not prefix:
            return []
        detected_lang = lang if lang else self._detect_word_lang(prefix)
        p_low = prefix.lower()
        is_cap = prefix[0].isupper()
        target_dict = self.words_freq.get(detected_lang, {})

        matches = [
            (w, f) for w, f in target_dict.items()
            if w.lower().startswith(p_low) and w.lower() != p_low
        ]
        matches.sort(key=lambda x: x[1], reverse=True)
        return [w.capitalize() if is_cap else w for w, _ in matches[:limit]]


def find_hvk_window():
    target_rect = None
    kernel32 = ctypes.windll.kernel32

    def enum_cb(hwnd, _):
        nonlocal target_rect
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            h_proc = kernel32.OpenProcess(0x1000, False, pid)
            if h_proc:
                buf = ctypes.create_unicode_buffer(512)
                size = ctypes.c_ulong(512)
                if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
                    exe_name = os.path.basename(buf.value).lower()
                    if exe_name in HVK_PROCESS_NAMES or ("hvk" in exe_name and "svc" not in exe_name):
                        rect = win32gui.GetWindowRect(hwnd)
                        if (rect[2] - rect[0]) > 200 and (rect[3] - rect[1]) > 80:
                            target_rect = rect
                kernel32.CloseHandle(h_proc)
        except Exception:
            pass

    win32gui.EnumWindows(enum_cb, None)
    return target_rect


class HVKOverlayBar:
    def __init__(self, settings, predictor):
        self.settings = settings
        self.predictor = predictor
        self.bar_height = int(settings.get("bar_height", "38"))
        self.num_suggestions = int(settings.get("num_suggestions", "4"))

        self.context_words = []
        self.current_prefix = ""
        self.current_lang = get_active_language()
        self.state_lock = threading.Lock()
        self.ai_request_id = 0
        self.hook_id = None
        self._hook_proc = None

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG_COLOR)

        self.root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
        ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        win32gui.SetWindowLong(
            hwnd,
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

        self.buttons = []
        for i in range(self.num_suggestions):
            btn = tk.Button(
                self.root,
                text="",
                bg=BTN_BG,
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
        self.close_btn.bind("<Enter>", lambda _: self.close_btn.config(bg=CLOSE_HOVER, fg="#FFFFFF"))
        self.close_btn.bind("<Leave>", lambda _: self.close_btn.config(bg=BTN_BG, fg="#AAAAAA"))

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

        self.current_suggestions = [""] * self.num_suggestions
        self.is_visible = False
        self._track_hvk_position()

    def exit_app(self):
        if self.hook_id:
            try:
                ctypes.windll.user32.UnhookWindowsHookEx(self.hook_id)
            except Exception:
                pass
            self.hook_id = None
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    def reopen_settings(self):
        self.root.withdraw()
        self.is_visible = False
        updated = show_setup_dialog(self.settings, force_open=True)
        self.settings.update(updated)
        self.predictor = SmartPredictor(
            self.settings.get("ua_dict_path", ""),
            self.settings.get("en_dict_path", ""),
        )

    def _track_hvk_position(self):
        active_lang = get_active_language()
        if active_lang != self.current_lang:
            self.current_lang = active_lang
            self.lang_label.config(text="UA" if active_lang == "uk" else "EN")

        rect = find_hvk_window()
        if rect:
            left, top, right, _ = rect
            width = right - left
            bar_y = max(0, top - self.bar_height)
            self.root.geometry(f"{width}x{self.bar_height}+{left}+{bar_y}")
            if not self.is_visible:
                self.root.deiconify()
                self.is_visible = True
        else:
            if self.is_visible:
                self.root.withdraw()
                self.is_visible = False
        self.root.after(100, self._track_hvk_position)

    def update_buttons(self, words, is_ai=False):
        color = ACCENT_COLOR if is_ai else TEXT_COLOR
        for i in range(self.num_suggestions):
            word = words[i] if i < len(words) else ""
            self.current_suggestions[i] = word
            self.buttons[i].config(text=word, fg=color)

    def fetch_ai_next_words(self, recent_words, req_id, lang):
        api_key = self.settings.get("gemini_api_key", "").strip()
        model = self.settings.get("gemini_model", "gemini-2.5-flash")
        if not recent_words or not api_key:
            return

        lang_name = "українською мовою" if lang == "uk" else "англійською мовою (English)"
        phrase = " ".join(recent_words[-10:])
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        prompt = (
            f"Ти підказка слів на екранній клавіатурі. Користувач щойно написав: «{phrase}».\n"
            f"Запропонуй рівно {self.num_suggestions} найбільш імовірних НАСТУПНИХ слова виключно {lang_name}, "
            f"які логічно продовжать цю фразу (з правильним відмінком і родом).\n"
            f"Виведи ТІЛЬКИ {self.num_suggestions} слів через кому, без лапок, крапок і пояснень."
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 40},
        }
        try:
            resp = requests.post(url, json=payload, timeout=5)
            if resp.status_code == 200:
                raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                words = [re.sub(r"[^\w'-]", "", w.strip()) for w in raw.split(",")]
                words = [w for w in words if w][:self.num_suggestions]
                if words:
                    with self.state_lock:
                        if req_id == self.ai_request_id and self.current_prefix == "":
                            self.root.after(0, lambda: self.update_buttons(words, is_ai=True))
        except Exception:
            pass

    def on_suggestion_click(self, idx):
        chosen = self.current_suggestions[idx]
        if not chosen or chosen == "...":
            return
        lang = self.predictor._detect_word_lang(chosen)
        with self.state_lock:
            chars_to_erase = len(self.current_prefix)
            self.current_prefix = ""
            self.context_words.append(chosen)
            if len(self.context_words) > 15:
                self.context_words.pop(0)
            self.ai_request_id += 1
            req_id = self.ai_request_id
            recent_snapshot = list(self.context_words)

        self.predictor.learn_word(chosen)
        paste_text_instantly(chosen + " ", backspace_count=chars_to_erase)

        self.update_buttons(["..."], is_ai=True)
        threading.Thread(
            target=self.fetch_ai_next_words,
            args=(recent_snapshot, req_id, lang),
            daemon=True,
        ).start()

    @staticmethod
    def _vk_to_unicode_char(vk_code, scan_code):
        if vk_code == VK_PACKET:
            return chr(scan_code)

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        thread_id = user32.GetWindowThreadProcessId(hwnd, None)
        hkl = user32.GetKeyboardLayout(thread_id)

        key_state = (ctypes.c_ubyte * 256)()
        if user32.GetKeyState(0x10) & 0x8000:
            key_state[0x10] = 0x80
        if user32.GetKeyState(0x14) & 0x0001:
            key_state[0x14] = 0x01

        buf = ctypes.create_unicode_buffer(8)
        res = user32.ToUnicodeEx(vk_code, scan_code, key_state, buf, len(buf), 0, hkl)
        if res == 1:
            return buf.value[0]
        return ""

    def _process_key_event(self, vk_code, scan_code):
        if vk_code == VK_BACK:
            with self.state_lock:
                if self.current_prefix:
                    self.current_prefix = self.current_prefix[:-1]
                    prefix_snapshot = self.current_prefix
                else:
                    prefix_snapshot = ""
            if prefix_snapshot:
                matches = self.predictor.get_prefix_matches(
                    prefix_snapshot, limit=self.num_suggestions
                )
                self.root.after(0, lambda: self.update_buttons(matches, is_ai=False))
            else:
                self.root.after(0, lambda: self.update_buttons([], is_ai=False))
            return

        if vk_code in (VK_SPACE, VK_RETURN):
            with self.state_lock:
                finished_word = self.current_prefix.strip()
                self.current_prefix = ""
                if finished_word:
                    self.context_words.append(finished_word)
                    if len(self.context_words) > 15:
                        self.context_words.pop(0)
                self.ai_request_id += 1
                req_id = self.ai_request_id
                recent_snapshot = list(self.context_words)

            if finished_word:
                self.predictor.learn_word(finished_word)

            if recent_snapshot:
                lang = self.predictor._detect_word_lang(recent_snapshot[-1])
                self.root.after(0, lambda: self.update_buttons(["..."], is_ai=True))
                threading.Thread(
                    target=self.fetch_ai_next_words,
                    args=(recent_snapshot, req_id, lang),
                    daemon=True,
                ).start()
            else:
                self.root.after(0, lambda: self.update_buttons([], is_ai=False))
            return

        ch = self._vk_to_unicode_char(vk_code, scan_code)
        if ch and re.match(r"[а-яА-ЯіІїЇєЄґҐa-zA-Z'-]", ch):
            with self.state_lock:
                self.current_prefix += ch
                prefix_snapshot = self.current_prefix
                self.ai_request_id += 1
            matches = self.predictor.get_prefix_matches(
                prefix_snapshot, limit=self.num_suggestions
            )
            self.root.after(0, lambda: self.update_buttons(matches, is_ai=False))

    def _start_keyboard_hook(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        def low_level_handler(n_code, w_param, l_param):
            if n_code >= 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                info = l_param.contents
                self._process_key_event(info.vkCode, info.scanCode)
            return user32.CallNextHookEx(self.hook_id, n_code, w_param, l_param)

        self._hook_proc = HOOKPROC(low_level_handler)
        h_mod = kernel32.GetModuleHandleW(None)
        self.hook_id = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc, h_mod, 0)

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def run(self):
        hook_thread = threading.Thread(target=self._start_keyboard_hook, daemon=True)
        hook_thread.start()
        self.root.mainloop()


if __name__ == "__main__":
    settings = load_config()
    settings = show_setup_dialog(settings, force_open=False)
    predictor = SmartPredictor(
        settings.get("ua_dict_path", ""),
        settings.get("en_dict_path", ""),
    )
    app = HVKOverlayBar(settings, predictor)
    app.run()
