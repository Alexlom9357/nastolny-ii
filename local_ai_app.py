import collections
import ctypes
import ctypes.wintypes as wt
import difflib
import json
import math
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, scrolledtext, ttk
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import winreg

# Safe stdio under pythonw.exe / --windowed .exe
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

# Enable 1:1 hardware pixel DPI awareness on Windows for accurate screen OCR & mouse clicks
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

try:
    import pyautogui
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.02
except Exception:
    pyautogui = None

try:
    import numpy as np
    import sounddevice as sd
    from faster_whisper import WhisperModel
    VOICE_AVAILABLE = True
except Exception:
    VOICE_AVAILABLE = False


def _resolve_app_dirs():
    """Support both `python local_ai_app.py` and PyInstaller `dist/LocalAI.exe`."""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        parent_dir = os.path.dirname(exe_dir)
        if os.path.isdir(os.path.join(exe_dir, "voices")):
            app_dir = exe_dir
        elif os.path.isdir(os.path.join(parent_dir, "voices")):
            app_dir = parent_dir
        else:
            app_dir = exe_dir
        bundle_dir = getattr(sys, "_MEIPASS", app_dir)
    else:
        app_dir = os.path.dirname(os.path.abspath(__file__))
        bundle_dir = app_dir
    return app_dir, bundle_dir


BASE_DIR, BUNDLE_DIR = _resolve_app_dirs()
VOICES_DIR = os.path.join(BASE_DIR, "voices") if os.path.isdir(os.path.join(BASE_DIR, "voices")) else os.path.join(BUNDLE_DIR, "voices")
OCR_SCRIPT = os.path.join(BASE_DIR, "screen_ocr.ps1") if os.path.isfile(os.path.join(BASE_DIR, "screen_ocr.ps1")) else os.path.join(BUNDLE_DIR, "screen_ocr.ps1")

OLLAMA_URL = "http://127.0.0.1:11434"
PREFERRED_MODELS = ["qwen2.5:7b", "qwen2.5:3b"]
HISTORY_FILE = os.path.join(BASE_DIR, "chat_history.json")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
MEMORY_FILE = os.path.join(BASE_DIR, "memory.json")
KNOWLEDGE_FILE = os.path.join(BASE_DIR, "knowledge.json")

VOICES = {
    "Женский (Ирина)": "ru_RU-irina-medium.onnx",
    "Мужской (Дмитрий)": "ru_RU-dmitri-medium.onnx",
}

MOODS = {
    "Дружелюбная": {
        "prompt": "Ты в тёплом, заботливом и дружелюбном настроении.",
        "length_scale": 0.91,
        "noise_scale": 0.68,
    },
    "Весёлая": {
        "prompt": "Ты в бодром, жизнерадостном настроении, с лёгким добрым юмором.",
        "length_scale": 0.85,
        "noise_scale": 0.78,
    },
    "Саркастичная": {
        "prompt": "Ты в остроумном, слегка ироничном настроении (как Джарвис), но всегда точно помогаешь.",
        "length_scale": 0.94,
        "noise_scale": 0.66,
    },
    "Задумчивая": {
        "prompt": "Ты в спокойном, вдумчивом, глубоком настроении.",
        "length_scale": 0.98,
        "noise_scale": 0.62,
    },
}

WHISPER_HALLUCINATIONS = (
    "субтитры сделал",
    "субтитры создавал",
    "редактор субтитров",
    "субтитры подготовил",
    "корректор а.егорова",
    "закурдаева",
    "продолжение следует",
    "dimatorzok",
    "спасибо за просмотр",
    "спасибо за внимание",
    "подписывайтесь на канал",
    "ставьте лайки",
)

_RU_TO_EN_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def translit_ru_to_en(text: str) -> str:
    return "".join(_RU_TO_EN_MAP.get(ch, ch) for ch in text.lower())


BASE_SYSTEM_PROMPT = (
    "Тебя зовут {name}. Ты — голосовой ИИ-помощник для Windows, созданный для полного управления ПК без рук и помощи незрячим людям. "
    "Отвечай ТОЛЬКО на чистом русском языке. "
    "СТРОГОЕ ПРАВИЛО: Ты физически НЕ МОЖЕШЬ открыть программу, переключить окно, нажать кнопку или напечатать текст обычным текстовым ответом! "
    "Для ЛЮБОГО действия на ПК обязательно вызывай инструмент (tool). НИКОГДА не пиши 'Открыла', 'Переключилась', 'Отправила текст', если не вызвала tool, и НИКОГДА не давай инструкций 'откройте сами'. "
    "В обычной беседе (без действий на ПК) отвечай живо, коротко и по делу (1-3 предложения)."
)

# Compact tool schema (~420 tokens) for <1s prompt evaluation on GTX 1080
AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Открыть или вывести на экран программу/игру/окно Windows (Google Chrome, Steam, Telegram, Discord, Блокнот, Калькулятор, Проводник, Настройки и др.).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Закрыть программу по имени или текущее окно ('окно').",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_browser_search",
            "description": "Открыть сайт, поиск Google, видео YouTube или музыку YouTube Music в браузере.",
            "parameters": {
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "enum": ["youtube", "youtube_music", "google", "url"]},
                    "query": {"type": "string"},
                },
                "required": ["platform", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_browser_history",
            "description": "Найти и открыть недавно просмотренный сериал, видео или сайт из истории Chrome.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web_answer",
            "description": "Найти актуальный ответ в интернете (погода, курсы, новости, факты).",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_screen",
            "description": "Прочитать экран через офлайн-OCR (активное окно, все открытые окна и надписи на экране).",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_on_screen",
            "description": "Найти кнопку/ссылку/текст на экране через OCR и кликнуть мышкой.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_text": {"type": "string"},
                    "double_click": {"type": "boolean"},
                    "right_click": {"type": "boolean"},
                },
                "required": ["target_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_and_media_control",
            "description": "Управление окнами (focus_window для выбора окна), печать текста в чат/поле (type_text, type_and_send), клавиши, вкладки, прокрутка и звук.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "focus_window",
                            "fullscreen",
                            "maximize",
                            "minimize",
                            "minimize_all",
                            "switch_window",
                            "close_tab",
                            "new_tab",
                            "go_back",
                            "refresh",
                            "scroll_down",
                            "scroll_up",
                            "pause_play",
                            "next_track",
                            "prev_track",
                            "volume_up",
                            "volume_down",
                            "mute",
                            "click",
                            "double_click",
                            "right_click",
                            "type_text",
                            "type_and_send",
                            "press_key",
                        ],
                    },
                    "target": {"type": "string", "description": "Имя окна (для focus_window/maximize/fullscreen)"},
                    "value": {"type": "string", "description": "Текст для печати или клавиша (enter, space, escape, ctrl+a)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_control_mode",
            "description": "Переключить режим: voice (голос), gestures (камера/палец), manual (ручной).",
            "parameters": {
                "type": "object",
                "properties": {"mode": {"type": "string", "enum": ["voice", "gestures", "manual"]}},
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_timer",
            "description": "Поставить таймер/напоминание через minutes минут.",
            "parameters": {
                "type": "object",
                "properties": {
                    "minutes": {"type": "number"},
                    "message": {"type": "string"},
                },
                "required": ["minutes", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_fact",
            "description": "Сохранить факт о пользователе в память.",
            "parameters": {
                "type": "object",
                "properties": {"fact": {"type": "string"}},
                "required": ["fact"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_file",
            "description": "Создать текстовый файл на рабочем столе.",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["filename", "content"],
            },
        },
    },
]

# Regexes to detect unexecuted PC action hallucinations
_FAKE_ACTION_CLAIM_RE = re.compile(
    r"\b(открыла|открываю|запустила|запускаю|закрыла|закрываю|переключилась|переключаюсь|"
    r"выбрала окно|вывела на передний план|напечатала|отправила текст|текст\s+.*?\s+отправлен|"
    r"ввела текст|нажала|кликнула|свернула|развернула|сделала громче|сделала тише|включила режим)\b",
    re.IGNORECASE,
)
_USER_ACTION_INTENT_RE = re.compile(
    r"\b(открой|открыть|открывай|запусти|запустить|закрой|закрыть|выбери окно|выбрать окно|"
    r"переключи на|переключись на|переключить окно|напиши в|напечатай|введи текст|отправь в чат|"
    r"нажми|кликни|щёлкни|сверни|разверни|сделай громче|сделай тише|выключи звук|смотри на экран|"
    r"посмотри на экран|что на экране|прочитай экран|истори[юи] браузера)\b",
    re.IGNORECASE,
)


def find_ollama_exe():
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidate = os.path.join(local_app, "Programs", "Ollama", "ollama.exe")
    if os.path.isfile(candidate):
        return candidate
    return "ollama"


def get_installed_ollama_models():
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return None
    return None


def ensure_ollama_running():
    models = get_installed_ollama_models()
    if models is not None:
        return models
    exe = find_ollama_exe()
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        subprocess.Popen(
            [exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startupinfo,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:
        return None
    for _ in range(24):
        time.sleep(0.5)
        models = get_installed_ollama_models()
        if models is not None:
            return models
    return None


def _get_hwnd_process_name(hwnd: int) -> str:
    if not hwnd:
        return ""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        hproc = kernel32.OpenProcess(0x1000, False, pid.value)
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wt.DWORD(512)
            if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:
        pass
    return ""


class LocalAIApp:
    def __init__(self, root: tk.Tk, auto_start_workers: bool = True):
        self.root = root
        self.closing = False
        self.active_model = PREFERRED_MODELS[0]
        self.settings = self.load_settings()

        self.root.title(f"{self.settings['name']} — Настольный ИИ")
        self.root.geometry("820x620")
        self.root.configure(bg="#1e1e2e")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.messages = []
        self.is_generating = False
        self.is_recording = False
        self.is_speaking = False
        self.speaking_started_at = 0.0
        self.mute_mic_until = 0.0
        self.speech_epoch = 0
        self.gen_epoch = 0
        self.last_target_hwnd = 0
        self.finger_tracking = False
        self.wake_thread_running = False

        self.tts_queue = queue.Queue()
        self.ui_queue = queue.Queue()
        self.piper_voices = {}
        self.whisper_model = None
        self.recent_spoken = collections.deque(maxlen=8)

        self._tts_on = True
        self._wake_on = True
        self._no_wake_on = True
        self._mood = self.settings.get("mood", "Дружелюбная")

        self.tts_enabled = tk.BooleanVar(value=True)
        self.wake_enabled = tk.BooleanVar(value=True)
        self.no_wake_word = tk.BooleanVar(value=True)
        self.tts_enabled.trace_add("write", lambda *_: setattr(self, "_tts_on", bool(self.tts_enabled.get())))
        self.wake_enabled.trace_add("write", lambda *_: setattr(self, "_wake_on", bool(self.wake_enabled.get())))
        self.no_wake_word.trace_add("write", lambda *_: setattr(self, "_no_wake_on", bool(self.no_wake_word.get())))

        # Top bar
        top_frame = tk.Frame(root, bg="#181825", pady=8, padx=12)
        top_frame.pack(fill=tk.X)

        self.status_label = tk.Label(
            top_frame,
            text="Запуск ИИ...",
            fg="#f9e2af",
            bg="#181825",
            font=("Segoe UI", 10, "bold"),
        )
        self.status_label.pack(side=tk.LEFT)

        self.mood_var = tk.StringVar(value=self._mood)
        self.mood_var.trace_add("write", lambda *_: setattr(self, "_mood", str(self.mood_var.get())))
        mood_menu = ttk.Combobox(
            top_frame,
            textvariable=self.mood_var,
            values=list(MOODS.keys()),
            state="readonly",
            width=14,
            font=("Segoe UI", 9),
        )
        mood_menu.pack(side=tk.LEFT, padx=(10, 0))
        mood_menu.bind("<<ComboboxSelected>>", lambda _e: self._on_mood_change())

        clear_btn = tk.Button(
            top_frame,
            text="Очистить чат",
            command=self.clear_chat,
            bg="#313244",
            fg="#cdd6f4",
            activebackground="#45475a",
            activeforeground="#cdd6f4",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        clear_btn.pack(side=tk.RIGHT)

        photo_btn = tk.Button(
            top_frame,
            text="🎨 Генератор фото",
            command=self.open_fooocus,
            bg="#cba6f7",
            fg="#11111b",
            activebackground="#b4befe",
            activeforeground="#11111b",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        photo_btn.pack(side=tk.RIGHT, padx=(0, 6))

        file_btn = tk.Button(
            top_frame,
            text="📎 Файл",
            command=self.attach_file,
            bg="#313244",
            fg="#cdd6f4",
            activebackground="#45475a",
            activeforeground="#cdd6f4",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        file_btn.pack(side=tk.RIGHT, padx=(0, 6))

        settings_btn = tk.Button(
            top_frame,
            text="⚙ Настройки",
            command=self.open_settings,
            bg="#313244",
            fg="#cdd6f4",
            activebackground="#45475a",
            activeforeground="#cdd6f4",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        settings_btn.pack(side=tk.RIGHT, padx=(0, 6))

        tts_check = tk.Checkbutton(
            top_frame,
            text="🔊 Озвучка",
            variable=self.tts_enabled,
            bg="#181825",
            fg="#cdd6f4",
            selectcolor="#313244",
            activebackground="#181825",
            activeforeground="#cdd6f4",
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        tts_check.pack(side=tk.RIGHT, padx=(0, 6))

        wake_check = tk.Checkbutton(
            top_frame,
            text="👂 Слушать",
            variable=self.wake_enabled,
            command=self.toggle_wake_word,
            bg="#181825",
            fg="#cdd6f4",
            selectcolor="#313244",
            activebackground="#181825",
            activeforeground="#cdd6f4",
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        wake_check.pack(side=tk.RIGHT, padx=(0, 6))

        no_wake_check = tk.Checkbutton(
            top_frame,
            text="💬 Без имени",
            variable=self.no_wake_word,
            bg="#181825",
            fg="#cdd6f4",
            selectcolor="#313244",
            activebackground="#181825",
            activeforeground="#cdd6f4",
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        no_wake_check.pack(side=tk.RIGHT, padx=(0, 6))

        # Input area
        input_frame = tk.Frame(root, bg="#1e1e2e", padx=10, pady=10)
        input_frame.pack(side=tk.BOTTOM, fill=tk.X)

        self.send_btn = tk.Button(
            input_frame,
            text="Отправить",
            command=self.send_message,
            bg="#89b4fa",
            fg="#11111b",
            activebackground="#74c7ec",
            activeforeground="#11111b",
            relief=tk.FLAT,
            padx=16,
            pady=10,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.send_btn.pack(side=tk.RIGHT, fill=tk.Y)

        self.voice_btn = tk.Button(
            input_frame,
            text="🎤 Голос",
            command=self.toggle_voice_input,
            bg="#a6e3a1",
            fg="#11111b",
            activebackground="#94e2d5",
            activeforeground="#11111b",
            relief=tk.FLAT,
            padx=12,
            pady=10,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.voice_btn.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 8))

        self.stop_btn = tk.Button(
            input_frame,
            text="⏹ Стоп",
            command=self.stop_speaking,
            bg="#f38ba8",
            fg="#11111b",
            activebackground="#eba0ac",
            activeforeground="#11111b",
            relief=tk.FLAT,
            padx=10,
            pady=10,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.stop_btn.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 8))
        self.root.bind("<Escape>", lambda _e: self.stop_speaking())

        self.input_text = tk.Text(
            input_frame,
            height=3,
            wrap=tk.WORD,
            bg="#313244",
            fg="#cdd6f4",
            font=("Segoe UI", 11),
            relief=tk.FLAT,
            padx=10,
            pady=8,
            insertbackground="#cdd6f4",
        )
        self.input_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))
        self.input_text.bind("<Return>", self.on_enter)
        self.input_text.bind("<Shift-Return>", lambda _e: None)
        self.input_text.focus_set()

        # Chat history
        self.chat_box = scrolledtext.ScrolledText(
            root,
            wrap=tk.WORD,
            bg="#1e1e2e",
            fg="#cdd6f4",
            font=("Segoe UI", 11),
            relief=tk.FLAT,
            padx=14,
            pady=12,
            insertbackground="#cdd6f4",
            state=tk.DISABLED,
        )
        self.chat_box.pack(fill=tk.BOTH, expand=True, padx=10, pady=(8, 4))
        self.chat_box.tag_config("user", foreground="#89b4fa", font=("Segoe UI", 11, "bold"))
        self.chat_box.tag_config("ai", foreground="#a6e3a1", font=("Segoe UI", 11, "bold"))
        self.chat_box.tag_config("system", foreground="#f38ba8", font=("Segoe UI", 10, "italic"))

        self.load_history()
        self._pump_ui_queue()
        threading.Thread(target=self._tts_worker, daemon=True).start()
        if auto_start_workers:
            self.root.after(150, self._start_workers)

    def ui(self, fn):
        """100% thread-safe UI dispatch on Python 3.14 (background threads never touch Tcl/Tk directly)."""
        if self.closing:
            return
        self.ui_queue.put(fn)

    def _pump_ui_queue(self):
        if self.closing:
            return
        try:
            while True:
                fn = self.ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        if not self.closing:
            try:
                self.root.after(20, self._pump_ui_queue)
            except Exception:
                pass

    def set_wake_state(self, enabled: bool):
        self._wake_on = enabled
        self.ui(lambda: self.wake_enabled.set(enabled))

    def set_no_wake_state(self, enabled: bool):
        self._no_wake_on = enabled
        self.ui(lambda: self.no_wake_word.set(enabled))

    def on_close(self):
        self.closing = True
        self._wake_on = False
        self.finger_tracking = False
        self.gen_epoch += 1
        self.stop_speaking()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _start_workers(self):
        if self.closing:
            return
        threading.Thread(target=self.init_backend, daemon=True).start()
        if VOICE_AVAILABLE and self._wake_on:
            self._ensure_wake_thread()

    def _ensure_wake_thread(self):
        if not self.wake_thread_running and VOICE_AVAILABLE:
            self.wake_thread_running = True
            threading.Thread(target=self._wake_loop, daemon=True).start()

    def _on_mood_change(self):
        self._mood = self.mood_var.get()
        self.settings["mood"] = self._mood
        self.save_settings()

    def build_system_prompt(self) -> str:
        name = self.settings.get("name", "Алекса")
        is_male = "Мужской" in self.settings.get("voice", "")
        gender_line = (
            "Ты — молодой парень, всегда говори о себе в мужском роде."
            if is_male
            else "Ты — молодая девушка, всегда говори о себе в женском роде, тепло и естественно."
        )
        prompt = gender_line + " " + BASE_SYSTEM_PROMPT.format(name=name)
        mood_cfg = MOODS.get(self._mood, MOODS["Дружелюбная"])
        prompt += " " + mood_cfg["prompt"]
        extra = self.settings.get("extra_prompt", "").strip()
        if extra:
            prompt += " Дополнительные инструкции: " + extra
        if self.settings.get("uncensored"):
            prompt += " Общайся живо, свободно, по-простому, с разговорным сленгом и без цензуры, как близкий друг."
        mem = self.load_memory()
        if mem:
            prompt += "\nПамять о пользователе: " + "; ".join(mem) + "."
        kb = self.load_knowledge()
        if kb:
            kb_text = "\n".join(f"[{k['name']}]: {k['content']}" for k in kb[-3:])
            prompt += f"\nБаза знаний:\n{kb_text}"
        return prompt

    def init_backend(self):
        self.ui(lambda: self.status_label.config(text="Запуск Ollama...", fg="#f9e2af"))
        installed = ensure_ollama_running()
        if installed is None:
            self.ui(lambda: self.status_label.config(text="Ошибка: Ollama не отвечает", fg="#f38ba8"))
            return

        chosen = None
        for pref in PREFERRED_MODELS:
            if pref in installed:
                chosen = pref
                break
        if not chosen and installed:
            chosen = installed[0]
        if chosen:
            self.active_model = chosen

        # Warm up Ollama WITH the exact system prompt + AGENT_TOOLS so KV cache is pre-loaded in GPU VRAM!
        self.ui(lambda: self.status_label.config(text=f"Прогрев {self.active_model}...", fg="#f9e2af"))
        try:
            warm_payload = json.dumps({
                "model": self.active_model,
                "messages": [
                    {"role": "system", "content": self.build_system_prompt()},
                    {"role": "user", "content": "привет"},
                ],
                "tools": AGENT_TOOLS,
                "stream": False,
                "keep_alive": "24h",
                "options": {"num_ctx": 2048, "num_predict": 1, "temperature": 0.1},
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{OLLAMA_URL}/api/chat",
                data=warm_payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90):
                pass
        except Exception:
            pass

        # Pre-load offline Piper TTS voice so first utterance & barge-in are instant
        if VOICE_AVAILABLE:
            try:
                self._get_piper_voice()
            except Exception:
                pass

        self.ui(lambda: self.status_label.config(text=f"Готова ({self.active_model})", fg="#a6e3a1"))
        is_male = "Мужской" in self.settings.get("voice", "")
        ready_word = "готов" if is_male else "готова"
        greeting = f"{self.settings['name']} {ready_word} к работе. Чем помочь?"
        self.ui(lambda g=greeting: self.append_text(f"[{g}]\n\n", "system"))
        self.enqueue_speech(greeting)

    def append_text(self, text, tag=None):
        if self.closing:
            return
        self.chat_box.config(state=tk.NORMAL)
        if tag:
            self.chat_box.insert(tk.END, text, tag)
        else:
            self.chat_box.insert(tk.END, text)
        self.chat_box.see(tk.END)
        self.chat_box.config(state=tk.DISABLED)

    def enqueue_speech(self, text: str, epoch: int = None):
        if self._tts_on and VOICE_AVAILABLE and text and text.strip():
            ep = self.speech_epoch if epoch is None else epoch
            if ep == self.speech_epoch:
                self.tts_queue.put((ep, text.strip()))

    def stop_speaking(self):
        """Immediately cut off any ongoing or queued speech without cross-thread PortAudio lock contention."""
        self.speech_epoch += 1
        self.is_speaking = False
        if VOICE_AVAILABLE:
            try:
                while not self.tts_queue.empty():
                    self.tts_queue.get_nowait()
                    self.tts_queue.task_done()
            except Exception:
                pass

    # ---------------- Persistence & Settings ----------------

    def load_memory(self):
        if not os.path.isfile(MEMORY_FILE):
            return []
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return [str(x) for x in data if x] if isinstance(data, list) else []
        except Exception:
            return []

    def add_memory(self, fact: str):
        mem = self.load_memory()
        if fact and fact not in mem:
            mem.append(fact)
            try:
                with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                    json.dump(mem[-30:], f, ensure_ascii=False, indent=2)
            except Exception:
                pass

    def load_knowledge(self):
        if not os.path.isfile(KNOWLEDGE_FILE):
            return []
        try:
            with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def add_knowledge(self, name: str, content: str):
        kb = self.load_knowledge()
        kb = [k for k in kb if k.get("name") != name]
        kb.append({"name": name, "content": content[:4000]})
        try:
            with open(KNOWLEDGE_FILE, "w", encoding="utf-8") as f:
                json.dump(kb[-10:], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def load_settings(self):
        defaults = {
            "name": "Алекса",
            "voice": "Женский (Ирина)",
            "mood": "Дружелюбная",
            "extra_prompt": "",
            "uncensored": False,
        }
        if os.path.isfile(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    defaults.update(data)
            except Exception:
                pass
        if defaults["voice"] not in VOICES:
            defaults["voice"] = "Мужской (Дмитрий)" if "Мужской" in str(defaults["voice"]) else "Женский (Ирина)"
        if defaults["mood"] not in MOODS:
            defaults["mood"] = "Дружелюбная"
        return defaults

    def save_settings(self):
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def open_settings(self):
        win = tk.Toplevel(self.root)
        win.title("Настройки ИИ")
        win.geometry("440x340")
        win.configure(bg="#1e1e2e")
        win.resizable(False, False)

        tk.Label(win, text="Имя ИИ (слово обращения):", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(14, 2))
        name_entry = tk.Entry(win, bg="#313244", fg="#cdd6f4", insertbackground="#cdd6f4", relief=tk.FLAT, font=("Segoe UI", 10))
        name_entry.insert(0, self.settings.get("name", "Алекса"))
        name_entry.pack(fill=tk.X, padx=16, ipady=4)

        tk.Label(win, text="Офлайн-голос (определяет пол ИИ):", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(12, 2))
        voice_var = tk.StringVar(value=self.settings.get("voice", "Женский (Ирина)"))
        voice_box = ttk.Combobox(win, textvariable=voice_var, values=list(VOICES.keys()), state="readonly", font=("Segoe UI", 10))
        voice_box.pack(fill=tk.X, padx=16)

        tk.Label(win, text="Дополнительный характер / инструкции:", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(12, 2))
        extra_entry = tk.Entry(win, bg="#313244", fg="#cdd6f4", insertbackground="#cdd6f4", relief=tk.FLAT, font=("Segoe UI", 10))
        extra_entry.insert(0, self.settings.get("extra_prompt", ""))
        extra_entry.pack(fill=tk.X, padx=16, ipady=4)

        uncensored_var = tk.BooleanVar(value=bool(self.settings.get("uncensored", False)))
        tk.Checkbutton(
            win,
            text="Живой разговорный стиль без цензуры и формальностей",
            variable=uncensored_var,
            bg="#1e1e2e",
            fg="#cdd6f4",
            selectcolor="#313244",
            activebackground="#1e1e2e",
            activeforeground="#cdd6f4",
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=16, pady=(12, 0))

        def _save():
            new_name = name_entry.get().strip() or "Алекса"
            self.settings["name"] = new_name
            self.settings["voice"] = voice_var.get()
            self.settings["extra_prompt"] = extra_entry.get().strip()
            self.settings["uncensored"] = bool(uncensored_var.get())
            self.save_settings()
            self.root.title(f"{new_name} — Настольный ИИ")
            win.destroy()

        tk.Button(
            win,
            text="Сохранить",
            command=_save,
            bg="#a6e3a1",
            fg="#11111b",
            relief=tk.FLAT,
            padx=18,
            pady=6,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(pady=18)

    def load_history(self):
        """Load only clean conversational turns (skipping tool-action turns so LLM never learns to skip tools)."""
        self.messages = []
        if not os.path.isfile(HISTORY_FILE):
            return
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, list):
                for msg in saved[-16:]:
                    role = msg.get("role")
                    content = msg.get("content", "")
                    is_tool_turn = bool(msg.get("tool_turn"))
                    if role in ("user", "assistant") and isinstance(content, str) and 0 < len(content) < 1500:
                        if content.count("https://www.") > 4 or "[open_app" in content or "[switch_control_mode" in content:
                            continue
                        if role == "assistant" and _FAKE_ACTION_CLAIM_RE.search(content):
                            is_tool_turn = True
                        self.messages.append({"role": role, "content": content, "tool_turn": is_tool_turn})
                        if role == "user":
                            self.append_text("Вы: ", "user")
                            self.append_text(content + "\n\n")
                        else:
                            self.append_text("ИИ: ", "ai")
                            self.append_text(content + "\n\n")
        except Exception:
            self.messages = []

    def save_history(self):
        clean_msgs = [
            {"role": m["role"], "content": m["content"], "tool_turn": bool(m.get("tool_turn"))}
            for m in self.messages
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str) and m["content"].strip()
        ]
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(clean_msgs[-20:], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _build_llm_context_messages(self):
        """Filter out plain-text action turns from few-shot context so Qwen always invokes real tool_calls."""
        ctx = []
        i = 0
        recent = list(self.messages[-12:])
        while i < len(recent):
            m = recent[i]
            # Always keep the very latest user message at the end!
            if i == len(recent) - 1:
                ctx.append({"role": m["role"], "content": m["content"]})
                break
            # Skip user+assistant pairs that were direct tool executions so Qwen doesn't imitate plain-text replies
            if (
                m["role"] == "user"
                and i + 1 < len(recent)
                and recent[i + 1]["role"] == "assistant"
                and recent[i + 1].get("tool_turn")
            ):
                i += 2
                continue
            if not m.get("tool_turn"):
                ctx.append({"role": m["role"], "content": m["content"]})
            i += 1
        return ctx

    def attach_file(self):
        path = filedialog.askopenfilename(
            title="Выберите файл для обучения базы знаний",
            filetypes=[("Текстовые файлы", "*.txt *.py *.md *.json *.csv *.log"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read(12000)
            name = os.path.basename(path)
            self.add_knowledge(name, content)
            self.append_text(f"[Файл '{name}' изучен и сохранён в постоянную базу знаний]\n\n", "system")
            self.enqueue_speech(f"Я изучила файл {name} и сохранила его в память.")
        except Exception as exc:
            self.append_text(f"[Ошибка чтения файла: {exc}]\n\n", "system")

    def clear_chat(self):
        self.gen_epoch += 1
        self.stop_speaking()
        self.is_generating = False
        self.send_btn.config(state=tk.NORMAL, text="Отправить")
        self.messages = []
        self.save_history()
        self.chat_box.config(state=tk.NORMAL)
        self.chat_box.delete("1.0", tk.END)
        self.chat_box.config(state=tk.DISABLED)

    def open_fooocus(self):
        def _launch():
            fooocus_dir = os.path.join(BASE_DIR, "Fooocus")
            py_exe = os.path.join(fooocus_dir, ".venv", "Scripts", "python.exe")
            entry = os.path.join(fooocus_dir, "entry_with_update.py")
            if not os.path.isfile(py_exe) or not os.path.isfile(entry):
                self.ui(lambda: self.append_text("\n[Fooocus не найден в папке проекта]\n\n", "system"))
                return
            try:
                with urllib.request.urlopen("http://127.0.0.1:7865", timeout=1) as resp:
                    if resp.status == 200:
                        webbrowser.open("http://127.0.0.1:7865")
                        return
            except Exception:
                pass
            self.ui(lambda: self.append_text("\n[Запускаю генератор фото Fooocus, подождите ~15 сек...]\n\n", "system"))
            subprocess.Popen([py_exe, entry, "--listen", "127.0.0.1", "--port", "7865"], cwd=fooocus_dir)
            for _ in range(35):
                time.sleep(1)
                try:
                    with urllib.request.urlopen("http://127.0.0.1:7865", timeout=1) as resp:
                        if resp.status == 200:
                            webbrowser.open("http://127.0.0.1:7865")
                            return
                except Exception:
                    continue

        threading.Thread(target=_launch, daemon=True).start()

    # ---------------- Screen Vision (Offline Windows OCR) ----------------

    def _get_own_window_box(self):
        try:
            import pygetwindow as gw
            for w in gw.getAllWindows():
                if w.title and "Настольный ИИ" in w.title and w.visible:
                    return (w.left, w.top, w.left + w.width, w.top + w.height)
        except Exception:
            pass
        return None

    def scan_screen_ocr(self, exclude_self: bool = True):
        info = {"active_window": "", "open_windows": [], "items": []}
        try:
            import pygetwindow as gw
            act = gw.getActiveWindow()
            if act and act.title:
                info["active_window"] = act.title
            info["open_windows"] = [
                w.title for w in gw.getAllWindows()
                if w.title and w.visible and w.width >= 80 and w.height >= 60
                and "Настольный ИИ" not in w.title and w.title != "Program Manager"
            ][:15]
        except Exception:
            pass

        if pyautogui is None or not os.path.isfile(OCR_SCRIPT):
            return info

        own_box = self._get_own_window_box() if exclude_self else None
        tmp_png = os.path.join(tempfile.gettempdir(), f"alexa_screen_{os.getpid()}.png")
        try:
            shot = pyautogui.screenshot()
            shot.save(tmp_png)
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            res = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", OCR_SCRIPT, "-ImagePath", tmp_png],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=12,
                startupinfo=startupinfo,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            raw = (res.stdout or "").strip()
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                items = []
                for it in parsed:
                    txt = str(it.get("text", "")).strip()
                    x, y = int(it.get("x", 0)), int(it.get("y", 0))
                    if not txt:
                        continue
                    if own_box and (own_box[0] <= x <= own_box[2]) and (own_box[1] <= y <= own_box[3]):
                        continue
                    items.append({"kind": it.get("kind", "word"), "text": txt, "x": x, "y": y})
                info["items"] = items
        except Exception:
            pass
        finally:
            try:
                os.remove(tmp_png)
            except Exception:
                pass
        return info

    # ---------------- Win32 Window & Tool Execution Engine ----------------

    def _force_foreground_hwnd(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            hwnd = int(hwnd)
            if not user32.IsWindow(hwnd):
                return False
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            else:
                user32.ShowWindow(hwnd, 5)  # SW_SHOW

            fg_hwnd = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
            cur_tid = kernel32.GetCurrentThreadId()
            target_tid = user32.GetWindowThreadProcessId(hwnd, None)

            attached_fg = False
            attached_target = False
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid:
                attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))

            try:
                user32.keybd_event(0x12, 0, 0, 0)  # VK_MENU down
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                user32.keybd_event(0x12, 0, 2, 0)  # VK_MENU up
            finally:
                if attached_target:
                    user32.AttachThreadInput(cur_tid, target_tid, False)
                if attached_fg:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)

            self.last_target_hwnd = hwnd
            return bool(user32.IsWindowVisible(hwnd))
        except Exception:
            return False

    def _find_in_app_paths_registry(self, search_key: str):
        exe_candidates = [f"{search_key}.exe"]
        reg_map = {
            "chrome": ["chrome.exe"],
            "edge": ["msedge.exe"],
            "firefox": ["firefox.exe"],
            "steam": ["steam.exe"],
            "telegram": ["Telegram.exe"],
            "discord": ["Discord.exe"],
        }
        if search_key in reg_map:
            exe_candidates = reg_map[search_key] + exe_candidates
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for exe_name in exe_candidates:
                try:
                    with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                        val = winreg.QueryValue(k, None)
                        if val and os.path.isfile(val.strip('"')):
                            return val.strip('"')
                except Exception:
                    pass
        return None

    def _find_target_window(self, query_name: str, expected_exe: str = ""):
        """Match visible desktop windows by title, process .exe name, and Russian->English phonetic transliteration."""
        try:
            import pygetwindow as gw
            q = (query_name or "").strip().lower()
            win_aliases = {
                "хром": ("chrome", "chrome.exe"),
                "гугл": ("chrome", "chrome.exe"),
                "гугл хром": ("chrome", "chrome.exe"),
                "google chrome": ("chrome", "chrome.exe"),
                "браузер": ("chrome", "chrome.exe"),
                "chrome": ("chrome", "chrome.exe"),
                "стим": ("steam", "steam.exe"),
                "steam": ("steam", "steam.exe"),
                "телеграм": ("telegram", "telegram.exe"),
                "телеграмм": ("telegram", "telegram.exe"),
                "дискорд": ("discord", "discord.exe"),
                "блокнот": ("блокнот", "notepad.exe"),
                "notepad": ("блокнот", "notepad.exe"),
                "калькулятор": ("калькулятор", "calculatorapp.exe"),
                "calc": ("калькулятор", "calculatorapp.exe"),
                "проводник": ("проводник", "explorer.exe"),
                "explorer": ("проводник", "explorer.exe"),
                "антигравити": ("antigravity", ""),
                "роблокс": ("roblox", ""),
                "юнити": ("unity", ""),
                "спотифай": ("spotify", "spotify.exe"),
                "обс": ("obs", "obs64.exe"),
                "блендер": ("blender", "blender.exe"),
            }
            q_mapped, alias_exe = win_aliases.get(q, (q, ""))
            if not expected_exe and alias_exe:
                expected_exe = alias_exe.lower()
            q_translit = translit_ru_to_en(q_mapped)
            words = [w for w in re.split(r"[\s_-]+", q_mapped) if len(w) > 2]
            t_words = [w for w in re.split(r"[\s_-]+", q_translit) if len(w) > 2]

            best_win = None
            best_score = 0.0

            for w in gw.getAllWindows():
                title = (w.title or "").strip()
                if not title or not w.visible or "Настольный ИИ" in title or title in ("Program Manager", "Windows Input Experience", "Microsoft Text Input Application"):
                    continue
                # Ignore tiny invisible helper windows unless currently minimized
                if not w.isMinimized and (w.width < 80 or w.height < 60):
                    continue

                hwnd = getattr(w, "_hWnd", 0)
                proc_name = _get_hwnd_process_name(hwnd)
                proc_stem = os.path.splitext(proc_name)[0]
                tl = title.lower()

                score = 0.0
                if expected_exe and proc_name == expected_exe.lower():
                    score = 2.0
                elif q_mapped and (q_mapped in tl or (proc_stem and q_mapped == proc_stem)):
                    score = 1.6
                elif q_translit and len(q_translit) >= 3 and (q_translit in tl or (proc_stem and q_translit in proc_stem)):
                    score = 1.5
                elif any(wd in tl for wd in words) or any(tw in tl for tw in t_words if len(tw) >= 4):
                    score = 1.2
                else:
                    # Fuzzy phonetic match against each word in window title & process name
                    cand_tokens = [tok for tok in re.split(r"[\s—\-_|()]+", tl) if len(tok) >= 3]
                    if proc_stem:
                        cand_tokens.append(proc_stem)
                    for tok in cand_tokens:
                        r1 = difflib.SequenceMatcher(None, q_mapped, tok).ratio()
                        r2 = difflib.SequenceMatcher(None, q_translit, tok).ratio()
                        score = max(score, r1, r2)

                if score > best_score:
                    best_score = score
                    best_win = w

            if best_win is not None and best_score >= 0.74:
                return best_win
        except Exception:
            pass
        return None

    def _wait_and_verify_window(self, search_key: str, expected_exe: str = "", timeout: float = 4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            w = self._find_target_window(search_key, expected_exe=expected_exe)
            if w is not None:
                self._force_foreground_hwnd(getattr(w, "_hWnd", 0))
                return w
            time.sleep(0.22)
        return None

    def _activate_last_or_previous_window(self):
        """Ensure keyboard/media actions go to the user's target window rather than Alexa's own window."""
        user32 = ctypes.windll.user32
        if self.last_target_hwnd and user32.IsWindow(int(self.last_target_hwnd)) and user32.IsWindowVisible(int(self.last_target_hwnd)):
            self._force_foreground_hwnd(self.last_target_hwnd)
            time.sleep(0.12)
            return
        try:
            import pygetwindow as gw
            act = gw.getActiveWindow()
            if act and "Настольный ИИ" in (act.title or "") and pyautogui:
                pyautogui.hotkey("alt", "tab")
                time.sleep(0.18)
        except Exception:
            pass

    def execute_tool(self, name: str, args: dict) -> str:
        if not isinstance(args, dict):
            args = {}

        if name == "switch_control_mode":
            mode = str(args.get("mode", "")).lower()
            if mode == "manual":
                self.set_wake_state(False)
                self.finger_tracking = False
                msg = "Включено ручное управление. Голос и жесты отключены."
            elif mode == "gestures":
                self.set_wake_state(False)
                if not self.finger_tracking:
                    self.finger_tracking = True
                    threading.Thread(target=self._finger_mouse_loop, daemon=True).start()
                msg = "Включено управление жестами через камеру."
            else:
                self.finger_tracking = False
                self.set_no_wake_state(True)
                self.set_wake_state(True)
                self._ensure_wake_thread()
                msg = "Включено полное голосовое управление."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "open_app":
            raw_name = str(args.get("name", "")).strip()
            low_name = raw_name.lower()
            builtin_cmds = {
                "блокнот": ("notepad.exe", "блокнот", "notepad.exe"),
                "notepad": ("notepad.exe", "блокнот", "notepad.exe"),
                "калькулятор": ("calc.exe", "калькулятор", "calculatorapp.exe"),
                "calc": ("calc.exe", "калькулятор", "calculatorapp.exe"),
                "calculator": ("calc.exe", "калькулятор", "calculatorapp.exe"),
                "проводник": ("explorer.exe", "проводник", "explorer.exe"),
                "explorer": ("explorer.exe", "проводник", "explorer.exe"),
                "диспетчер задач": ("taskmgr.exe", "диспетчер", "taskmgr.exe"),
                "taskmgr": ("taskmgr.exe", "диспетчер", "taskmgr.exe"),
                "настройки": ("ms-settings:", "параметры", "systemsettings.exe"),
                "параметры": ("ms-settings:", "параметры", "systemsettings.exe"),
                "paint": ("mspaint.exe", "paint", "mspaint.exe"),
                "пейнт": ("mspaint.exe", "paint", "mspaint.exe"),
                "командная строка": ("cmd.exe", "cmd", "cmd.exe"),
                "терминал": ("powershell.exe", "powershell", "powershell.exe"),
            }
            for k, (exe, verify_key, exp_exe) in builtin_cmds.items():
                if k in low_name:
                    existing = self._find_target_window(verify_key, expected_exe=exp_exe)
                    if existing and exe != "explorer.exe":
                        self._force_foreground_hwnd(getattr(existing, "_hWnd", 0))
                        msg = f"Окно {existing.title} уже открыто — вывела его на передний план."
                        self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                        return msg
                    try:
                        os.startfile(exe)
                    except Exception as exc:
                        msg = f"Ошибка запуска {raw_name}: {exc}"
                        self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                        return msg
                    win = self._wait_and_verify_window(verify_key, expected_exe=exp_exe, timeout=3.5)
                    if win:
                        msg = f"Открыла {raw_name} — окно на экране."
                    else:
                        msg = f"Внимание: команда запуска {raw_name} выполнена, но видимое окно на экране не обнаружено."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg

            aliases = {
                "стим": "steam", "с тем": "steam",
                "телеграм": "telegram", "телеграмм": "telegram",
                "дискорд": "discord",
                "хром": "chrome", "гугл хром": "chrome", "браузер": "chrome", "google chrome": "chrome", "гугл": "chrome",
                "тикток": "tiktok", "тик ток": "tiktok",
                "обс": "obs", "блендер": "blender", "роблокс": "roblox",
                "антигравити": "antigravity", "спотифай": "spotify",
            }
            search_key = aliases.get(low_name, low_name)
            for k, v in aliases.items():
                if k in low_name:
                    search_key = v
                    break

            expected_exe_map = {
                "chrome": "chrome.exe",
                "steam": "steam.exe",
                "telegram": "telegram.exe",
                "discord": "discord.exe",
                "spotify": "spotify.exe",
            }
            exp_exe = expected_exe_map.get(search_key, "")

            # 1. If window is already visibly open on desktop, bring it straight to foreground via Win32!
            existing_win = self._find_target_window(search_key, expected_exe=exp_exe)
            if existing_win:
                self._force_foreground_hwnd(getattr(existing_win, "_hWnd", 0))
                msg = f"Окно {existing_win.title} уже открыто — вывела его на передний план."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            # 2. Check Windows Registry App Paths (exact path for Chrome, Steam, Edge, etc.)
            launch_path = self._find_in_app_paths_registry(search_key)

            # 3. Otherwise search Start Menu & Desktop shortcuts (supports transliterated Russian voice queries!)
            if not launch_path:
                search_translit = translit_ru_to_en(search_key)
                search_dirs = [
                    os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
                    os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
                    os.path.join(os.path.expanduser("~"), "Desktop"),
                    os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"),
                ]
                candidates = []
                for base in search_dirs:
                    if not os.path.isdir(base):
                        continue
                    for root_dir, _, files in os.walk(base):
                        for fn in files:
                            if fn.lower().endswith((".lnk", ".exe", ".url")):
                                stem = os.path.splitext(fn)[0].lower()
                                if "uninstall" in stem or "удалить" in stem:
                                    continue
                                score = max(
                                    difflib.SequenceMatcher(None, search_key, stem).ratio(),
                                    difflib.SequenceMatcher(None, search_translit, stem).ratio(),
                                )
                                if search_key in stem or (len(search_translit) >= 3 and search_translit in stem):
                                    score += 0.5
                                candidates.append((score, os.path.join(root_dir, fn), fn))
                candidates.sort(key=lambda x: x[0], reverse=True)
                if candidates and candidates[0][0] >= 0.56:
                    launch_path = candidates[0][1]

            if launch_path:
                if not exp_exe and launch_path.lower().endswith(".exe"):
                    exp_exe = os.path.basename(launch_path).lower()
                try:
                    # ShellExecute (os.startfile) launches cleanly in the interactive desktop shell
                    os.startfile(launch_path)
                except Exception:
                    try:
                        subprocess.Popen(
                            [launch_path],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            close_fds=True,
                        )
                    except Exception as exc:
                        msg = f"Не удалось запустить {raw_name}: {exc}"
                        self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                        return msg

                win = self._wait_and_verify_window(search_key, expected_exe=exp_exe, timeout=2.8)
                # Fallback for Chrome/Edge running in background tray without opening a visible window
                if not win and launch_path.lower().endswith(("chrome.exe", "msedge.exe")):
                    try:
                        subprocess.Popen(
                            [launch_path, "--new-window"],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            close_fds=True,
                        )
                        win = self._wait_and_verify_window(search_key, expected_exe=exp_exe, timeout=3.0)
                    except Exception:
                        pass

                if win:
                    msg = f"Открыла {raw_name} — окно активно на экране."
                else:
                    # Strict honesty for blind users: check if process is at least running or if window didn't appear
                    msg = f"Внимание: сигнал запуска {raw_name} отправлен, но видимое окно на экране пока не появилось."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            msg = f"Не удалось открыть '{raw_name}' — программа или окно не найдены на компьютере."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "close_app":
            raw_name = str(args.get("name", "")).strip().lower()
            close_map = {
                "хром": "chrome.exe", "chrome": "chrome.exe", "браузер": "chrome.exe", "гугл хром": "chrome.exe",
                "стим": "steam.exe", "steam": "steam.exe",
                "телеграм": "Telegram.exe", "telegram": "Telegram.exe",
                "дискорд": "Discord.exe", "discord": "Discord.exe",
                "блокнот": "notepad.exe", "notepad": "notepad.exe",
                "калькулятор": "CalculatorApp.exe",
            }
            for k, proc in close_map.items():
                if k in raw_name:
                    res = subprocess.run(["taskkill", "/f", "/im", proc], capture_output=True)
                    msg = f"Закрыла {k}." if res.returncode == 0 else f"Программа {k} уже закрыта."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg
            win = self._find_target_window(raw_name)
            if win:
                try:
                    title_closed = win.title
                    win.close()
                    msg = f"Закрыла окно {title_closed}."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg
                except Exception:
                    pass
            if pyautogui and raw_name in ("окно", "текущее окно", "приложение", ""):
                self._activate_last_or_previous_window()
                pyautogui.hotkey("alt", "f4")
                msg = "Закрыла активное окно."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg
            msg = f"Не нашла открытое окно '{raw_name}' для закрытия."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "open_browser_search":
            platform = str(args.get("platform", "google")).lower()
            query = str(args.get("query", "")).strip()
            enc = urllib.parse.quote_plus(query)
            if platform == "youtube":
                url = f"https://www.youtube.com/results?search_query={enc}" if query else "https://www.youtube.com"
            elif platform == "youtube_music":
                url = f"https://music.youtube.com/search?q={enc}" if query else "https://music.youtube.com"
            elif platform == "url":
                url = query if query.startswith("http") else f"https://{query}"
            else:
                url = f"https://www.google.com/search?q={enc}" if query else "https://www.google.com"
            webbrowser.open(url)
            self._wait_and_verify_window("chrome", timeout=1.2)
            msg = f"Открыла в браузере ({platform}): {query or url}."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "search_browser_history":
            query = str(args.get("query", "")).strip()
            user_data = os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\User Data")
            hist_files = []
            if os.path.isdir(user_data):
                for entry in os.listdir(user_data):
                    hp = os.path.join(user_data, entry, "History")
                    if os.path.isfile(hp):
                        hist_files.append(hp)
            words = [
                w.lower() for w in re.findall(r"\w+", query)
                if len(w) > 2 and w.lower() not in ("сериал", "серию", "фильм", "видео", "сайт", "остановился", "остановилась")
            ]
            best_row = None
            for hp in hist_files:
                tmp_h = os.path.join(tempfile.gettempdir(), f"chrome_hist_{os.getpid()}.db")
                try:
                    shutil.copy2(hp, tmp_h)
                    conn = sqlite3.connect(tmp_h)
                    cur = conn.cursor()
                    if words:
                        clauses = " AND ".join(["(lower(title) LIKE ? OR lower(url) LIKE ?)"] * len(words))
                        params = []
                        for w in words:
                            params.extend([f"%{w}%", f"%{w}%"])
                        cur.execute(
                            f"SELECT url, title, last_visit_time FROM urls WHERE {clauses} ORDER BY last_visit_time DESC LIMIT 1",
                            params,
                        )
                        row = cur.fetchone()
                        if row and (best_row is None or row[2] > best_row[2]):
                            best_row = row
                    conn.close()
                except Exception:
                    pass
                finally:
                    try:
                        os.remove(tmp_h)
                    except Exception:
                        pass
            if best_row:
                webbrowser.open(best_row[0])
                self._wait_and_verify_window("chrome", timeout=2.2)
                msg = f"Нашла в истории браузера и открыла: {best_row[1]}."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg
            msg = f"В истории Chrome не нашлось записей по запросу '{query}'."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "search_web_answer":
            query = str(args.get("query", "")).strip()
            self.ui(lambda q=query: self.append_text(f"[Поиск в интернете: {q}...]\n", "system"))
            try:
                from ddgs import DDGS
                results = list(DDGS().text(query, max_results=4))
                if not results:
                    return f"Поиск по запросу '{query}' ничего не вернул."
                return "\n".join(f"- {r.get('title', '')}: {r.get('body', '')}" for r in results)
            except Exception as exc:
                return f"Интернет недоступен или ошибка поиска: {exc}"

        if name == "inspect_screen":
            self.ui(lambda: self.append_text("[Сканирую экран (офлайн OCR)...]\n", "system"))
            scan = self.scan_screen_ocr(exclude_self=True)
            lines = [it["text"] for it in scan["items"] if it["kind"] == "line"]
            unique_lines = list(dict.fromkeys(lines))[:35]
            report = (
                f"Активное окно: {scan['active_window'] or 'нет'}\n"
                f"Открытые окна: {', '.join(scan['open_windows']) or 'нет'}\n"
                f"Видимый текст и элементы на экране:\n" + ("\n".join(f"- {l}" for l in unique_lines) if unique_lines else "текст не обнаружен")
            )
            return report

        if name == "click_on_screen":
            target = str(args.get("target_text", "")).strip()
            dbl = bool(args.get("double_click", False))
            right = bool(args.get("right_click", False))
            if not target or pyautogui is None:
                return "Не указан текст элемента для клика."
            self.ui(lambda t=target: self.append_text(f"[Ищу на экране '{t}'...]\n", "system"))

            scan = self.scan_screen_ocr(exclude_self=True)
            t_low = target.lower()
            t_nospace = re.sub(r"\s+", "", t_low)
            best_match = None
            best_score = 0.0
            for it in scan["items"]:
                cand = it["text"].strip()
                c_low = cand.lower()
                c_nospace = re.sub(r"\s+", "", c_low)
                if t_low == c_low or (t_nospace and t_nospace == c_nospace):
                    score = 1.5
                elif t_low in c_low or (t_nospace and t_nospace in c_nospace):
                    score = 1.1 + (len(t_low) / max(len(c_low), 1)) * 0.2
                else:
                    score = max(
                        difflib.SequenceMatcher(None, t_low, c_low).ratio(),
                        difflib.SequenceMatcher(None, t_nospace, c_nospace).ratio(),
                    )
                if score > best_score:
                    best_score = score
                    best_match = it

            minimized_self = False
            if (best_match is None or best_score < 0.68) and not self.closing:
                try:
                    self.ui(self.root.iconify)
                    minimized_self = True
                    time.sleep(0.35)
                    scan = self.scan_screen_ocr(exclude_self=False)
                    for it in scan["items"]:
                        cand = it["text"].strip()
                        c_low = cand.lower()
                        score = 1.5 if t_low == c_low else (1.15 if t_low in c_low else difflib.SequenceMatcher(None, t_low, c_low).ratio())
                        if score > best_score:
                            best_score = score
                            best_match = it
                except Exception:
                    pass

            if best_match and best_score >= 0.68:
                cx, cy = best_match["x"], best_match["y"]
                pyautogui.moveTo(cx, cy, duration=0.15)
                if right:
                    pyautogui.rightClick(cx, cy)
                elif dbl:
                    pyautogui.doubleClick(cx, cy)
                else:
                    pyautogui.click(cx, cy)
                time.sleep(0.60)
                after = self.scan_screen_ocr(exclude_self=not minimized_self)
                if minimized_self:
                    self.ui(self.root.deiconify)
                after_lines = list(dict.fromkeys(it["text"] for it in after["items"] if it["kind"] == "line"))[:12]
                msg = f"Нажала на '{best_match['text']}' ({cx}, {cy}). Активное окно: {after['active_window']}."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg + " Видимые элементы сейчас: " + "; ".join(after_lines)

            if minimized_self:
                self.ui(self.root.deiconify)
            visible = list(dict.fromkeys(it["text"] for it in scan["items"] if it["kind"] == "line"))[:20]
            msg = f"Элемент '{target}' не найден на экране."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg + f" Сейчас на экране видны: {', '.join(visible) or 'нет текстовых кнопок'}."

        if name == "window_and_media_control":
            if pyautogui is None:
                return "Модуль pyautogui недоступен."
            action = str(args.get("action", "")).lower()
            target = str(args.get("target", "")).strip()
            val = str(args.get("value", "")).strip()

            if action == "focus_window":
                search_win = target or val
                if not search_win:
                    pyautogui.hotkey("alt", "tab")
                    msg = "Переключила на предыдущее окно."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg
                win = self._find_target_window(search_win)
                if win:
                    self._force_foreground_hwnd(getattr(win, "_hWnd", 0))
                    msg = f"Переключилась на окно {win.title}."
                else:
                    msg = f"Открытое окно '{search_win}' не найдено на экране."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            if target:
                win = self._find_target_window(target)
                if win:
                    self._force_foreground_hwnd(getattr(win, "_hWnd", 0))
                    time.sleep(0.15)
            elif action in ("fullscreen", "close_tab", "new_tab", "go_back", "refresh", "scroll_down", "scroll_up", "type_text", "type_and_send", "press_key"):
                self._activate_last_or_previous_window()

            if action == "fullscreen":
                win = self._find_target_window(target) if target else None
                if win:
                    try:
                        win.maximize()
                        time.sleep(0.1)
                    except Exception:
                        pass
                pyautogui.press("f11")
                msg = f"Переключила полноэкранный режим ({target or 'активное окно'})."
            elif action == "maximize":
                win = self._find_target_window(target) if target else None
                if win:
                    try:
                        win.maximize()
                    except Exception:
                        pyautogui.hotkey("win", "up")
                else:
                    pyautogui.hotkey("win", "up")
                msg = "Развернула окно."
            elif action == "minimize":
                win = self._find_target_window(target) if target else None
                if win:
                    try:
                        win.minimize()
                    except Exception:
                        pyautogui.hotkey("win", "down")
                else:
                    pyautogui.hotkey("win", "down")
                msg = "Свернула окно."
            elif action == "minimize_all":
                pyautogui.hotkey("win", "d")
                msg = "Свернула все окна."
            elif action == "switch_window":
                pyautogui.hotkey("alt", "tab")
                msg = "Переключила окно."
            elif action == "close_tab":
                pyautogui.hotkey("ctrl", "w")
                msg = "Закрыла вкладку."
            elif action == "new_tab":
                pyautogui.hotkey("ctrl", "t")
                msg = "Открыла новую вкладку."
            elif action == "go_back":
                pyautogui.hotkey("alt", "left")
                msg = "Вернулась назад."
            elif action == "refresh":
                pyautogui.press("f5")
                msg = "Обновила страницу."
            elif action == "scroll_down":
                pyautogui.scroll(-650)
                msg = "Прокрутила вниз."
            elif action == "scroll_up":
                pyautogui.scroll(650)
                msg = "Прокрутила вверх."
            elif action == "pause_play":
                pyautogui.press("playpause")
                msg = "Переключила паузу/воспроизведение."
            elif action == "next_track":
                pyautogui.press("nexttrack")
                msg = "Следующий трек."
            elif action == "prev_track":
                pyautogui.press("prevtrack")
                msg = "Предыдущий трек."
            elif action == "volume_up":
                pyautogui.press("volumeup", presses=5)
                msg = "Сделала громче."
            elif action == "volume_down":
                pyautogui.press("volumedown", presses=5)
                msg = "Сделала тише."
            elif action == "mute":
                pyautogui.press("volumemute")
                msg = "Переключила беззвучный режим."
            elif action == "click":
                pyautogui.click()
                msg = "Кликнула мышкой."
            elif action == "double_click":
                pyautogui.doubleClick()
                msg = "Сделала двойной клик."
            elif action == "right_click":
                pyautogui.rightClick()
                msg = "Сделала правый клик."
            elif action in ("type_text", "type_and_send"):
                import pyperclip
                pyperclip.copy(val)
                time.sleep(0.05)
                pyautogui.hotkey("ctrl", "v")
                if action == "type_and_send":
                    time.sleep(0.08)
                    pyautogui.press("enter")
                    msg = f"Напечатала и отправила текст: {val}"
                else:
                    msg = f"Напечатала текст: {val}"
            elif action == "press_key":
                key_str = val.lower().strip() or "enter"
                if "+" in key_str:
                    keys = [k.strip() for k in key_str.split("+") if k.strip()]
                    pyautogui.hotkey(*keys)
                else:
                    pyautogui.press(key_str)
                msg = f"Нажала клавишу {key_str}."
            else:
                msg = f"Неизвестное действие: {action}"

            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "set_timer":
            mins = float(args.get("minutes", 1))
            note = str(args.get("message", "Время вышло!")).strip()
            msg = f"Поставила таймер на {mins:g} мин: {note}"
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))

            def _timer_fn(sec=max(1.0, mins * 60.0), text_note=note):
                time.sleep(sec)
                if self.closing:
                    return
                self.ui(lambda: self.append_text(f"\n⏰ Напоминание: {text_note}\n\n", "system"))
                self.enqueue_speech(f"Напоминаю: {text_note}")

            threading.Thread(target=_timer_fn, daemon=True).start()
            return msg

        if name == "remember_fact":
            fact = str(args.get("fact", "")).strip()
            self.add_memory(fact)
            msg = f"Запомнила: {fact}"
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "create_file":
            fn = str(args.get("filename", "note.txt")).strip()
            content = str(args.get("content", ""))
            if not os.path.isabs(fn):
                fn = os.path.join(os.path.expanduser("~"), "Desktop", fn)
            parent = os.path.dirname(fn)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(fn, "w", encoding="utf-8") as f:
                f.write(content)
            msg = f"Создала файл: {fn}"
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        return f"Инструмент {name} не найден."

    # ---------------- Chat & Instant Verified Reflexes ----------------

    def on_enter(self, event):
        if not (event.state & 0x1):
            self.send_message()
            return "break"
        return None

    def send_message(self):
        prompt = self.input_text.get("1.0", tk.END).strip()
        if not prompt:
            return
        self.input_text.delete("1.0", tk.END)
        self.process_user_input(prompt)

    def _strip_polite_prefix(self, low: str) -> str:
        """Strip conversational prefixes ('хорошо, открывай...' -> 'открывай...') for fast reflex matching."""
        name_low = re.escape(self.settings.get("name", "Алекса").lower())
        pattern = rf"^(?:(?:{name_low}|алекса|алекс|слушай|эй|ну|ну-ка|хорошо|ладно|окей|ок|давай|пожалуйста|плиз|теперь|сейчас)[,!\s]+)+"
        return re.sub(pattern, "", low).strip()

    def process_user_input(self, prompt: str):
        prompt = prompt.strip()
        if not prompt:
            return

        # Always interrupt ongoing TTS AND supersede any stale LLM generation immediately!
        self.stop_speaking()
        self.gen_epoch += 1
        my_gen_epoch = self.gen_epoch
        my_speech_epoch = self.speech_epoch

        low = prompt.lower().strip(" .!?,")
        cmd = self._strip_polite_prefix(low)

        # 1. Instant 0ms stop/silence command
        if cmd in ("стоп", "тихо", "замолчи", "хватит", "пауза голоса", "заткнись"):
            self.is_generating = False
            self.send_btn.config(state=tk.NORMAL, text="Отправить")
            self.append_text(f"Вы: {prompt}\n", "user")
            self.append_text("[Озвучка остановлена]\n\n", "system")
            return

        # 2. Instant 0ms control mode switches
        if "ручное управление" in low:
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            res = self.execute_tool("switch_control_mode", {"mode": "manual"})
            self.enqueue_speech(res, my_speech_epoch)
            return
        if any(k in low for k in ("выключи управление голосом", "отключи управление голосом", "выключи голосовое управление", "отключи голосовое управление", "выключи голос", "отключи голос")):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.set_wake_state(False)
            self.append_text("[Голосовое управление выключено]\n\n", "system")
            self.enqueue_speech("Голосовое управление выключено.", my_speech_epoch)
            return
        if any(k in low for k in (
            "полное управление голосом", "включи управление голосом", "включить голосовое управление",
            "включи голосовое управление", "включение голосового управления", "клацового управления",
            "гласового управления", "голосвого управления", "управление голосом", "голосовое управление",
        )):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            res = self.execute_tool("switch_control_mode", {"mode": "voice"})
            self.enqueue_speech(res, my_speech_epoch)
            return
        if any(k in low for k in ("выключи жесты", "отключи жесты", "отключить управление жестами", "выключить управление жестами", "хватит следить", "останови жесты")):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.finger_tracking = False
            self.append_text("[Управление жестами выключено]\n\n", "system")
            self.enqueue_speech("Управление жестами выключено.", my_speech_epoch)
            return
        if any(k in low for k in ("управление жестами", "включи жесты", "включить управление жестами", "следи за пальцем", "следи за рукой")):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            res = self.execute_tool("switch_control_mode", {"mode": "gestures"})
            self.enqueue_speech(res, my_speech_epoch)
            return

        # 3. Instant 0ms verified focus/select window ("выбрать окно антигравити", "переключись на окно хром")
        m_focus = re.match(r"^(?:выбери|выбрать|переключи(?:сь)?\s+на|активируй)\s+(?:окно\s+|программу\s+|приложение\s+)?([а-яa-z0-9\s._-]{2,40})$", cmd)
        if m_focus:
            target_win = m_focus.group(1).strip()
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.messages.append({"role": "user", "content": prompt})
            self.is_generating = True
            threading.Thread(
                target=self._run_verified_direct_tool,
                args=("window_and_media_control", {"action": "focus_window", "target": target_win}, my_speech_epoch),
                daemon=True,
            ).start()
            return

        # 4. Instant 0ms verified typing into active/target chat ("напиши в чат приложение", "напечатай привет и отправь")
        m_type = re.match(r"^(?:напиши(?:\s+в\s+чат|\s+текст)?|напечатай(?:\s+текст)?|введи\s+текст|отправь\s+в\s+чат)\s+(.+)$", cmd)
        if m_type:
            raw_val = m_type.group(1).strip()
            send_after = prompt.lower().lstrip().startswith("отправь в чат")
            if re.search(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", raw_val):
                raw_val = re.sub(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", "", raw_val).strip()
                send_after = True
            act_type = "type_and_send" if send_after else "type_text"
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.messages.append({"role": "user", "content": prompt})
            self.is_generating = True
            threading.Thread(
                target=self._run_verified_direct_tool,
                args=("window_and_media_control", {"action": act_type, "value": raw_val}, my_speech_epoch),
                daemon=True,
            ).start()
            return

        # 5. Instant 0ms verified open/close app ("Хорошо, открывай гугл хром", "закрой блокнот")
        m_direct_open = re.match(r"^(?:открой|открыть|открывай|запусти|запустить)\s+(?:пожалуйста\s+)?(?:приложение\s+|программу\s+|браузер\s+)?([а-яa-z0-9\s._-]{2,35})$", cmd)
        if m_direct_open and not any(w in cmd for w in ("сайт", "истори", "ютуб", "youtube", "вкладк", "файл", "папк", "экран", "сериал", "видео")):
            target_app = m_direct_open.group(1).strip()
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.messages.append({"role": "user", "content": prompt})
            self.is_generating = True
            threading.Thread(
                target=self._run_verified_direct_tool,
                args=("open_app", {"name": target_app}, my_speech_epoch),
                daemon=True,
            ).start()
            return

        m_direct_close = re.match(r"^(?:закрой|закрыть|закрывай)\s+(?:пожалуйста\s+)?(?:приложение\s+|программу\s+)?([а-яa-z0-9\s._-]{2,35})$", cmd)
        if m_direct_close and "вкладк" not in cmd:
            target_app = m_direct_close.group(1).strip()
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.messages.append({"role": "user", "content": prompt})
            self.is_generating = True
            threading.Thread(
                target=self._run_verified_direct_tool,
                args=("close_app", {"name": target_app}, my_speech_epoch),
                daemon=True,
            ).start()
            return

        # 6. Instant 0ms quick media/window reflexes
        quick_actions = {
            "громче": "volume_up",
            "сделай громче": "volume_up",
            "тише": "volume_down",
            "сделай тише": "volume_down",
            "выключи звук": "mute",
            "включи звук": "mute",
            "без звука": "mute",
            "сверни все окна": "minimize_all",
            "покажи рабочий стол": "minimize_all",
            "закрой вкладку": "close_tab",
            "новая вкладка": "new_tab",
            "открой новую вкладку": "new_tab",
            "на весь экран": "fullscreen",
            "полноэкранный режим": "fullscreen",
            "сделай на весь экран": "fullscreen",
        }
        if cmd in quick_actions:
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.messages.append({"role": "user", "content": prompt})
            self.is_generating = True
            threading.Thread(
                target=self._run_verified_direct_tool,
                args=("window_and_media_control", {"action": quick_actions[cmd]}, my_speech_epoch),
                daemon=True,
            ).start()
            return

        # 7. Full LLM reasoning & multi-step tool calling
        self.append_text("Вы: ", "user")
        self.append_text(prompt + "\n\n")
        self.messages.append({"role": "user", "content": prompt})
        self.save_history()

        self.is_generating = True
        self.send_btn.config(state=tk.DISABLED, text="Думаю...")
        threading.Thread(target=self.query_ollama, args=(my_gen_epoch, my_speech_epoch, prompt), daemon=True).start()

    def _run_verified_direct_tool(self, tool_name: str, tool_args: dict, speech_ep: int):
        try:
            res = self.execute_tool(tool_name, tool_args)
            self.enqueue_speech(res, speech_ep)
            self.messages.append({"role": "assistant", "content": res, "tool_turn": True})
            self.save_history()
        finally:
            self.is_generating = False

    def _extract_inline_tool_calls(self, text: str):
        """Catch inline '[tool_name {...}]' or '<tool_call>{...}</tool_call>' emitted in text by Qwen."""
        valid_names = {t["function"]["name"] for t in AGENT_TOOLS}
        extracted = []
        cleaned = text

        pattern_bracket = re.compile(r"\[\s*([a-z_]{3,35})(?:\s+(\{.*?\}))?\s*\]", re.IGNORECASE | re.DOTALL)
        for m in list(pattern_bracket.finditer(cleaned)):
            tname = m.group(1).lower()
            raw_json = m.group(2)
            if tname in valid_names:
                args = {}
                if raw_json:
                    try:
                        args = json.loads(raw_json)
                    except Exception:
                        args = {}
                extracted.append({"function": {"name": tname, "arguments": args}})
                cleaned = cleaned.replace(m.group(0), "")

        pattern_xml = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.IGNORECASE | re.DOTALL)
        for m in list(pattern_xml.finditer(cleaned)):
            try:
                obj = json.loads(m.group(1))
                tname = str(obj.get("name", "")).lower()
                if tname in valid_names:
                    extracted.append({"function": {"name": tname, "arguments": obj.get("arguments", {})}})
                    cleaned = cleaned.replace(m.group(0), "")
            except Exception:
                pass

        return extracted, cleaned.strip()

    def query_ollama(self, gen_ep: int = None, speech_ep: int = None, user_prompt: str = ""):
        if gen_ep is None:
            gen_ep = self.gen_epoch
        if speech_ep is None:
            speech_ep = self.speech_epoch
        if not user_prompt and self.messages:
            user_prompt = self.messages[-1].get("content", "")

        try:
            sys_prompt = self.build_system_prompt()
            working_msgs = [{"role": "system", "content": sys_prompt}] + self._build_llm_context_messages()
            retried_hallucination = False

            for _step in range(3):
                if self.closing or gen_ep != self.gen_epoch:
                    return

                payload = json.dumps({
                    "model": self.active_model,
                    "messages": working_msgs,
                    "tools": AGENT_TOOLS,
                    "stream": False,
                    "keep_alive": "24h",
                    "options": {
                        "num_ctx": 2048,
                        "num_predict": 180,
                        "temperature": 0.0 if retried_hallucination else 0.2,
                        "repeat_penalty": 1.15,
                    },
                }).encode("utf-8")

                req = urllib.request.Request(
                    f"{OLLAMA_URL}/api/chat",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )

                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))

                if self.closing or gen_ep != self.gen_epoch:
                    return

                msg_obj = data.get("message", {})
                tool_calls = list(msg_obj.get("tool_calls") or [])
                raw_reply = str(msg_obj.get("content") or "").strip()

                inline_calls, reply_text = self._extract_inline_tool_calls(raw_reply)
                tool_calls.extend(inline_calls)

                if not tool_calls:
                    # Anti-hallucination guardrail: NEVER allow claiming an unexecuted PC action!
                    is_fake_claim = bool(_FAKE_ACTION_CLAIM_RE.search(reply_text))
                    user_wanted_action = bool(_USER_ACTION_INTENT_RE.search(user_prompt))
                    if _step == 0 and not retried_hallucination and (is_fake_claim or user_wanted_action):
                        retried_hallucination = True
                        working_msgs.append({"role": "assistant", "content": reply_text or "..."})
                        working_msgs.append({
                            "role": "user",
                            "content": (
                                "ОШИБКА: ты НЕ вызвала инструмент (tool_calls пуст), поэтому действие на ПК НЕ выполнилось! "
                                "Немедленно вызови нужный инструмент из tools для запроса: " + user_prompt
                            ),
                        })
                        continue

                    if retried_hallucination and _FAKE_ACTION_CLAIM_RE.search(reply_text):
                        reply_text = "Не удалось выполнить команду автоматически — пожалуйста, назовите действие точнее."

                    if reply_text and gen_ep == self.gen_epoch:
                        self.ui(lambda r=reply_text: (self.append_text("ИИ: ", "ai"), self.append_text(r + "\n\n")))
                        self.messages.append({"role": "assistant", "content": reply_text, "tool_turn": False})
                        self.save_history()
                        for sent in re.split(r"(?<=[.!?])\s+|\n+", reply_text):
                            if sent.strip():
                                self.enqueue_speech(sent.strip(), speech_ep)
                    break

                # Execute tools FIRST and speak ONLY verified ground-truth results!
                working_msgs.append({"role": "assistant", "content": "", "tool_calls": tool_calls})
                needs_followup_llm = False
                verified_results = []
                for tc in tool_calls:
                    if self.closing or gen_ep != self.gen_epoch:
                        return
                    fn_info = tc.get("function", {})
                    fn_name = fn_info.get("name", "")
                    fn_args = fn_info.get("arguments", {})
                    if isinstance(fn_args, str):
                        try:
                            fn_args = json.loads(fn_args)
                        except Exception:
                            fn_args = {}
                    tool_result = self.execute_tool(fn_name, fn_args)
                    verified_results.append(tool_result.split("\n")[0])
                    working_msgs.append({"role": "tool", "content": tool_result})
                    if fn_name in ("search_web_answer", "inspect_screen") or "элемент '" in tool_result.lower():
                        needs_followup_llm = True

                if not needs_followup_llm:
                    spoken_truth = " ".join(verified_results).strip()
                    if spoken_truth and gen_ep == self.gen_epoch:
                        self.messages.append({"role": "assistant", "content": spoken_truth, "tool_turn": True})
                        self.save_history()
                        self.enqueue_speech(spoken_truth, speech_ep)
                    break

        except Exception as exc:
            if gen_ep == self.gen_epoch:
                self.ui(lambda e=exc: self.append_text(f"\n[Ошибка ИИ: {e}]\n\n", "system"))
        finally:
            if gen_ep == self.gen_epoch:
                self.is_generating = False
                self.ui(self.finish_generation)

    def finish_generation(self):
        self.is_generating = False
        if not self.closing:
            self.send_btn.config(state=tk.NORMAL, text="Отправить")

    # ---------------- Webcam Iron-Man Gesture Control ----------------

    def _finger_mouse_loop(self):
        try:
            import cv2
            import mediapipe as mp
            from mediapipe.tasks import python as mp_py
            from mediapipe.tasks.python import vision as mp_vis

            if pyautogui is None:
                return
            sw, sh = pyautogui.size()
            model_path = os.path.join(VOICES_DIR, "hand_landmarker.task")
            opts = mp_vis.HandLandmarkerOptions(
                base_options=mp_py.BaseOptions(model_asset_path=model_path),
                num_hands=1,
                min_hand_detection_confidence=0.5,
                min_tracking_confidence=0.5,
            )
            landmarker = mp_vis.HandLandmarker.create_from_options(opts)
            cap = cv2.VideoCapture(0)
            dragging = False
            last_click = 0.0
            smooth_x, smooth_y = sw / 2.0, sh / 2.0
            prev_scroll_y = None
            margin = 0.12

            while self.finger_tracking and not self.closing and cap.isOpened():
                ok, frame = cap.read()
                if not ok:
                    continue
                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                res = landmarker.detect(mp_img)
                if res.hand_landmarks:
                    lm = res.hand_landmarks[0]

                    # 2-finger phone-like scroll (Index + Middle up, Ring + Pinky folded)
                    two_fingers = (
                        (lm[8].y < lm[6].y)
                        and (lm[12].y < lm[10].y)
                        and (lm[16].y > lm[14].y)
                        and (lm[20].y > lm[18].y)
                    )
                    if two_fingers and not dragging:
                        if prev_scroll_y is not None:
                            dy = lm[8].y - prev_scroll_y
                            if abs(dy) > 0.007:
                                pyautogui.scroll(int(-dy * 1400), _pause=False)
                        prev_scroll_y = lm[8].y
                        continue
                    prev_scroll_y = None

                    nx = min(1.0, max(0.0, (lm[8].x - margin) / (1.0 - 2 * margin)))
                    ny = min(1.0, max(0.0, (lm[8].y - margin) / (1.0 - 2 * margin)))
                    tx, ty = nx * sw, ny * sh
                    dist = math.hypot(tx - smooth_x, ty - smooth_y)
                    if dist > 7:
                        alpha = 0.42 if dist > 90 else 0.18
                        smooth_x = smooth_x * (1.0 - alpha) + tx * alpha
                        smooth_y = smooth_y * (1.0 - alpha) + ty * alpha
                        pyautogui.moveTo(int(smooth_x), int(smooth_y), _pause=False)

                    # Pinch Thumb + Index -> Drag & Drop with hysteresis
                    pinch_dist = math.hypot(lm[4].x - lm[8].x, lm[4].y - lm[8].y)
                    if not dragging and pinch_dist < 0.042:
                        pyautogui.mouseDown(_pause=False)
                        dragging = True
                    elif dragging and pinch_dist > 0.068:
                        pyautogui.mouseUp(_pause=False)
                        dragging = False

                    # Pinch Thumb + Middle -> Single Click; Thumb + Ring -> Double Click
                    now = time.time()
                    if not dragging and (now - last_click > 0.85):
                        if math.hypot(lm[4].x - lm[12].x, lm[4].y - lm[12].y) < 0.036:
                            pyautogui.click(_pause=False)
                            last_click = now
                        elif math.hypot(lm[4].x - lm[16].x, lm[4].y - lm[16].y) < 0.036:
                            pyautogui.doubleClick(_pause=False)
                            last_click = now

            if dragging and pyautogui is not None:
                pyautogui.mouseUp(_pause=False)
            cap.release()
        except Exception as exc:
            self.finger_tracking = False
            self.ui(lambda e=exc: self.append_text(f"[Ошибка камеры/жестов: {e}]\n\n", "system"))

    # ---------------- Offline Piper TTS & Epoch-Safe Playback ----------------

    def _tts_worker(self):
        while not self.closing:
            try:
                item = self.tts_queue.get(timeout=0.4)
            except queue.Empty:
                continue
            try:
                if isinstance(item, tuple):
                    ep, text = item
                else:
                    ep, text = self.speech_epoch, str(item)
                if not self.closing and ep == self.speech_epoch:
                    self.speak_text(text, ep)
            finally:
                self.tts_queue.task_done()

    def _get_piper_voice(self):
        from piper import PiperVoice
        voice_label = self.settings.get("voice", "Женский (Ирина)")
        onnx_name = VOICES.get(voice_label, "ru_RU-irina-medium.onnx")
        voice_path = os.path.join(VOICES_DIR, onnx_name)
        if not os.path.isfile(voice_path):
            voice_path = os.path.join(VOICES_DIR, "ru_RU-irina-medium.onnx")
        if voice_path not in self.piper_voices:
            self.piper_voices[voice_path] = PiperVoice.load(voice_path)
        return self.piper_voices[voice_path]

    def speak_text(self, text: str, ep: int = None):
        if ep is None:
            ep = self.speech_epoch
        clean = re.sub(r"\[\s*[a-zA-Z_]+(?:\s+\{.*?\})?\s*\]", "", text, flags=re.DOTALL)
        clean = re.sub(r"<tool_call>.*?</tool_call>", "", clean, flags=re.DOTALL)
        clean = re.sub(r"\{[^{}]*\"(?:name|arguments|mode)\"[^{}]*\}", "", clean)
        clean = re.sub(r"https?://\S+", "", clean)
        clean = re.sub(r"[^\w\s.,!?:;—\-()«»\"'%+]", "", clean, flags=re.UNICODE).strip()
        if not clean or not self._tts_on or ep != self.speech_epoch:
            return

        interrupted = False
        try:
            from piper import SynthesisConfig
            voice = self._get_piper_voice()
            mood_cfg = MOODS.get(self._mood, MOODS["Дружелюбная"])
            syn_cfg = SynthesisConfig(
                length_scale=mood_cfg["length_scale"],
                noise_scale=mood_cfg["noise_scale"],
                noise_w_scale=0.8,
            )
            chunks = []
            for c in voice.synthesize(clean, syn_config=syn_cfg):
                if ep != self.speech_epoch or self.closing:
                    interrupted = True
                    break
                chunks.append(c.audio_int16_bytes)

            if chunks and not interrupted and ep == self.speech_epoch and not self.closing:
                pcm = np.frombuffer(b"".join(chunks), dtype=np.int16).astype(np.float32) / 32768.0
                sr = int(voice.config.sample_rate)
                duration = len(pcm) / float(sr)
                step = max(256, int(sr * 0.035))  # 35ms slices for lock-free <40ms barge-in abort

                self.is_speaking = True
                self.speaking_started_at = time.time()
                self.recent_spoken.append((time.time() + duration, clean.lower()))

                with sd.OutputStream(samplerate=sr, channels=1, dtype="float32", blocksize=step) as out_stream:
                    for offset in range(0, len(pcm), step):
                        if ep != self.speech_epoch or self.closing:
                            interrupted = True
                            try:
                                out_stream.abort()
                            except Exception:
                                pass
                            break
                        slice_np = pcm[offset : offset + step].reshape(-1, 1)
                        out_stream.write(slice_np)
        except Exception as exc:
            self.ui(lambda e=exc: self.append_text(f"[Ошибка голоса: {e}]\n", "system"))
        finally:
            if not interrupted:
                self.mute_mic_until = time.time() + 0.40
            self.recent_spoken.append((time.time(), clean.lower()))
            if ep == self.speech_epoch:
                self.is_speaking = False

    def _is_own_echo(self, heard: str) -> bool:
        now = time.time()
        active_spoken = [txt for ts, txt in self.recent_spoken if self.is_speaking or (now - ts < 3.0)]
        if not active_spoken:
            return False
        heard_low = heard.lower().strip()
        heard_words = [w for w in re.findall(r"\w+", heard_low) if len(w) > 2]
        if not heard_words:
            return True
        combined_spoken = " ".join(active_spoken)
        spoken_words = set(re.findall(r"\w+", combined_spoken))
        overlap = sum(1 for w in heard_words if w in spoken_words)
        if (overlap / len(heard_words)) >= 0.45:
            return True
        for sp in active_spoken:
            if difflib.SequenceMatcher(None, heard_low, sp).ratio() >= 0.52:
                return True
        return False

    # ---------------- Offline Whisper Microphone Loop (with 0.16s Adaptive Barge-In) ----------------

    def _is_hallucination(self, text: str) -> bool:
        low = text.lower().strip(" .!?,;-")
        if len(low) < 2:
            return True
        return any(h in low for h in WHISPER_HALLUCINATIONS)

    def _record_until_silence(self, max_seconds=18, silence_limit=1.15, threshold=0.014):
        fs = 16000
        block_sec = 0.08  # 80ms frame -> 2 frames = 0.16s instant barge-in!
        block_samples = int(fs * block_sec)
        preroll = collections.deque(maxlen=7)  # 0.56s pre-roll so first syllable is preserved
        speech_chunks = []
        silent_time = 0.0
        heard_speech = False
        active_voice_frames = 0
        barge_hits = 0
        bleed_rms = 0.006
        was_speaking = False
        max_blocks = int(max_seconds / block_sec)

        with sd.InputStream(samplerate=fs, channels=1, dtype="float32", blocksize=block_samples) as stream:
            for _ in range(max_blocks):
                if self.closing:
                    return None
                data, _ = stream.read(block_samples)
                block_np = np.squeeze(data).copy()
                peak = float(np.max(np.abs(block_np)))
                rms = float(np.sqrt(np.mean(block_np * block_np)))

                # STATE 1: Alexa is speaking -> calibrate speaker bleed for first 0.24s, then cut speech immediately on user voice!
                if self.is_speaking:
                    if not was_speaking:
                        was_speaking = True
                        bleed_rms = 0.006
                        barge_hits = 0
                    elapsed_tts = time.time() - self.speaking_started_at
                    if elapsed_tts < 0.24 and rms < 0.085:
                        bleed_rms = max(bleed_rms, min(0.045, rms * 1.05))
                        preroll.clear()
                        continue

                    barge_gate_rms = max(0.014, min(0.072, bleed_rms * 1.75))
                    barge_gate_peak = max(0.035, min(0.16, bleed_rms * 3.1))
                    if rms > barge_gate_rms and peak > barge_gate_peak:
                        barge_hits += 1
                        preroll.append(block_np)
                        if barge_hits >= 2:  # 0.16s of user speech -> STOP SPEAKING IMMEDIATELY!
                            self.stop_speaking()
                            self.mute_mic_until = 0.0
                            heard_speech = True
                            active_voice_frames = 2
                            speech_chunks.extend(preroll)
                            silent_time = 0.0
                            barge_hits = 0
                    else:
                        barge_hits = 0
                        if 0.002 < rms < 0.055:
                            bleed_rms = bleed_rms * 0.85 + rms * 0.15
                        preroll.clear()
                    continue
                else:
                    was_speaking = False

                # STATE 2: Short room-reverb tail right after natural end of speech
                if not heard_speech and time.time() < self.mute_mic_until:
                    preroll.clear()
                    continue

                # STATE 3: Normal clean listening (ignore 1-frame mouse/keyboard clicks)
                is_voice_frame = (peak >= threshold) and (rms >= threshold * 0.28)
                if not heard_speech:
                    preroll.append(block_np)
                    if is_voice_frame:
                        heard_speech = True
                        active_voice_frames = 1
                        speech_chunks.extend(preroll)
                        silent_time = 0.0
                else:
                    speech_chunks.append(block_np)
                    if peak >= threshold * 0.85 and rms >= threshold * 0.24:
                        active_voice_frames += 1
                        silent_time = 0.0
                    else:
                        silent_time += block_sec
                        if silent_time >= silence_limit:
                            break
        # Require at least 3 frames (0.24s) of real human voice energy — rejects mouse clicks & breaths!
        if not heard_speech or active_voice_frames < 3 or not speech_chunks:
            return None
        return np.concatenate(speech_chunks)

    def _transcribe_clean(self, audio_np) -> str:
        """Transcribe Russian speech WITHOUT initial_prompt keyword poisoning, filtering low-confidence noise."""
        wm = self._ensure_whisper()
        segments, _ = wm.transcribe(
            audio_np,
            language="ru",
            beam_size=1,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 350, "speech_pad_ms": 200},
            condition_on_previous_text=False,
            no_speech_threshold=0.55,
        )
        valid_parts = []
        for seg in segments:
            if getattr(seg, "no_speech_prob", 0.0) >= 0.58:
                continue
            if getattr(seg, "avg_logprob", 0.0) < -1.05:
                continue
            t = seg.text.strip()
            if t:
                valid_parts.append(t)
        return " ".join(valid_parts).strip()

    def _ensure_whisper(self):
        if self.whisper_model is None:
            self.whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
        return self.whisper_model

    def toggle_voice_input(self):
        if not VOICE_AVAILABLE:
            self.append_text("[Голосовые библиотеки не найдены]\n\n", "system")
            return
        if self.is_recording:
            return
        self.stop_speaking()
        self.is_recording = True
        self.voice_btn.config(text="🔴 Говорите...", bg="#f38ba8")
        threading.Thread(target=self._record_and_transcribe, daemon=True).start()

    def _record_and_transcribe(self):
        try:
            audio_np = self._record_until_silence(max_seconds=22, silence_limit=1.4, threshold=0.012)
            if audio_np is None:
                self.ui(lambda: self.append_text("[Тишина — речь не услышана]\n\n", "system"))
                return
            if self.whisper_model is None:
                self.ui(lambda: self.voice_btn.config(text="⏳ Whisper..."))
            text = self._transcribe_clean(audio_np)
            if text and not self._is_hallucination(text):
                self.ui(lambda t=text: self.process_user_input(t))
            else:
                self.ui(lambda: self.append_text("[Речь не распознана]\n\n", "system"))
        except Exception as exc:
            self.ui(lambda e=exc: self.append_text(f"[Ошибка микрофона: {e}]\n\n", "system"))
        finally:
            self.is_recording = False
            self.ui(lambda: self.voice_btn.config(text="🎤 Голос", bg="#a6e3a1"))

    def toggle_wake_word(self):
        if not VOICE_AVAILABLE:
            self.wake_enabled.set(False)
            self.append_text("[Голосовые библиотеки не найдены]\n\n", "system")
            return
        if self.wake_enabled.get():
            self.append_text(f"[Фоновое прослушивание включено ({self.settings['name']})]\n\n", "system")
            self._ensure_wake_thread()
        else:
            self.append_text("[Фоновое прослушивание выключено]\n\n", "system")

    def _wake_loop(self):
        try:
            if self.whisper_model is None:
                self.ui(lambda: self.append_text("[Загрузка голосовой модели Whisper...]\n", "system"))
                self._ensure_whisper()
                self.ui(lambda: self.append_text(f"[Микрофон активен! {self.settings['name']} слушает...]\n\n", "system"))

            while self._wake_on and not self.closing:
                if self.is_recording:
                    time.sleep(0.12)
                    continue
                try:
                    audio_np = self._record_until_silence(max_seconds=16, silence_limit=1.2, threshold=0.014)
                    if not self._wake_on or self.closing:
                        break
                    if audio_np is None:
                        continue
                    name_hint = self.settings.get("name", "Алекса")
                    text = self._transcribe_clean(audio_np)
                    if not text or self._is_hallucination(text) or self._is_own_echo(text):
                        continue

                    lower = text.lower()
                    name_low = name_hint.lower()
                    wake_variants = (name_low, "алекса", "alexa", "алекс", "alex")
                    if self._no_wake_on:
                        cleaned_cmd = re.sub(rf"(?i)^(?:{'|'.join(re.escape(v) for v in wake_variants)})[,:\s]+", "", text).strip()
                        if cleaned_cmd:
                            self.ui(lambda c=cleaned_cmd: self.process_user_input(c))
                    elif any(w in lower for w in wake_variants):
                        cmd = re.sub(rf"(?i)^.*?(?:{'|'.join(re.escape(v) for v in wake_variants)})[,:\s]*", "", text).strip()
                        if cmd:
                            self.ui(lambda c=cmd: self.process_user_input(c))
                        else:
                            self.ui(self.toggle_voice_input)
                except Exception:
                    time.sleep(0.4)
        finally:
            self.wake_thread_running = False


if __name__ == "__main__":
    root = tk.Tk()
    app = LocalAIApp(root)
    root.mainloop()
