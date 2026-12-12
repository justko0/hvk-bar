import configparser
import ctypes
import os
import re
import sqlite3
import sys
import threading
import tkinter as tk
import requests
import win32con
import win32gui
import win32process
from pynput import keyboard

# Визначаємо папку, де лежить сам .exe або .py файл
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")
DB_PATH = os.path.join(BASE_DIR, "hvk_context_memory.db")


def load_config():
    cfg = configparser.ConfigParser()
    if not os.path.exists(CONFIG_PATH):
        cfg["SETTINGS"] = {
            "gemini_api_key": "ВСТАВ_СВІЙ_API_КЛЮЧ_СЮДИ",
            "gemini_model": "gemini-2.5-flash",
            "dict_path": r"D:\HVK_SmartDict\Ukrainian.txt",
            "bar_height": "38",
            "num_suggestions": "4",
        }
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            cfg.write(f)
    else:
        cfg.read(CONFIG_PATH, encoding="utf-8")
    return cfg["SETTINGS"]


settings = load_config()
GEMINI_API_KEY = settings.get("gemini_api_key", "")
GEMINI_MODEL = settings.get("gemini_model", "gemini-2.5-flash")
DICT_PATH = settings.get("dict_path", "")
BAR_HEIGHT = int(settings.get("bar_height", "38"))
NUM_SUGGESTIONS = int(settings.get("num_suggestions", "4"))

BG_COLOR = "#1E1E1E"
BTN_BG = "#2D2D30"
BTN_HOVER = "#3E3E42"
TEXT_COLOR = "#F3F3F3"
ACCENT_COLOR = "#4FC3F7"
HVK_PROCESS_NAMES = ("hvk.exe", "hotvirtualkeyboard.exe", "hvk32.exe")

context_words = []
current_prefix = ""
state_lock = threading.Lock()
ai_request_id = 0
kb_controller = keyboard.Controller()


class SmartPredictor:
    def __init__(self):
        self.words_freq = {}
        self._init_db()

    def _init_db(self):
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("CREATE TABLE IF NOT EXISTS user_words (word TEXT PRIMARY KEY, freq INTEGER)")
        c.execute("SELECT word, freq FROM user_words")
        for w, f in c.fetchall():
            self.words_freq[w] = f
        conn.close()

        if DICT_PATH and os.path.exists(DICT_PATH):
            with open(DICT_PATH, "r", encoding="utf-8-sig", errors="ignore") as f:
                lines = [line.strip() for line in f if line.strip()]
            total = len(lines)
            for idx, w in enumerate(lines):
                if w not in self.words_freq:
                    self.words_freq[w] = max(1, (total - idx) // 500)

    def learn_word(self, word):
        clean = re.sub(r"[^а-яА-ЯіІїЇєЄґҐa-zA-Z'-]", "", word)
        if len(clean) < 3 or len(clean) > 35:
            return
        self.words_freq[clean] = self.words_freq.get(clean, 0) + 5
        threading.Thread(target=self._save_to_db, args=(clean, self.words_freq[clean]), daemon=True).start()

    def _save_to_db(self, word, freq):
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute(
            "INSERT INTO user_words (word, freq) VALUES (?, ?) ON CONFLICT(word) DO UPDATE SET freq = ?",
            (word, freq, freq),
        )
        conn.commit()
        conn.close()

    def get_prefix_matches(self, prefix, limit=NUM_SUGGESTIONS):
        if not prefix:
            return []
        p_low = prefix.lower()
        is_cap = prefix[0].isupper()
        matches = [
            (w, f) for w, f in self.words_freq.items()
            if w.lower().startswith(p_low) and w.lower() != p_low
        ]
        matches.sort(key=lambda x: x[1], reverse=True)
        return [w.capitalize() if is_cap else w for w, _ in matches[:limit]]


predictor = SmartPredictor()


def fetch_ai_next_words(recent_words, req_id, callback):
    if not recent_words or not GEMINI_API_KEY or "ВСТАВ" in GEMINI_API_KEY:
        return
    phrase = " ".join(recent_words[-10:])
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    prompt = (
        f"Ти підказка слів на екранній клавіатурі. Користувач щойно написав: «{phrase}».\n"
        f"Запропонуй рівно {NUM_SUGGESTIONS} найбільш імовірних НАСТУПНИХ слова, які логічно "
        f"продовжать цю фразу (з правильним відмінком, родом та мовою тексту).\n"
        f"Виведи ТІЛЬКИ {NUM_SUGGESTIONS} слів через кому, без лапок, крапок і пояснень."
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
            words = [w for w in words if w][:NUM_SUGGESTIONS]
            if words:
                callback(req_id, words)
    except Exception:
        pass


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
    def __init__(self):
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

        self.buttons = []
        for i in range(NUM_SUGGESTIONS):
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

        self.current_suggestions = [""] * NUM_SUGGESTIONS
        self.is_visible = False
        self._track_hvk_position()

    def _track_hvk_position(self):
        rect = find_hvk_window()
        if rect:
            left, top, right, _ = rect
            width = right - left
            bar_y = max(0, top - BAR_HEIGHT)
            self.root.geometry(f"{width}x{BAR_HEIGHT}+{left}+{bar_y}")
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
        for i in range(NUM_SUGGESTIONS):
            word = words[i] if i < len(words) else ""
            self.current_suggestions[i] = word
            self.buttons[i].config(text=word, fg=color)

    def on_ai_result(self, req_id, words):
        with state_lock:
            if req_id == ai_request_id and current_prefix == "":
                self.root.after(0, lambda: self.update_buttons(words, is_ai=True))

    def on_suggestion_click(self, idx):
        chosen = self.current_suggestions[idx]
        if not chosen:
            return
        global current_prefix, ai_request_id
        with state_lock:
            chars_to_erase = len(current_prefix)
            current_prefix = ""
            context_words.append(chosen)
            if len(context_words) > 15:
                context_words.pop(0)
            ai_request_id += 1
            req_id = ai_request_id
            recent_snapshot = list(context_words)

        predictor.learn_word(chosen)
        for _ in range(chars_to_erase):
            kb_controller.press(keyboard.Key.backspace)
            kb_controller.release(keyboard.Key.backspace)
        kb_controller.type(chosen + " ")

        self.update_buttons(["..."], is_ai=True)
        threading.Thread(
            target=fetch_ai_next_words,
            args=(recent_snapshot, req_id, self.on_ai_result),
            daemon=True,
        ).start()


overlay = None


def on_key_press(key):
    global current_prefix, ai_request_id
    try:
        if hasattr(key, "char") and key.char is not None:
            if key.char.isalnum() or key.char in ("'", "-", "’"):
                with state_lock:
                    current_prefix += key.char
                    prefix_now = current_prefix
                    ai_request_id += 1
                matches = predictor.get_prefix_matches(prefix_now)
                if overlay:
                    overlay.root.after(0, lambda: overlay.update_buttons(matches, is_ai=False))
            else:
                _commit_current_word()
        elif key in (keyboard.Key.space, keyboard.Key.enter, keyboard.Key.tab):
            _commit_current_word()
        elif key == keyboard.Key.backspace:
            with state_lock:
                if current_prefix:
                    current_prefix = current_prefix[:-1]
                    prefix_now = current_prefix
                else:
                    prefix_now = ""
            matches = predictor.get_prefix_matches(prefix_now)
            if overlay:
                overlay.root.after(0, lambda: overlay.update_buttons(matches, is_ai=False))
    except Exception:
        pass


def _commit_current_word():
    global current_prefix, ai_request_id
    with state_lock:
        finished = current_prefix
        current_prefix = ""
        if finished:
            context_words.append(finished)
            if len(context_words) > 15:
                context_words.pop(0)
        ai_request_id += 1
        req_id = ai_request_id
        recent_snapshot = list(context_words)

    if finished:
        predictor.learn_word(finished)
    if recent_snapshot and overlay:
        threading.Thread(
            target=fetch_ai_next_words,
            args=(recent_snapshot, req_id, overlay.on_ai_result),
            daemon=True,
        ).start()


if __name__ == "__main__":
    overlay = HVKOverlayBar()
    listener = keyboard.Listener(on_press=on_key_press)
    listener.start()
    overlay.root.mainloop()
