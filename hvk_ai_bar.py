import configparser
import ctypes
import glob
import os
import re
import sqlite3
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
import requests
import win32con
import win32gui
import win32process
from pynput import keyboard

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")

BG_COLOR = "#1E1E1E"
BTN_BG = "#2D2D30"
BTN_HOVER = "#3E3E42"
TEXT_COLOR = "#F3F3F3"
ACCENT_COLOR = "#4FC3F7"
HVK_PROCESS_NAMES = ("hvk.exe", "hotvirtualkeyboard.exe", "hvk32.exe")


def get_active_language():
    """Визначає поточну мовну розкладку активного вікна Windows ('uk' або 'en')."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        thread_id = user32.GetWindowThreadProcessId(hwnd, None)
        klid = user32.GetKeyboardLayout(thread_id)
        lang_id = klid & 0xFFFF
        # 0x0422 — Українська, 0x0409 / 0x0809 — Англійська
        if lang_id == 0x0422:
            return "uk"
        return "en"
    except Exception:
        return "uk"


def load_config():
    cfg = configparser.ConfigParser()
    if os.path.exists(CONFIG_PATH):
        cfg.read(CONFIG_PATH, encoding="utf-8")
        if "SETTINGS" in cfg:
            return dict(cfg["SETTINGS"])
    return {
        "gemini_api_key": "",
        "gemini_model": "gemini-2.5-flash",
        "dict_dir": "",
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
    dict_dir = current_settings.get("dict_dir", "").strip()

    if not force_open and api_key and dict_dir and os.path.isdir(dict_dir):
        return current_settings

    dialog = tk.Tk()
    dialog.title("Налаштування HVK AI Bar")
    dialog.geometry("500x260")
    dialog.resizable(False, False)
    dialog.configure(bg=BG_COLOR)
    dialog.attributes("-topmost", True)

    dialog.update_idletasks()
    x = (dialog.winfo_screenwidth() // 2) - 250
    y = (dialog.winfo_screenheight() // 2) - 130
    dialog.geometry(f"+{x}+{y}")

    result = {}
    cancelled = {"flag": False}

    def on_close():
        cancelled["flag"] = True
        dialog.destroy()

    dialog.protocol("WM_DELETE_WINDOW", on_close)

    tk.Label(
        dialog,
        text="1. Введіть свій Google Gemini API ключ:",
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", 10, "bold"),
    ).pack(anchor="w", padx=20, pady=(15, 5))

    api_frame = tk.Frame(dialog, bg=BG_COLOR)
    api_frame.pack(fill="x", padx=20)

    api_var = tk.StringVar(value=api_key)
    api_entry = tk.Entry(
        api_frame,
        textvariable=api_var,
        bg=BTN_BG,
        fg="#FFFFFF",
        insertbackground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10),
    )
    api_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))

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
        padx=10,
        cursor="hand2",
    ).pack(side="right", ipady=3)

    tk.Label(
        dialog,
        text="2. Папка, де знаходяться словники (.txt) та база навчання:",
        bg=BG_COLOR,
        fg=TEXT_COLOR,
        font=("Segoe UI", 10, "bold"),
    ).pack(anchor="w", padx=20, pady=(18, 5))

    dir_frame = tk.Frame(dialog, bg=BG_COLOR)
    dir_frame.pack(fill="x", padx=20)

    default_dir = dict_dir if dict_dir else BASE_DIR
    dir_var = tk.StringVar(value=default_dir)
    dir_entry = tk.Entry(
        dir_frame,
        textvariable=dir_var,
        bg=BTN_BG,
        fg="#FFFFFF",
        insertbackground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 10),
    )
    dir_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))

    def browse_folder():
        chosen_dir = filedialog.askdirectory(title="Оберіть папку зі словниками Hot Virtual Keyboard")
        if chosen_dir:
            dir_var.set(os.path.normpath(chosen_dir))

    tk.Button(
        dir_frame,
        text="Обрати папку...",
        command=browse_folder,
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
        entered_dir = dir_var.get().strip()

        if not entered_dir:
            messagebox.showwarning("Увага", "Вкажіть папку для словників!", parent=dialog)
            return

        if not os.path.exists(entered_dir):
            try:
                os.makedirs(entered_dir, exist_ok=True)
            except Exception as e:
                messagebox.showerror("Помилка", f"Не вдалося створити папку:\n{e}", parent=dialog)
                return

        new_cfg = dict(current_settings)
        new_cfg["gemini_api_key"] = entered_api
        new_cfg["dict_dir"] = entered_dir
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
    ).pack(pady=(25, 10), ipadx=20, ipady=6)

    dialog.mainloop()

    if cancelled["flag"] and not force_open:
        sys.exit(0)
    return result if result else current_settings


class SmartPredictor:
    def __init__(self, dict_dir):
        self.dict_dir = dict_dir
        self.db_path = os.path.join(dict_dir, "hvk_context_memory.db")
        # Окремі словники під українську та англійську розкладки
        self.words_freq = {"uk": {}, "en": {}}
        self._init_db()

    @staticmethod
    def _detect_word_lang(word):
        return "uk" if re.search(r"[а-яА-ЯіІїЇєЄґҐ]", word) else "en"

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("CREATE TABLE IF NOT EXISTS user_words (word TEXT PRIMARY KEY, freq INTEGER)")
        c.execute("SELECT word, freq FROM user_words")
        for w, f in c.fetchall():
            lang = self._detect_word_lang(w)
            self.words_freq[lang][w] = f
        conn.close()

        if self.dict_dir and os.path.isdir(self.dict_dir):
            txt_files = glob.glob(os.path.join(self.dict_dir, "*.txt"))
            for file_path in txt_files:
                try:
                    with open(file_path, "r", encoding="utf-8-sig", errors="ignore") as f:
                        lines = [line.strip() for line in f if line.strip()]
                    total = len(lines)
                    for idx, w in enumerate(lines):
                        lang = self._detect_word_lang(w)
                        if w not in self.words_freq[lang]:
                            self.words_freq[lang][w] = max(1, (total - idx) // 500)
                except Exception:
                    pass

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

    def get_prefix_matches(self, prefix, lang, limit=4):
        if not prefix:
            return []
        p_low = prefix.lower()
        is_cap = prefix[0].isupper()
        target_dict = self.words_freq.get(lang, {})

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
        self.kb_controller = keyboard.Controller()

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

        # Індикатор поточної мовної розкладки ліворуч
        self.lang_label = tk.Label(
            self.root,
            text=self.current_lang.upper(),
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
        self.settings_btn.pack(side="right", fill="y", padx=(0, 2), pady=3)

        self.current_suggestions = [""] * self.num_suggestions
        self.is_visible = False
        self._track_hvk_position()

    def reopen_settings(self):
        self.root.withdraw()
        self.is_visible = False
        updated = show_setup_dialog(self.settings, force_open=True)
        self.settings.update(updated)
        self.predictor = SmartPredictor(self.settings.get("dict_dir", BASE_DIR))

    def _track_hvk_position(self):
        # Оновлюємо індикатор розкладки активного вікна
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
        lang = get_active_language()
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
        for _ in range(chars_to_erase):
            self.kb_controller.press(keyboard.Key.backspace)
            self.kb_controller.release(keyboard.Key.backspace)
        self.kb_controller.type(chosen + " ")

        self.update_buttons(["..."], is_ai=True)
        threading.Thread(
            target=self.fetch_ai_next_words,
            args=(recent_snapshot, req_id, lang),
            daemon=True,
        ).start()

    def on_key_press(self, key):
        lang = get_active_language()
        try:
            if hasattr(key, "char") and key.char is not None:
                if key.char.isalnum() or key.char in ("'", "-", "’"):
                    with self.state_lock:
                        self.current_prefix += key.char
                        prefix_now = self.current_prefix
                        self.ai_request_id += 1
                    matches = self.predictor.get_prefix_matches(prefix_now, lang, self.num_suggestions)
                    self.root.after(0, lambda: self.update_buttons(matches, is_ai=False))
                else:
                    self._commit_current_word(lang)
            elif key in (keyboard.Key.space, keyboard.Key.enter, keyboard.Key.tab):
                self._commit_current_word(lang)
            elif key == keyboard.Key.backspace:
                with self.state_lock:
                    if self.current_prefix:
                        self.current_prefix = self.current_prefix[:-1]
                        prefix_now = self.current_prefix
                    else:
                        prefix_now = ""
                matches = self.predictor.get_prefix_matches(prefix_now, lang, self.num_suggestions)
                self.root.after(0, lambda: self.update_buttons(matches, is_ai=False))
        except Exception:
            pass

    def _commit_current_word(self, lang):
        with self.state_lock:
            finished = self.current_prefix
            self.current_prefix = ""
            if finished:
                self.context_words.append(finished)
                if len(self.context_words) > 15:
                    self.context_words.pop(0)
            self.ai_request_id += 1
            req_id = self.ai_request_id
            recent_snapshot = list(self.context_words)

        if finished:
            self.predictor.learn_word(finished)
        if recent_snapshot:
            threading.Thread(
                target=self.fetch_ai_next_words,
                args=(recent_snapshot, req_id, lang),
                daemon=True,
            ).start()


if __name__ == "__main__":
    cfg = load_config()
    cfg = show_setup_dialog(cfg)

    predictor = SmartPredictor(cfg.get("dict_dir", BASE_DIR))
    overlay = HVKOverlayBar(cfg, predictor)

    listener = keyboard.Listener(on_press=overlay.on_key_press)
    listener.start()

    overlay.root.mainloop()
