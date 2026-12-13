# HVK AI Bar — Predictive Text Overlay for Hot Virtual Keyboard

A working prototype of a SwiftKey-style predictive text overlay bar for Windows, designed to dock directly above the **Hot Virtual Keyboard (HVK)** on-screen keyboard. It combines fast local prefix matching, OSA fuzzy typo correction, a self-learning 4-gram SQLite context engine, and Google Gemini API fallback predictions.

> **Note for developers:** The entire codebase (variables, functions, comments, and architecture) is written in English, except for user-facing UI strings (`tkinter` setup dialog), status messages, and Gemini prompts, which are intentionally written in Ukrainian as Ukrainian is the primary target language alongside English.

---

## Implemented Features (Current Prototype)

1. **Window Docking & Focus Preservation (`HVKOverlayBar`, `find_hvk_window`):**
   - Automatically detects the active HVK window (`hvk.exe`, `hotvirtualkeyboard.exe`, `hvk32.exe`) using Win32 API (`EnumWindows`, `QueryFullProcessImageNameW`) with PID caching.
   - Renders as a borderless topmost overlay (`WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`) without stealing focus from the target input field or HVK.
   - Tracks window position smoothly via a 25 ms polling loop + `SetWindowPos(..., HWND_TOPMOST)` and listens to foreground window changes via `SetWinEventHook` (`EVENT_SYSTEM_FOREGROUND`).
   - Automatically detects the active Windows keyboard layout (`UA` / `EN`) via `GetKeyboardLayout` and supports Per-Monitor DPI Awareness (`SetProcessDpiAwareness(2)`).

2. **Hybrid Prediction Engine (`SwiftPredictor`):**
   - **Fast Prefix Lookup & Typo Correction:** Binary search (`bisect`) over sorted vocabulary (`best_uk_custom.dic`, `best_en_custom.dic`, `custom.dic`) combined with Optimal String Alignment (OSA / Damerau–Levenshtein) fuzzy distance matching.
   - **Adaptive 4-Gram Context Engine (SQLite WAL):** Stores unigram frequencies (`user_words`) and context N-grams (`ngrams` up to 3 preceding tokens + `<s>` sentence start) in `hvk_context_memory.db` via a background batch writer thread, supporting multi-word phrase continuation.
   - **Smart Punctuation & Editing:** Automatically adjusts spacing after accepted suggestions (`"word ,"` → `"word, "`), restores the previous word on `Backspace` immediately after space, and provides a one-click learning toggle (`🧠` / `⏸`).
   - **AI Next-Word Fallback:** Asynchronously queries the Google Gemini API (`gemini-2.5-flash`, `gemini-2.5-flash-lite`, `gemini-2.5-pro`) with debouncing and response caching when local N-gram candidates are fewer than the configured suggestion slots (`3–5`).

3. **Built-in Dictionary Builder & Configuration (`show_setup_dialog`):**
   - GUI settings dialog (`config.ini`) for optional Gemini API key, dictionary paths, suggestion slot count (`3–5`), Gemini model selection, learning/punctuation toggles, memory reset, and Windows startup integration (`HKCU\...\Run`).
   - Built-in dictionary builder that downloads and merges OpenSubtitles frequency lists with the VESUM morphological dictionary (for Ukrainian) and Google 10k written vocabulary (for English).

---

## Project Structure

- `hvk_ai_bar.py` — Main application source code.
- `config.example.ini` — Sample configuration template.
- `requirements.txt` — Python dependencies.
- `.github/workflows/` — GitHub Actions workflow for automated standalone `.exe` builds via PyInstaller.

---

## Local Setup & Build

```bash
pip install -r requirements.txt
copy config.example.ini config.ini
python hvk_ai_bar.py
```

Build standalone Windows executable:
```bash
pyinstaller --noconsole --onefile --name HVK_AI_Bar hvk_ai_bar.py
```

---

## Roadmap / Areas for Production Hardening

- [ ] **Direct HVK Click Interception & Input Reliability:** Ensure 100% reliable character capture across all Windows target apps (browsers, Electron apps, messengers) when typing via mouse/touch on HVK, avoiding any race conditions with injected keystrokes.
- [ ] **Smart Caret / Field Context Awareness:** Utilize Windows UI Automation (UIA) where available to read surrounding text around the caret when switching fields, rather than relying solely on keystroke history.
- [ ] **UI Polish & High-DPI Scaling:** Refine custom button styling/animations and multi-monitor DPI transitions.
- [ ] **System Tray & Installer Packaging:** Add a system tray icon for background control and package with a clean Windows installer or portable bundle.
