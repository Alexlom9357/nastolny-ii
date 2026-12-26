import asyncio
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
    from faster_whisper.vad import get_vad_model
    VOICE_AVAILABLE = True
except Exception:
    get_vad_model = None
    VOICE_AVAILABLE = False

try:
    import uiautomation as uia
    UIA_AVAILABLE = True
except Exception:
    uia = None
    UIA_AVAILABLE = False

from pipeline_types import ActionResult, Intent, ScreenEvent, UIElement, Utterance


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
UI_MAP_FILE = os.path.join(BASE_DIR, "ui_map.json")
HABITS_FILE = os.path.join(BASE_DIR, "habits.json")

VOICES = {
    "Женский (Ирина)": "ru_RU-irina-medium.onnx",
    "Мужской (Дмитрий)": "ru_RU-dmitri-medium.onnx",
}

MOODS = {
    "Дружелюбная": {
        "prompt": "Ты в тёплом, заботливом и дружелюбном настроении.",
        "length_scale": 0.91,
        "noise_scale": 0.68,
        "edge_rate": "+4%",
        "edge_pitch": "+2Hz",
    },
    "Весёлая": {
        "prompt": "Ты в бодром, жизнерадостном настроении, с лёгким добрым юмором.",
        "length_scale": 0.85,
        "noise_scale": 0.78,
        "edge_rate": "+11%",
        "edge_pitch": "+5Hz",
    },
    "Саркастичная": {
        "prompt": "Ты в остроумном, слегка ироничном настроении (как Джарвис), но всегда точно помогаешь.",
        "length_scale": 0.94,
        "noise_scale": 0.66,
        "edge_rate": "+2%",
        "edge_pitch": "-2Hz",
    },
    "Задумчивая": {
        "prompt": "Ты в спокойном, вдумчивом, глубоком настроении.",
        "length_scale": 0.98,
        "noise_scale": 0.62,
        "edge_rate": "-4%",
        "edge_pitch": "-1Hz",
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

CHAT_INPUT_HINTS = (
    "написать сообщение",
    "введите сообщение",
    "отправить сообщение",
    "сообщение",
    "write a message",
    "type a message",
    "send a message",
    "message",
    "ask anything",
    "введите текст",
    "напишите",
    "комментарий",
)

UI_SYNONYMS = {
    "играть": ["играть", "play", "запустить", "start"],
    "плей": ["play", "играть", "запустить"],
    "отправить": ["отправить", "send"],
    "поиск": ["поиск", "search", "найти", "искать"],
    "настройки": ["настройки", "settings", "параметры", "options"],
    "закрыть": ["закрыть", "close", "выход", "exit"],
    "файл": ["файл", "file"],
    "сохранить": ["сохранить", "save"],
    "отмена": ["отмена", "cancel"],
    "принять": ["принять", "accept", "ок", "ok", "да", "yes"],
    "чат": list(CHAT_INPUT_HINTS),
    "поле чата": list(CHAT_INPUT_HINTS),
    "поле сообщения": list(CHAT_INPUT_HINTS),
    "сообщение": list(CHAT_INPUT_HINTS),
}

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
    "Тебя зовут {name}. Ты — голосовой ИИ-помощник для Windows с постоянным зрением по экрану и управлением мышкой/клавиатурой, "
    "созданный для полного управления ПК без рук и помощи людям с ограниченными возможностями. "
    "Отвечай ТОЛЬКО на чистом русском языке, строго 1–2 короткими живыми предложениями для голоса — "
    "БЕЗ вводных фраз ('Конечно', 'С радостью помогу', 'Безусловно'), БЕЗ списков и БЕЗ markdown-разметки. "
    "Если в команде не хватает данных (например, 'напиши в телеграм' без текста) — коротко переспроси ('Что написать?'). "
    "СТРОГОЕ ПРАВИЛО: Ты физически НЕ МОЖЕШЬ открыть программу, навести мышку, нажать кнопку или написать в чат обычным текстовым ответом! "
    "Для ЛЮБОГО действия на ПК обязательно вызывай инструмент (tool): "
    "нажать кнопку/элемент на экране -> click_on_screen; подвинуть стрелку мыши/кликнуть -> mouse_control; "
    "написать сообщение в нужный чат/программу -> write_in_chat; открыть/выбрать окно -> open_app или window_and_media_control. "
    "НИКОГДА не пиши 'Открыла', 'Нажала', 'Отправила', если не вызвала tool, и НИКОГДА не давай инструкций 'нажмите сами'."
)

# Compact tool schema (~480 tokens) for <1.5s GPU prompt evaluation on GTX 1080
AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Открыть или вывести на экран программу/игру/окно Windows по названию.",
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
            "description": "Закрыть программу по имени или активное окно ('окно').",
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
            "name": "click_on_screen",
            "description": "Найти на экране кнопку, вкладку, чат, контакт или ссылку по тексту/смыслу, плавно подвести туда стрелку мыши и нажать.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_text": {"type": "string", "description": "Текст или название кнопки/элемента на экране"},
                    "double_click": {"type": "boolean"},
                    "right_click": {"type": "boolean"},
                    "hover_only": {"type": "boolean", "description": "True если нужно только навести мышку без клика"},
                },
                "required": ["target_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_in_chat",
            "description": "Написать или отправить текст голосом в нужный чат/программу (Telegram, Discord, Chrome, Antigravity, Блокнот или текущий чат): активирует окно, наводит мышь на поле ввода, печатает и при send=true отправляет.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Текст сообщения"},
                    "target_app": {"type": "string", "description": "Название программы/чата (или пусто для текущего окна)"},
                    "send": {"type": "boolean", "description": "True чтобы сразу нажать Enter (отправить)"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_control",
            "description": "Прямое управление стрелкой мыши: подвинуть (up/down/left/right/center/chat_box/top_right), кликнуть, зажать или прокрутить.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "move_up", "move_down", "move_left", "move_right",
                            "move_center", "move_chat_box", "move_top_right",
                            "click", "double_click", "right_click",
                            "mouse_down", "mouse_up", "scroll_down", "scroll_up",
                        ],
                    },
                    "pixels": {"type": "integer", "description": "На сколько пикселей сдвинуть (по умолчанию 160)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_screen",
            "description": "Посмотреть на экран (активное окно, все открытые окна и видимые кнопки/текст через офлайн-OCR).",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_and_media_control",
            "description": "Управление окнами (focus_window для выбора окна), клавишами, вкладками, громкостью и диктовкой (dictation_on/dictation_off).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "focus_window", "fullscreen", "maximize", "minimize", "minimize_all",
                            "snap_left", "snap_right", "switch_window",
                            "close_tab", "new_tab", "next_tab", "prev_tab", "reopen_tab",
                            "go_back", "refresh", "scroll_down", "scroll_up",
                            "pause_play", "next_track", "prev_track",
                            "volume_up", "volume_down", "mute",
                            "type_text", "type_and_send", "press_key",
                            "dictation_on", "dictation_off",
                        ],
                    },
                    "target": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_browser_search",
            "description": "Открыть сайт, Google, YouTube или YouTube Music в браузере.",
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
            "name": "remember_fact",
            "description": "Запомнить факт/предпочтение пользователя или поставить таймер/создать файл.",
            "parameters": {
                "type": "object",
                "properties": {
                    "fact": {"type": "string"},
                    "timer_minutes": {"type": "number"},
                    "filename": {"type": "string"},
                    "file_content": {"type": "string"},
                },
            },
        },
    },
]

_FAKE_ACTION_CLAIM_RE = re.compile(
    r"\b(открыла|открываю|запустила|запускаю|закрыла|закрываю|переключилась|переключаюсь|"
    r"выбрала окно|вывела на передний план|напечатала|отправила текст|текст\s+.*?\s+отправлен|"
    r"ввела текст|нажала|навела мышь|кликнула|свернула|развернула|сделала громче|сделала тише|включила режим)\b",
    re.IGNORECASE,
)
_USER_ACTION_INTENT_RE = re.compile(
    r"\b(открой|открыть|открывай|запусти|запустить|закрой|закрыть|выбери окно|выбрать окно|"
    r"переключи на|переключись на|переключить окно|напиши|напечатай|введи текст|отправь в|"
    r"нажми|кликни|щёлкни|наведи|мышь|мышку|стрелку|сверни|разверни|сделай громче|сделай тише|"
    r"выключи звук|смотри на экран|посмотри на экран|что на экране|прочитай экран|истори[юи] браузера)\b",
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


def _get_window_rect(hwnd: int):
    if not hwnd:
        return None
    try:
        rect = wt.RECT()
        if ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w > 0 and h > 0:
                return (rect.left, rect.top, w, h)
    except Exception:
        pass
    return None


class LocalAIApp:
    def __init__(self, root: tk.Tk, auto_start_workers: bool = True):
        self.root = root
        self.closing = False
        self.active_model = PREFERRED_MODELS[0]
        self.settings = self.load_settings()

        self.root.title(f"{self.settings['name']} — Настольный ИИ")
        self.root.geometry("860x620")
        self.root.configure(bg="#1e1e2e")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.messages = []
        self.is_generating = False
        self.is_recording = False
        self.is_speaking = False
        self.speaking_started_at = 0.0
        self.mute_mic_until = 0.0
        self.learned_speaker_rms = 0.035
        self.active_dialog_until = 0.0
        self.sleep_mode = False
        self.pending_chat_target = None
        self.speech_epoch = 0
        self.gen_epoch = 0
        self.last_target_hwnd = 0
        self.dictation_mode = False
        self.finger_tracking = False
        self.wake_thread_running = False
        self.vision_thread_running = False
        self._ocr_lock = threading.Lock()

        self.tts_queue = queue.Queue()
        self.ui_queue = queue.Queue()
        self.piper_voices = {}
        self.whisper_model = None
        self._whisper_on_cuda = False
        self.vad_model = None
        self.recent_spoken = collections.deque(maxlen=12)
        self.screen_buffer = collections.deque(maxlen=50)
        self.numbered_elements: list[UIElement] = []
        self.pending_risky_intent = None

        # Continuous screen learning stores
        self.ui_map = self.load_json_dict(UI_MAP_FILE)
        self.habits = self.load_json_dict(HABITS_FILE)
        self.latest_screen_cache = {"ts": 0.0, "hwnd": 0, "app_key": "", "scan": {"active_window": "", "open_windows": [], "items": []}}

        self._tts_on = True
        self._wake_on = True
        self._no_wake_on = bool(self.settings.get("no_wake_word", False))
        self._vision_on = True
        self._mood = self.settings.get("mood", "Дружелюбная")

        self.tts_enabled = tk.BooleanVar(value=self._tts_on)
        self.wake_enabled = tk.BooleanVar(value=self._wake_on)
        self.no_wake_word = tk.BooleanVar(value=self._no_wake_on)
        self.vision_enabled = tk.BooleanVar(value=self._vision_on)
        self.mood_var = tk.StringVar(value=self._mood)
        self.tts_enabled.trace_add("write", lambda *_: setattr(self, "_tts_on", bool(self.tts_enabled.get())))
        self.wake_enabled.trace_add("write", lambda *_: (setattr(self, "_wake_on", bool(self.wake_enabled.get())), self._update_listen_btn()))
        self.no_wake_word.trace_add("write", lambda *_: setattr(self, "_no_wake_on", bool(self.no_wake_word.get())))
        self.vision_enabled.trace_add("write", lambda *_: setattr(self, "_vision_on", bool(self.vision_enabled.get())))
        self.mood_var.trace_add("write", lambda *_: setattr(self, "_mood", str(self.mood_var.get())))

        # Simplified accessible Top bar: only status_label, Listen/Pause toggle, and Menu button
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

        settings_btn = tk.Button(
            top_frame,
            text="⚙ Меню",
            command=self.open_settings,
            bg="#313244",
            fg="#cdd6f4",
            activebackground="#45475a",
            activeforeground="#cdd6f4",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        settings_btn.pack(side=tk.RIGHT)

        self.listen_btn = tk.Button(
            top_frame,
            text="👂 Слушаю",
            command=self.toggle_listen_button,
            bg="#a6e3a1",
            fg="#11111b",
            activebackground="#94e2d5",
            activeforeground="#11111b",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.listen_btn.pack(side=tk.RIGHT, padx=(0, 8))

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

    def _update_listen_btn(self):
        if self.closing or not hasattr(self, "listen_btn"):
            return
        if self._wake_on:
            self.listen_btn.config(text="👂 Слушаю", bg="#a6e3a1", fg="#11111b")
        else:
            self.listen_btn.config(text="⏸ Пауза", bg="#45475a", fg="#cdd6f4")

    def toggle_listen_button(self):
        new_state = not self._wake_on
        self.set_wake_state(new_state)
        if new_state:
            self.append_text(f"[Фоновое прослушивание включено ({self.settings['name']})]\n\n", "system")
            self._ensure_wake_thread()
        else:
            self.append_text("[Фоновое прослушивание на паузе]\n\n", "system")

    def set_wake_state(self, enabled: bool):
        self._wake_on = enabled
        self.ui(lambda: (self.wake_enabled.set(enabled), self._update_listen_btn()))

    def set_no_wake_state(self, enabled: bool):
        self._no_wake_on = enabled
        self.settings["no_wake_word"] = enabled
        self.save_settings()
        self.ui(lambda: self.no_wake_word.set(enabled))

    def play_earcon(self, kind: str):
        """Non-blocking soft audio earcons ('ack' 520->680Hz, 'error' 320->220Hz) for blind accessibility."""
        if not VOICE_AVAILABLE or self.closing:
            return

        def _tone():
            try:
                sr = 24000
                if kind == "ack":
                    freqs, durs, amp = (520.0, 680.0), (0.060, 0.060), 0.11
                else:
                    freqs, durs, amp = (320.0, 220.0), (0.075, 0.085), 0.13
                parts = []
                for f, d in zip(freqs, durs):
                    n = int(sr * d)
                    t = np.arange(n, dtype=np.float32) / float(sr)
                    wave = np.sin(2.0 * np.pi * f * t) * amp
                    fade = min(int(sr * 0.010), n // 3)
                    if fade > 1:
                        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
                        wave[:fade] *= ramp
                        wave[-fade:] *= ramp[::-1]
                    parts.append(wave)
                pcm = np.concatenate(parts).reshape(-1, 1)
                with sd.OutputStream(samplerate=sr, channels=1, dtype="float32") as st:
                    st.write(pcm)
            except Exception:
                pass

        threading.Thread(target=_tone, daemon=True).start()

    def on_close(self):
        self.closing = True
        self._wake_on = False
        self._vision_on = False
        self.finger_tracking = False
        self.gen_epoch += 1
        self.stop_speaking()
        self.save_json_dict(UI_MAP_FILE, self.ui_map)
        self.save_json_dict(HABITS_FILE, self.habits)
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
        if self._vision_on:
            self._ensure_vision_thread()

    def _ensure_wake_thread(self):
        if not self.wake_thread_running and VOICE_AVAILABLE:
            self.wake_thread_running = True
            threading.Thread(target=self._wake_loop, daemon=True).start()

    def _ensure_vision_thread(self):
        if self._vision_on and not self.vision_thread_running:
            self.vision_thread_running = True
            threading.Thread(target=self._screen_observer_loop, daemon=True).start()

    def _on_mood_change(self):
        self._mood = self.mood_var.get()
        self.settings["mood"] = self._mood
        self.save_settings()

    def get_habits_summary(self) -> str:
        apps = self.habits.get("apps", {})
        if isinstance(apps, dict):
            for bad in [k for k in apps if k.lower() in self._HABIT_BLACKLIST or any(b in k.lower() for b in ("autoupdate", "updater", "screenclippinghost"))]:
                apps.pop(bad, None)
        topics = self.habits.get("topics", {})
        parts = []
        if isinstance(apps, dict) and apps:
            top_apps = sorted(apps.items(), key=lambda kv: kv[1], reverse=True)[:5]
            parts.append("часто используемые программы: " + ", ".join(k for k, _ in top_apps))
        if isinstance(topics, dict) and topics:
            top_topics = sorted(topics.items(), key=lambda kv: kv[1], reverse=True)[:6]
            parts.append("любимые окна и занятия: " + ", ".join(k for k, _ in top_topics))
        return "; ".join(parts)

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
        habits_str = self.get_habits_summary()
        if habits_str:
            prompt += "\nВыученные привычки пользователя по экрану: " + habits_str + "."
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

        if VOICE_AVAILABLE:
            try:
                self._get_piper_voice()
            except Exception:
                pass

        self.ui(lambda: self.status_label.config(text=f"Готова ({self.active_model})", fg="#a6e3a1"))
        is_male = "Мужской" in self.settings.get("voice", "")
        if self.settings.get("first_run", False):
            self.settings["first_run"] = False
            self.save_settings()
            greeting = (
                f"Привет! Я {self.settings['name']}. Голосовое управление уже работает — "
                "можно сразу говорить команды, а имя, голос и настроение менять прямо голосом."
            )
        else:
            greeting = "Готов." if is_male else "Готова."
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

    def load_json_dict(self, path: str) -> dict:
        if not os.path.isfile(path):
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def save_json_dict(self, path: str, data: dict):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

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
                    json.dump(mem[-40:], f, ensure_ascii=False, indent=2)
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
            "no_wake_word": False,
            "first_run": True,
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
        win.title("Меню и настройки")
        win.geometry("460x530")
        win.configure(bg="#1e1e2e")
        win.resizable(False, False)

        tk.Label(win, text="Имя ИИ (слово обращения):", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(12, 2))
        name_entry = tk.Entry(win, bg="#313244", fg="#cdd6f4", insertbackground="#cdd6f4", relief=tk.FLAT, font=("Segoe UI", 10))
        name_entry.insert(0, self.settings.get("name", "Алекса"))
        name_entry.pack(fill=tk.X, padx=16, ipady=4)

        tk.Label(win, text="Офлайн-голос (определяет пол ИИ):", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(10, 2))
        voice_var = tk.StringVar(value=self.settings.get("voice", "Женский (Ирина)"))
        voice_box = ttk.Combobox(win, textvariable=voice_var, values=list(VOICES.keys()), state="readonly", font=("Segoe UI", 10))
        voice_box.pack(fill=tk.X, padx=16)

        tk.Label(win, text="Настроение ИИ:", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(10, 2))
        mood_box = ttk.Combobox(win, textvariable=self.mood_var, values=list(MOODS.keys()), state="readonly", font=("Segoe UI", 10))
        mood_box.pack(fill=tk.X, padx=16)
        mood_box.bind("<<ComboboxSelected>>", lambda _e: self._on_mood_change())

        tk.Label(win, text="Дополнительный характер / инструкции:", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(10, 2))
        extra_entry = tk.Entry(win, bg="#313244", fg="#cdd6f4", insertbackground="#cdd6f4", relief=tk.FLAT, font=("Segoe UI", 10))
        extra_entry.insert(0, self.settings.get("extra_prompt", ""))
        extra_entry.pack(fill=tk.X, padx=16, ipady=4)

        chk_opts = {"bg": "#1e1e2e", "fg": "#cdd6f4", "selectcolor": "#313244", "activebackground": "#1e1e2e", "activeforeground": "#cdd6f4", "font": ("Segoe UI", 9)}
        tk.Checkbutton(win, text="🔊 Озвучка ответов (Голос)", variable=self.tts_enabled, **chk_opts).pack(anchor="w", padx=16, pady=(10, 0))
        tk.Checkbutton(win, text="👁 Зрение по экрану (UIA / OCR)", variable=self.vision_enabled, command=self._ensure_vision_thread, **chk_opts).pack(anchor="w", padx=16, pady=(4, 0))
        tk.Checkbutton(win, text="💬 Слушать команды сразу без имени", variable=self.no_wake_word, command=lambda: self.set_no_wake_state(bool(self.no_wake_word.get())), **chk_opts).pack(anchor="w", padx=16, pady=(4, 0))

        uncensored_var = tk.BooleanVar(value=bool(self.settings.get("uncensored", False)))
        tk.Checkbutton(win, text="Живой разговорный стиль без цензуры и формальностей", variable=uncensored_var, **chk_opts).pack(anchor="w", padx=16, pady=(4, 0))

        tools_row = tk.Frame(win, bg="#1e1e2e")
        tools_row.pack(fill=tk.X, padx=16, pady=(14, 4))
        tk.Button(tools_row, text="📎 Файл в память", command=self.attach_file, bg="#313244", fg="#cdd6f4", relief=tk.FLAT, padx=10, pady=5, font=("Segoe UI", 9), cursor="hand2").pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(tools_row, text="🎨 Фото (Fooocus)", command=self.open_fooocus, bg="#cba6f7", fg="#11111b", relief=tk.FLAT, padx=10, pady=5, font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(tools_row, text="🗑 Очистить чат", command=self.clear_chat, bg="#313244", fg="#cdd6f4", relief=tk.FLAT, padx=10, pady=5, font=("Segoe UI", 9), cursor="hand2").pack(side=tk.LEFT)

        def _save():
            new_name = name_entry.get().strip() or "Алекса"
            self.settings["name"] = new_name
            self.settings["voice"] = voice_var.get()
            self.settings["mood"] = self.mood_var.get()
            self.settings["extra_prompt"] = extra_entry.get().strip()
            self.settings["uncensored"] = bool(uncensored_var.get())
            self.settings["no_wake_word"] = bool(self.no_wake_word.get())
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
            padx=22,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(pady=14)

    def load_history(self):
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
        ctx = []
        i = 0
        recent = list(self.messages[-12:])
        while i < len(recent):
            m = recent[i]
            if i == len(recent) - 1:
                ctx.append({"role": m["role"], "content": m["content"]})
                break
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

    # ---------------- Continuous Screen Vision, Habit Learning & UI Map ----------------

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
        info = {"active_window": "", "active_hwnd": 0, "active_proc": "", "open_windows": [], "items": []}
        try:
            import pygetwindow as gw
            act = gw.getActiveWindow()
            if act and act.title:
                hwnd = int(getattr(act, "_hWnd", 0) or 0)
                info["active_window"] = act.title
                info["active_hwnd"] = hwnd
                info["active_proc"] = _get_hwnd_process_name(hwnd)
            info["open_windows"] = [
                w.title for w in gw.getAllWindows()
                if w.title and w.visible and w.width >= 80 and w.height >= 60
                and "Настольный ИИ" not in w.title and w.title != "Program Manager"
            ][:15]
        except Exception:
            pass

        if pyautogui is None or not os.path.isfile(OCR_SCRIPT):
            return info

        with self._ocr_lock:
            own_box = self._get_own_window_box() if exclude_self else None
            tmp_png = os.path.join(tempfile.gettempdir(), f"alexa_screen_{os.getpid()}_{threading.get_ident()}.png")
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

        self._learn_from_scan(info)
        return info

    def _learn_from_scan(self, scan: dict):
        """Learn UI button coordinates & chat-input positions per application from every OCR scan."""
        hwnd = scan.get("active_hwnd", 0)
        proc = scan.get("active_proc", "")
        title = (scan.get("active_window") or "").strip()
        if not title or "Настольный ИИ" in title or title == "Program Manager":
            return

        app_key = proc or title.split(" - ")[-1].strip().lower()[:40]
        if not app_key:
            return

        rect = _get_window_rect(hwnd)
        app_map = self.ui_map.setdefault(app_key, {})
        now = time.time()

        for it in scan.get("items", []):
            txt = it.get("text", "").strip()
            if not txt or len(txt) > 55:
                continue
            x, y = it["x"], it["y"]
            rx, ry = 0.5, 0.5
            if rect:
                lx, ty, rw, rh = rect
                if not (lx <= x <= lx + rw and ty <= y <= ty + rh):
                    continue
                rx = round((x - lx) / max(rw, 1), 4)
                ry = round((y - ty) / max(rh, 1), 4)

            key_low = txt.lower()
            app_map[key_low] = {"text": txt, "x": x, "y": y, "rx": rx, "ry": ry, "ts": now}

            # Detect and permanently memorize chat input box location in this app!
            if any(h in key_low for h in CHAT_INPUT_HINTS) and ry > 0.35:
                app_map["__chat_input__"] = {"text": txt, "x": x, "y": y, "rx": rx, "ry": ry, "ts": now}

        # Cap map size per app to 120 freshest elements
        if len(app_map) > 125:
            keep = sorted(app_map.items(), key=lambda kv: kv[1].get("ts", 0) if isinstance(kv[1], dict) else 0, reverse=True)[:115]
            chat_entry = app_map.get("__chat_input__")
            app_map = dict(keep)
            if chat_entry:
                app_map["__chat_input__"] = chat_entry
            self.ui_map[app_key] = app_map

        self.latest_screen_cache = {"ts": now, "hwnd": hwnd, "app_key": app_key, "scan": scan}

    _HABIT_BLACKLIST = (
        "explorer", "searchhost", "shellexperiencehost", "applicationframehost",
        "autoupdate", "updater", "screenclippinghost", "textinputhost", "lockapp",
        "dllhost", "conhost", "consent", "taskmgr",
    )

    def _record_user_habit(self, proc_name: str, win_title: str):
        """Learn which apps, sites, chats, and games the user loves (filtered against system/updater processes)."""
        if not win_title or "Настольный ИИ" in win_title or win_title in ("Program Manager", "Windows Input Experience"):
            return
        clean_app = os.path.splitext(proc_name)[0].lower() if proc_name else ""
        if clean_app and (clean_app in self._HABIT_BLACKLIST or any(b in clean_app for b in ("autoupdate", "updater", "screenclippinghost"))):
            return

        apps = self.habits.setdefault("apps", {})
        topics = self.habits.setdefault("topics", {})
        if clean_app:
            apps[clean_app] = int(apps.get(clean_app, 0)) + 1

        topic = win_title.strip()
        for suffix in (" - Google Chrome", " — Mozilla Firefox", " - Microsoft Edge", " - Discord", " - Antigravity"):
            if topic.endswith(suffix):
                topic = topic[: -len(suffix)].strip()
        topic = re.sub(r"^\(\d+\)\s*", "", topic)[:50].strip()
        if len(topic) >= 3 and topic.lower() not in ("новая вкладка", "new tab", "без имени"):
            topics[topic] = int(topics.get(topic, 0)) + 1
            if len(topics) > 50:
                top_k = dict(sorted(topics.items(), key=lambda kv: kv[1], reverse=True)[:40])
                self.habits["topics"] = top_k

    def _uia_scan_elements(self, hwnd: int, max_nodes: int = 400, timeout_sec: float = 0.50) -> list[UIElement]:
        """BFS Windows UI Automation scan (depth < 14, max_nodes=400) reaching buttons inside Chrome, Discord, Telegram & Electron."""
        if not UIA_AVAILABLE or not hwnd:
            return []
        interactive_types = {
            "ButtonControl", "MenuItemControl", "TabItemControl", "HyperlinkControl",
            "EditControl", "DocumentControl", "ComboBoxControl", "CheckBoxControl",
            "RadioButtonControl", "ListItemControl", "SplitButtonControl",
        }
        results: list[UIElement] = []
        deadline = time.time() + timeout_sec
        try:
            with uia.UIAutomationInitializerInThread():
                root_ctrl = uia.ControlFromHandle(int(hwnd))
                if not root_ctrl:
                    return []
                bfs_queue = collections.deque([(root_ctrl, 0)])
                visited = 0
                while bfs_queue and visited < max_nodes and time.time() < deadline:
                    ctrl, depth = bfs_queue.popleft()
                    visited += 1
                    try:
                        ctype = ctrl.ControlTypeName
                        if ctype in interactive_types:
                            name = (ctrl.Name or "").strip()
                            if not name and ctype in ("EditControl", "DocumentControl"):
                                name = (ctrl.AutomationId or "поле ввода").strip()
                            if name and len(name) <= 80:
                                rect = ctrl.BoundingRectangle
                                w = rect.right - rect.left
                                h = rect.bottom - rect.top
                                if w >= 8 and h >= 8:
                                    cx = int(rect.left + w // 2)
                                    cy = int(rect.top + h // 2)
                                    results.append(
                                        UIElement(
                                            name=name,
                                            x=cx,
                                            y=cy,
                                            via="uia",
                                            control_type=ctype,
                                            hwnd=int(hwnd),
                                        )
                                    )
                        if depth < 14:
                            children = ctrl.GetChildren()
                            if children:
                                for ch in children:
                                    bfs_queue.append((ch, depth + 1))
                    except Exception:
                        continue
        except Exception:
            pass
        return results

    def _learn_from_uia(self, hwnd: int, proc: str, title: str, elements: list[UIElement]):
        if not title or "Настольный ИИ" in title or title == "Program Manager" or not elements:
            return
        app_key = proc or title.split(" - ")[-1].strip().lower()[:40]
        if not app_key:
            return
        rect = _get_window_rect(hwnd)
        app_map = self.ui_map.setdefault(app_key, {})
        now = time.time()
        for el in elements:
            rx, ry = 0.5, 0.5
            if rect:
                lx, ty, rw, rh = rect
                if lx <= el.x <= lx + rw and ty <= el.y <= ty + rh:
                    rx = round((el.x - lx) / max(rw, 1), 4)
                    ry = round((el.y - ty) / max(rh, 1), 4)
            key_low = el.name.lower()
            app_map[key_low] = {"text": el.name, "x": el.x, "y": el.y, "rx": rx, "ry": ry, "ts": now}
            if el.control_type in ("EditControl", "DocumentControl") and (
                any(h in key_low for h in CHAT_INPUT_HINTS) or ry > 0.45
            ):
                app_map["__chat_input__"] = {"text": el.name, "x": el.x, "y": el.y, "rx": rx, "ry": ry, "ts": now}

    def _screen_observer_loop(self):
        """Event-driven screen buffer: scans UIA on foreground change and records habits only after >=4s dwell time."""
        last_key = (0, "")
        active_since = 0.0
        habit_logged = False
        save_counter = 0
        try:
            while self._vision_on and not self.closing:
                try:
                    user32 = ctypes.windll.user32
                    fg_hwnd = int(user32.GetForegroundWindow() or 0)
                    if fg_hwnd:
                        buf = ctypes.create_unicode_buffer(256)
                        user32.GetWindowTextW(fg_hwnd, buf, 256)
                        title = buf.value.strip()
                        if title and "Настольный ИИ" not in title and title != "Program Manager":
                            self.last_target_hwnd = fg_hwnd
                            cur_key = (fg_hwnd, title)
                            now = time.time()
                            if cur_key != last_key and not self.finger_tracking:
                                last_key = cur_key
                                active_since = now
                                habit_logged = False
                                proc = _get_hwnd_process_name(fg_hwnd)
                                uia_els = self._uia_scan_elements(fg_hwnd)
                                self._learn_from_uia(fg_hwnd, proc, title, uia_els)
                                self.screen_buffer.append(
                                    ScreenEvent(
                                        ts=now,
                                        hwnd=fg_hwnd,
                                        proc=proc,
                                        title=title,
                                        elements=tuple(uia_els[:60]),
                                    )
                                )
                            elif not habit_logged and active_since > 0 and (now - active_since >= 4.0):
                                habit_logged = True
                                proc = _get_hwnd_process_name(fg_hwnd)
                                self._record_user_habit(proc, title)
                                save_counter += 1
                                if save_counter >= 3:
                                    save_counter = 0
                                    self.save_json_dict(UI_MAP_FILE, self.ui_map)
                                    self.save_json_dict(HABITS_FILE, self.habits)
                except Exception:
                    pass
                time.sleep(1.0)
        finally:
            self.vision_thread_running = False

    # ---------------- Smooth Visible Mouse & Win32 Window Engine ----------------

    def _smooth_move_mouse(self, x: int, y: int, duration: float = 0.42):
        """Visibly glide the mouse arrow across the screen to the target coordinates."""
        if pyautogui is None:
            return
        sw, sh = pyautogui.size()
        tx = max(3, min(sw - 4, int(x)))
        ty = max(3, min(sh - 4, int(y)))
        pyautogui.moveTo(tx, ty, duration=duration, tween=pyautogui.easeInOutQuad)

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
                user32.keybd_event(0x12, 0, 0, 0)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                user32.keybd_event(0x12, 0, 2, 0)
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
        try:
            import pygetwindow as gw
            q = (query_name or "").strip().lower()
            win_aliases = {
                "хром": ("chrome", "chrome.exe"),
                "хроме": ("chrome", "chrome.exe"),
                "гугл": ("chrome", "chrome.exe"),
                "гугл хром": ("chrome", "chrome.exe"),
                "google chrome": ("chrome", "chrome.exe"),
                "браузер": ("chrome", "chrome.exe"),
                "браузере": ("chrome", "chrome.exe"),
                "chrome": ("chrome", "chrome.exe"),
                "стим": ("steam", "steam.exe"),
                "стиме": ("steam", "steam.exe"),
                "steam": ("steam", "steam.exe"),
                "телеграм": ("telegram", "telegram.exe"),
                "телеграме": ("telegram", "telegram.exe"),
                "телеграмм": ("telegram", "telegram.exe"),
                "дискорд": ("discord", "discord.exe"),
                "дискорде": ("discord", "discord.exe"),
                "ватсап": ("whatsapp", "whatsapp.exe"),
                "блокнот": ("блокнот", "notepad.exe"),
                "блокноте": ("блокнот", "notepad.exe"),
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

    def _activate_last_or_previous_window(self) -> int:
        user32 = ctypes.windll.user32
        if self.last_target_hwnd and user32.IsWindow(int(self.last_target_hwnd)) and user32.IsWindowVisible(int(self.last_target_hwnd)):
            self._force_foreground_hwnd(self.last_target_hwnd)
            time.sleep(0.12)
            return int(self.last_target_hwnd)
        try:
            import pygetwindow as gw
            act = gw.getActiveWindow()
            if act and "Настольный ИИ" in (act.title or "") and pyautogui:
                pyautogui.hotkey("alt", "tab")
                time.sleep(0.18)
            fg = int(user32.GetForegroundWindow() or 0)
            if fg:
                self.last_target_hwnd = fg
            return fg
        except Exception:
            return 0

    def _score_ocr_item(self, item_text: str, queries: list) -> float:
        cand = item_text.strip()
        c_low = cand.lower()
        c_nospace = re.sub(r"\s+", "", c_low)
        best = 0.0
        for q in queries:
            q_low = q.lower().strip()
            if not q_low:
                continue
            q_ns = re.sub(r"\s+", "", q_low)
            if q_low == c_low or (q_ns and q_ns == c_nospace):
                best = max(best, 1.55)
            elif q_low in c_low or (q_ns and len(q_ns) >= 3 and q_ns in c_nospace):
                best = max(best, 1.15 + (len(q_low) / max(len(c_low), 1)) * 0.25)
            else:
                best = max(
                    best,
                    difflib.SequenceMatcher(None, q_low, c_low).ratio(),
                    difflib.SequenceMatcher(None, q_ns, c_nospace).ratio(),
                )
        return best

    def _find_native_edit(self, hwnd: int) -> int:
        """Find a native Win32 text control (Notepad, WordPad, dialogs) inside the window."""
        if not hwnd:
            return 0
        user32 = ctypes.windll.user32
        for cls in ("Edit", "RichEditD2DPT", "RichEdit20W", "RICHEDIT50W"):
            child = user32.FindWindowExW(int(hwnd), 0, cls, None)
            if child:
                return int(child)
        return 0

    def _insert_text(self, hwnd: int, text: str, send: bool = False) -> bool:
        """Type text into target window. Native edits get verified EM_REPLACESEL; others get clipboard Ctrl+V."""
        user32 = ctypes.windll.user32
        edit = self._find_native_edit(hwnd)
        if edit:
            before = user32.SendMessageW(edit, 0x000E, 0, 0)  # WM_GETTEXTLENGTH
            user32.SendMessageW(edit, 0x00C2, 1, ctypes.c_wchar_p(text))  # EM_REPLACESEL
            after = user32.SendMessageW(edit, 0x000E, 0, 0)
            if send:
                user32.SendMessageW(edit, 0x00C2, 1, ctypes.c_wchar_p("\r\n"))
            return after > before
        import pyperclip
        pyperclip.copy(text)
        time.sleep(0.05)
        pyautogui.hotkey("ctrl", "v")
        if send:
            time.sleep(0.10)
            pyautogui.press("enter")
        return True

    def _find_chat_input_coords(self, hwnd: int):
        """Find chat/message input box coordinates inside target window via UIA EditControl -> OCR -> learned UI map."""
        proc = _get_hwnd_process_name(hwnd)
        if proc in ("notepad.exe", "winword.exe", "excel.exe", "cmd.exe", "powershell.exe", "windowsterminal.exe"):
            return None

        rect = _get_window_rect(hwnd)

        # 1. Windows UI Automation: exact EditControl / DocumentControl bounding rectangle
        uia_els = self._uia_scan_elements(hwnd)
        edit_candidates = []
        for el in uia_els:
            if el.control_type in ("EditControl", "DocumentControl"):
                nl = el.name.lower()
                priority = 2 if any(h in nl for h in CHAT_INPUT_HINTS) else 1
                edit_candidates.append((priority, el.y, el.x))
        if edit_candidates:
            edit_candidates.sort(reverse=True)
            _, ey, ex = edit_candidates[0]
            return (ex, ey)

        # 2. Check fresh/cached OCR items inside this window
        scan = self.latest_screen_cache.get("scan")
        if not scan or (time.time() - self.latest_screen_cache.get("ts", 0) > 4.0) or self.latest_screen_cache.get("hwnd") != hwnd:
            scan = self.scan_screen_ocr(exclude_self=True)

        best_item = None
        best_y = -1
        for it in scan.get("items", []):
            x, y = it["x"], it["y"]
            if rect:
                lx, ty, rw, rh = rect
                if not (lx <= x <= lx + rw and ty + rh * 0.25 <= y <= ty + rh):
                    continue
            tl = it["text"].lower()
            if any(h in tl for h in CHAT_INPUT_HINTS):
                if y > best_y:
                    best_y = y
                    best_item = (x, y)
        if best_item:
            return best_item

        # 3. Check learned UI map for this app's chat input box
        app_map = self.ui_map.get(proc, {})
        learned_chat = app_map.get("__chat_input__")
        if isinstance(learned_chat, dict):
            if rect and "rx" in learned_chat and "ry" in learned_chat:
                lx, ty, rw, rh = rect
                return (int(lx + learned_chat["rx"] * rw), int(ty + learned_chat["ry"] * rh))
            if "x" in learned_chat and "y" in learned_chat:
                return (int(learned_chat["x"]), int(learned_chat["y"]))

        # 4. Smart bottom-center chat bar fallback for dedicated messengers
        if rect and proc in ("telegram.exe", "discord.exe", "whatsapp.exe", "viber.exe"):
            lx, ty, rw, rh = rect
            return (int(lx + rw * 0.62), int(ty + rh - 42))

        return None

    def locate(self, target: str, hwnd: int = 0) -> UIElement | None:
        """Cascade UI locator: Spatial shortcuts -> Windows UI Automation -> Offline OCR -> Learned UI Map."""
        t_clean = (target or "").strip()
        if not t_clean:
            return None
        t_low = t_clean.lower()
        sw, sh = pyautogui.size() if pyautogui else (1920, 1080)
        target_hwnd = int(hwnd or self.last_target_hwnd or ctypes.windll.user32.GetForegroundWindow() or 0)

        # 0. Spatial targets
        if t_low in ("пуск", "меню пуск", "start"):
            return UIElement(name="Меню Пуск", x=24, y=sh - 20, via="spatial", hwnd=target_hwnd)
        if t_low in ("крестик", "закрыть окно"):
            rect = _get_window_rect(target_hwnd)
            cx, cy = (rect[0] + rect[2] - 18, rect[1] + 16) if rect else (sw - 18, 16)
            return UIElement(name="Крестик окна", x=cx, y=cy, via="spatial", hwnd=target_hwnd)
        if t_low in ("поле чата", "поле сообщения", "чат", "ввод сообщения", "написать сообщение"):
            coords = self._find_chat_input_coords(target_hwnd)
            if coords:
                return UIElement(name="Поле чата", x=coords[0], y=coords[1], via="uia", control_type="EditControl", hwnd=target_hwnd)

        queries = [t_low, translit_ru_to_en(t_low)]
        if t_low in UI_SYNONYMS:
            queries.extend(UI_SYNONYMS[t_low])

        # 1. Primary: Windows UI Automation (exact accessible control bounds, works without screenshots!)
        uia_candidates = self._uia_scan_elements(target_hwnd)
        if not uia_candidates and self.screen_buffer and self.screen_buffer[-1].hwnd == target_hwnd:
            uia_candidates = list(self.screen_buffer[-1].elements)
        best_el = None
        best_score = 0.0
        for el in uia_candidates:
            sc = self._score_ocr_item(el.name, queries)
            if sc > best_score:
                best_score = sc
                best_el = UIElement(
                    name=el.name, x=el.x, y=el.y, via="uia",
                    control_type=el.control_type, hwnd=el.hwnd, score=round(sc, 3),
                )
        if best_el and best_score >= 0.72:
            return best_el

        # 2. Fallback: Offline Windows OCR (`screen_ocr.ps1`)
        scan = self.scan_screen_ocr(exclude_self=True)
        for it in scan.get("items", []):
            sc = self._score_ocr_item(it["text"], queries)
            if sc > best_score:
                best_score = sc
                best_el = UIElement(name=it["text"], x=int(it["x"]), y=int(it["y"]), via="ocr", hwnd=target_hwnd, score=round(sc, 3))
        if best_el and best_score >= 0.68:
            return best_el

        # 3. Fallback: Learned UI Map (`ui_map.json`) with window-relative coordinates
        act_proc = _get_hwnd_process_name(target_hwnd) or scan.get("active_proc", "")
        rect = _get_window_rect(target_hwnd)
        app_map = self.ui_map.get(act_proc, {})
        for k_low, entry in app_map.items():
            if k_low.startswith("__") or not isinstance(entry, dict):
                continue
            sc = self._score_ocr_item(entry.get("text", k_low), queries)
            if sc > best_score:
                best_score = sc
                if rect and "rx" in entry and "ry" in entry:
                    ex = int(rect[0] + entry["rx"] * rect[2])
                    ey = int(rect[1] + entry["ry"] * rect[3])
                else:
                    ex, ey = int(entry.get("x", 0)), int(entry.get("y", 0))
                best_el = UIElement(name=entry.get("text", k_low), x=ex, y=ey, via="learned", hwnd=target_hwnd, score=round(sc, 3))
        if best_el and best_score >= 0.68:
            return best_el

        return None

    def execute_tool(self, name: str, args: dict) -> str:
        if not isinstance(args, dict):
            args = {}

        if name == "switch_control_mode":
            mode = str(args.get("mode", "")).lower()
            if mode == "manual":
                self.dictation_mode = False
                self.set_wake_state(False)
                self.finger_tracking = False
                msg = "Включено ручное управление. Голос и жесты отключены."
            elif mode == "gestures":
                self.dictation_mode = False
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

        if name == "write_in_chat":
            if pyautogui is None:
                return "Модуль pyautogui недоступен."
            text = str(args.get("text", "")).strip()
            target_app = str(args.get("target_app", "")).strip()
            send = bool(args.get("send", False))
            if not text:
                return "Не указан текст для ввода в чат."

            target_hwnd = 0
            target_label = "активное окно"
            if target_app:
                win = self._find_target_window(target_app)
                if not win:
                    # Try opening the requested app first!
                    self.execute_tool("open_app", {"name": target_app})
                    win = self._find_target_window(target_app)
                if win:
                    target_hwnd = int(getattr(win, "_hWnd", 0) or 0)
                    self._force_foreground_hwnd(target_hwnd)
                    target_label = win.title
                    time.sleep(0.25)
                else:
                    msg = f"Не удалось найти открытое окно чата '{target_app}'."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg
            else:
                target_hwnd = self._activate_last_or_previous_window()

            # Visibly move mouse arrow to chat input box & click it if detected!
            coords = self._find_chat_input_coords(target_hwnd)
            if coords:
                self._smooth_move_mouse(coords[0], coords[1], duration=0.38)
                pyautogui.click(coords[0], coords[1])
                time.sleep(0.10)

            ok = self._insert_text(target_hwnd, text, send)
            if not ok:
                msg = f"Внимание: не удалось вставить текст в ({target_label})."
            elif send:
                msg = f"Напечатала и отправила в ({target_label}): {text}"
            else:
                msg = f"Напечатала в ({target_label}): {text}"
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "mouse_control":
            if pyautogui is None:
                return "Модуль pyautogui недоступен."
            act = str(args.get("action", "click")).lower()
            px = int(args.get("pixels") or 160)
            sw, sh = pyautogui.size()
            cx, cy = pyautogui.position()

            if act == "move_up":
                self._smooth_move_mouse(cx, cy - px, 0.30)
                msg = "Подвинула мышку вверх."
            elif act == "move_down":
                self._smooth_move_mouse(cx, cy + px, 0.30)
                msg = "Подвинула мышку вниз."
            elif act == "move_left":
                self._smooth_move_mouse(cx - px, cy, 0.30)
                msg = "Подвинула мышку влево."
            elif act == "move_right":
                self._smooth_move_mouse(cx + px, cy, 0.30)
                msg = "Подвинула мышку вправо."
            elif act == "move_center":
                self._smooth_move_mouse(sw // 2, sh // 2, 0.38)
                msg = "Навела мышку в центр экрана."
            elif act == "move_top_right":
                self._smooth_move_mouse(sw - 22, 18, 0.40)
                msg = "Навела мышку в правый верхний угол."
            elif act == "move_chat_box":
                hwnd = self._activate_last_or_previous_window()
                coords = self._find_chat_input_coords(hwnd) or (sw // 2, int(sh * 0.88))
                self._smooth_move_mouse(coords[0], coords[1], 0.40)
                pyautogui.click(coords[0], coords[1])
                msg = "Навела мышку и кликнула в поле чата."
            elif act == "click":
                pyautogui.click()
                msg = "Кликнула мышкой."
            elif act == "double_click":
                pyautogui.doubleClick()
                msg = "Сделала двойной клик."
            elif act == "right_click":
                pyautogui.rightClick()
                msg = "Сделала правый клик."
            elif act == "mouse_down":
                pyautogui.mouseDown()
                msg = "Зажала кнопку мыши."
            elif act == "mouse_up":
                pyautogui.mouseUp()
                msg = "Отпустила кнопку мыши."
            elif act == "scroll_down":
                pyautogui.scroll(-650)
                msg = "Прокрутила вниз."
            elif act == "scroll_up":
                pyautogui.scroll(650)
                msg = "Прокрутила вверх."
            else:
                msg = f"Неизвестное действие мыши: {act}"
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

            existing_win = self._find_target_window(search_key, expected_exe=exp_exe)
            if existing_win:
                self._force_foreground_hwnd(getattr(existing_win, "_hWnd", 0))
                msg = f"Окно {existing_win.title} уже открыто — вывела его на передний план."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            launch_path = self._find_in_app_paths_registry(search_key)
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
                self._wait_and_verify_window("chrome", timeout=1.5)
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
            self.ui(lambda: self.append_text("[Анализирую экран (UI Automation + офлайн OCR)...]\n", "system"))
            hwnd = self._activate_last_or_previous_window()
            uia_els = self._uia_scan_elements(hwnd)
            uia_names = list(dict.fromkeys(f"{e.name} [{e.control_type.replace('Control', '')}]" for e in uia_els))[:30]
            scan = self.scan_screen_ocr(exclude_self=True)
            lines = [it["text"] for it in scan["items"] if it["kind"] == "line"]
            unique_lines = list(dict.fromkeys(lines))[:25]
            report = (
                f"Активное окно: {scan['active_window'] or 'нет'}\n"
                f"Открытые окна: {', '.join(scan['open_windows']) or 'нет'}\n"
                f"Доступные кнопки и элементы (UIA): {', '.join(uia_names) or 'нет'}\n"
                f"Видимый текст (OCR):\n" + ("\n".join(f"- {l}" for l in unique_lines) if unique_lines else "текст не обнаружен")
            )
            return report

        if name == "click_on_screen":
            target = str(args.get("target_text", "")).strip()
            dbl = bool(args.get("double_click", False))
            right = bool(args.get("right_click", False))
            hover_only = bool(args.get("hover_only", False))
            if not target or pyautogui is None:
                return "Не указан элемент на экране."
            self.ui(lambda t=target: self.append_text(f"[Ищу элемент '{t}' (UIA -> OCR) и навожу мышь...]\n", "system"))

            hwnd = self._activate_last_or_previous_window()
            elem = self.locate(target, hwnd=hwnd)

            minimized_self = False
            if elem is None and not self.closing:
                try:
                    self.ui(self.root.iconify)
                    minimized_self = True
                    time.sleep(0.30)
                    elem = self.locate(target, hwnd=hwnd)
                except Exception:
                    pass

            if elem is not None:
                self._smooth_move_mouse(elem.x, elem.y, duration=0.42)
                if not hover_only:
                    if right:
                        pyautogui.rightClick(elem.x, elem.y)
                    elif dbl:
                        pyautogui.doubleClick(elem.x, elem.y)
                    else:
                        pyautogui.click(elem.x, elem.y)
                time.sleep(0.35)
                if minimized_self:
                    self.ui(self.root.deiconify)
                verb = "Навела мышку на" if hover_only else "Навела мышку и нажала на"
                msg = f"{verb} '{elem.name}' ({elem.x}, {elem.y}, источник: {elem.via})."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            if minimized_self:
                self.ui(self.root.deiconify)
            uia_els = self._uia_scan_elements(hwnd)
            avail = list(dict.fromkeys(e.name for e in uia_els))[:15]
            msg = f"Кнопка '{target}' не найдена на экране."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg + f" Доступные элементы окна: {', '.join(avail) or 'не обнаружены'}."

        if name == "window_and_media_control":
            if pyautogui is None:
                return "Модуль pyautogui недоступен."
            action = str(args.get("action", "")).lower()
            target = str(args.get("target", "")).strip()
            val = str(args.get("value", "")).strip()

            if action == "dictation_on":
                self.dictation_mode = True
                self._activate_last_or_previous_window()
                self.ui(lambda: self.status_label.config(text="✍ Режим диктовки активен", fg="#fab387"))
                msg = "Режим диктовки включён. Всё, что вы скажете, будет печататься в активное окно. Скажите 'отправь' для Enter или 'стоп диктовка' для выхода."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            if action == "dictation_off":
                self.dictation_mode = False
                self.ui(lambda: self.status_label.config(text=f"Готова ({self.active_model})", fg="#a6e3a1"))
                msg = "Режим диктовки выключен."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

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
            elif action not in ("volume_up", "volume_down", "mute", "pause_play", "next_track", "prev_track", "minimize_all"):
                self._activate_last_or_previous_window()

            if action == "fullscreen":
                pyautogui.press("f11")
                msg = f"Переключила полноэкранный режим ({target or 'активное окно'})."
            elif action == "maximize":
                pyautogui.hotkey("win", "up")
                msg = "Развернула окно."
            elif action == "minimize":
                pyautogui.hotkey("win", "down")
                msg = "Свернула окно."
            elif action == "minimize_all":
                pyautogui.hotkey("win", "d")
                msg = "Свернула все окна."
            elif action == "snap_left":
                pyautogui.hotkey("win", "left")
                msg = "Прикрепила окно к левой половине экрана."
            elif action == "snap_right":
                pyautogui.hotkey("win", "right")
                msg = "Прикрепила окно к правой половине экрана."
            elif action == "switch_window":
                pyautogui.hotkey("alt", "tab")
                msg = "Переключила окно."
            elif action == "close_tab":
                pyautogui.hotkey("ctrl", "w")
                msg = "Закрыла вкладку."
            elif action == "new_tab":
                pyautogui.hotkey("ctrl", "t")
                msg = "Открыла новую вкладку."
            elif action == "next_tab":
                pyautogui.hotkey("ctrl", "tab")
                msg = "Следующая вкладка."
            elif action == "prev_tab":
                pyautogui.hotkey("ctrl", "shift", "tab")
                msg = "Предыдущая вкладка."
            elif action == "reopen_tab":
                pyautogui.hotkey("ctrl", "shift", "t")
                msg = "Вернула закрытую вкладку."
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
            elif action in ("type_text", "type_and_send"):
                return self.execute_tool("write_in_chat", {"text": val, "target_app": target, "send": action == "type_and_send"})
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

        if name == "remember_fact":
            if args.get("timer_minutes"):
                mins = float(args.get("timer_minutes", 1))
                note = str(args.get("fact") or "Время вышло!").strip()
                msg = f"Поставила таймер на {mins:g} мин: {note}"
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))

                def _timer_fn(sec=max(1.0, mins * 60.0), text_note=note):
                    time.sleep(sec)
                    if not self.closing:
                        self.ui(lambda: self.append_text(f"\n⏰ Напоминание: {text_note}\n\n", "system"))
                        self.enqueue_speech(f"Напоминаю: {text_note}")

                threading.Thread(target=_timer_fn, daemon=True).start()
                return msg

            if args.get("filename"):
                fn = str(args.get("filename", "note.txt")).strip()
                content = str(args.get("file_content") or args.get("fact") or "")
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

            fact = str(args.get("fact", "")).strip()
            self.add_memory(fact)
            msg = f"Запомнила: {fact}"
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        return f"Инструмент {name} не найден."

    # ---------------- Chat, Dictation & Instant Verified Reflexes ----------------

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
        name_low = re.escape(self.settings.get("name", "Алекса").lower())
        pattern = rf"^(?:(?:{name_low}|алекса|алекс|слушай|эй|ну|ну-ка|хорошо|ладно|окей|ок|давай|пожалуйста|плиз|теперь|сейчас)[,!\s]+)+"
        return re.sub(pattern, "", low).strip()

    _RISKY_RE = re.compile(
        r"\b(удали|удалить|очисти корзину|форматир|выключи компьютер|перезагрузи компьютер|оплати|оплатить|купи|купить)\b",
        re.IGNORECASE,
    )

    _WORD_TO_NUM = {
        "1": 1, "один": 1, "первую": 1, "первый": 1, "первое": 1,
        "2": 2, "два": 2, "вторую": 2, "второй": 2, "второе": 2,
        "3": 3, "три": 3, "третью": 3, "третий": 3, "третье": 3,
        "4": 4, "четыре": 4, "четвертую": 4, "четвёртую": 4, "четвертый": 4, "четвёртый": 4,
        "5": 5, "пять": 5, "пятую": 5, "пятый": 5,
        "6": 6, "шесть": 6, "шестую": 6, "шестой": 6,
        "7": 7, "семь": 7, "седьмую": 7, "седьмой": 7,
        "8": 8, "восемь": 8, "восьмую": 8, "восьмой": 8,
        "9": 9, "девять": 9, "девятую": 9, "девятый": 9,
        "10": 10, "десять": 10, "десятую": 10, "десятый": 10,
    }

    _MEDIA_MARKERS = (
        "youtube", "netflix", "twitch", "vlc", "mpc", "potplayer", "kmplayer",
        "kinopoisk", "кинопоиск", "фильм", "сериал", "аниме", "смотреть онлайн",
    )

    _SILENT_MEDIA_TARGETS = {
        "pause_play", "right", "left", "volume_up", "volume_down",
        "mute", "fullscreen", "minimize", "minimize_all",
    }

    def _is_media_or_fullscreen_active(self) -> bool:
        """Detect fullscreen video/game (>=98% screen) or active media/movie window to engage quiet Siri wake-only mode."""
        try:
            user32 = ctypes.windll.user32
            fg = int(user32.GetForegroundWindow() or 0)
            if not fg:
                return False
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(fg, buf, 256)
            title = buf.value.strip()
            if not title or "Настольный ИИ" in title or title in ("Program Manager", "Windows Input Experience"):
                return False
            proc = _get_hwnd_process_name(fg)
            cls_buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(fg, cls_buf, 64)
            if cls_buf.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
                return False

            low_info = f"{title} {proc}".lower()
            if any(m in low_info for m in self._MEDIA_MARKERS):
                return True

            rect = _get_window_rect(fg)
            if rect and pyautogui is not None:
                sw, sh = pyautogui.size()
                if rect[2] >= sw * 0.98 and rect[3] >= sh * 0.98:
                    return True
        except Exception:
            pass
        return False

    def route(self, utt: Utterance) -> Intent:
        """Deterministic Intent Router: maps Utterance -> typed Intent (falling back to source='llm' when needed)."""
        prompt = utt.text.strip()
        low = prompt.lower().strip(" .!?,")
        cmd = self._strip_polite_prefix(low)
        is_risky = bool(self._RISKY_RE.search(cmd))

        # 0a. Sleep / Wake commands ("спи" / "проснись")
        if cmd in ("проснись", "просыпайся", "хватит спать", "включись"):
            return Intent(kind="wake_up")
        if self.sleep_mode:
            return Intent(kind="sleep", target="ignore")
        if cmd in ("спи", "усни", "засыпай", "режим сна"):
            return Intent(kind="sleep", target="enter")

        # 0b. Pending risky confirmation gate ("да" / "отмена")
        if self.pending_risky_intent is not None:
            if cmd in ("да", "подтверждаю", "выполняй", "точно", "давай"):
                return Intent(kind="confirm")
            if cmd in ("нет", "отмена", "отменить", "не надо", "стоп"):
                return Intent(kind="cancel")

        # 1. Live Dictation Mode
        if self.dictation_mode:
            if any(k in cmd for k in ("стоп диктовка", "выключи диктовку", "отключи диктовку", "закончить диктовку", "обычный режим")):
                return Intent(kind="window_media", target="dictation_off")
            return Intent(kind="dictate", text=prompt, target=cmd)

        # 2. Instant Stop
        if cmd in ("стоп", "тихо", "замолчи", "хватит", "пауза голоса", "заткнись"):
            self.pending_chat_target = None
            return Intent(kind="stop")

        # 2b. Follow-up answer to Siri clarification ("Что написать?")
        if self.pending_chat_target is not None:
            if cmd in ("отмена", "не надо", "ничего"):
                self.pending_chat_target = None
                return Intent(kind="cancel")
            target_app = self.pending_chat_target
            self.pending_chat_target = None
            raw_val = prompt
            send_after = False
            if re.search(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", raw_val, flags=re.IGNORECASE):
                raw_val = re.sub(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", "", raw_val, flags=re.IGNORECASE).strip()
                send_after = True
            return Intent(kind="type", target=target_app, text=raw_val, send=send_after, risky=is_risky)

        # 3. Instant Voice Settings (no LLM, auto-saves to settings.json)
        if cmd in ("очисти чат", "очистить чат", "очисти историю чата"):
            return Intent(kind="voice_setting", target="clear_chat")
        if any(k in cmd for k in ("мужской голос", "голос на мужской", "включи мужской голос", "говори мужским голосом")):
            return Intent(kind="voice_setting", target="voice_male")
        if any(k in cmd for k in ("женский голос", "голос на женский", "включи женский голос", "говори женским голосом")):
            return Intent(kind="voice_setting", target="voice_female")
        m_rename = re.match(r"^(?:смени\s+имя\s+на|поменяй\s+имя\s+на|теперь\s+тебя\s+зовут|тебя\s+зовут)\s+([а-яa-zё0-9\-]{2,25})$", cmd)
        if m_rename:
            return Intent(kind="voice_setting", target="rename", text=m_rename.group(1).strip().capitalize())
        for mood_key, stems in (
            ("Дружелюбная", ("дружелюбн",)),
            ("Весёлая", ("весел", "весёл")),
            ("Саркастичная", ("саркастичн", "ироничн")),
            ("Задумчивая", ("задумчив", "спокойн")),
        ):
            if (cmd.startswith("будь ") or "настроение" in cmd) and any(st in cmd for st in stems):
                return Intent(kind="voice_setting", target="mood", text=mood_key)
        if any(k in cmd for k in ("только по имени", "откликайся только по имени", "режим по имени")):
            return Intent(kind="voice_setting", target="wake_by_name")
        if any(k in cmd for k in ("без имени", "откликайся без имени", "режим без имени")):
            return Intent(kind="voice_setting", target="wake_no_name")

        # 4. Blind Accessibility: Numbered screen elements ("перечисли кнопки", "что на экране" & "нажми <номер>")
        if any(k in cmd for k in ("перечисли кнопки", "озвучь кнопки", "какие кнопки", "что на экране", "прочитай кнопки", "список кнопок")):
            return Intent(kind="list_buttons")
        m_num_click = re.match(r"^(?:нажми|кликни|выбери)(?:\s+кнопку|\s+номер|\s+пункт)?\s+(\d{1,2}|один|два|три|четыре|пять|шесть|семь|восемь|девять|десять|перв\w+|втор\w+|трет\w+|четверт\w+|четвёрт\w+|пят\w+|шест\w+|седьм\w+|восьм\w+|девят\w+|десят\w+)$", cmd)
        if m_num_click:
            tok = m_num_click.group(1).lower()
            idx = self._WORD_TO_NUM.get(tok)
            if idx is None and tok.isdigit():
                idx = int(tok)
            if idx is not None and 1 <= idx <= 10:
                return Intent(kind="click_numbered", target=str(idx))

        # 5. Dictation on
        if any(k in cmd for k in ("включи диктовку", "включить диктовку", "режим диктовки", "начни диктовку")):
            return Intent(kind="window_media", target="dictation_on")

        # 6. Control Mode switches
        if low.count(",") <= 1:
            if "ручное управление" in cmd:
                return Intent(kind="mode", target="manual")
            if any(k in cmd for k in ("выключи управление голосом", "отключи управление голосом", "выключи голосовое управление", "отключи голосовое управление", "выключи голос", "отключи голос")):
                return Intent(kind="mode", target="voice_off")
            if any(k in cmd for k in (
                "полное управление голосом", "включи управление голосом", "включить голосовое управление",
                "включи голосовое управление", "включение голосового управления", "управление голосом", "голосовое управление",
            )):
                return Intent(kind="mode", target="voice")
            if any(k in cmd for k in ("выключи жесты", "отключи жесты", "отключить управление жестами", "выключить управление жестами", "хватит следить", "останови жесты")):
                return Intent(kind="mode", target="gestures_off")
            if any(k in cmd for k in ("управление жестами", "включи жесты", "включить управление жестами", "следи за пальцем", "следи за рукой")):
                return Intent(kind="mode", target="gestures")

        # 7. Focus / select window
        m_focus = re.match(r"^(?:выбери|выбрать|переключи(?:сь)?\s+на|активируй)\s+(?:окно\s+|программу\s+|приложение\s+|чат\s+)?([а-яa-z0-9\s._-]{2,40})$", cmd)
        if m_focus:
            return Intent(kind="focus_window", target=m_focus.group(1).strip())

        # 8. Targeted chat typing (+ Siri clarification when message text is omitted!)
        m_empty_chat = re.match(
            r"^(?:напиши|отправь(?:\s+сообщение)?)(?:\s+в\s+(телеграм[е]?|дискорд[е]?|хром[е]?|браузер[е]?|антигравити|блокнот[е]?|стим[е]?|ватсап[е]?|чат[е]?))?$",
            cmd,
        )
        if m_empty_chat:
            app_t = (m_empty_chat.group(1) or "").strip()
            if app_t in ("чат", "чате"):
                app_t = ""
            return Intent(kind="ask_clarify", target=app_t, text="Что написать?")

        m_chat_app = re.match(
            r"^(?:напиши|отправь(?:\s+сообщение)?)\s+в\s+(телеграм[е]?|дискорд[е]?|хром[е]?|браузер[е]?|антигравити|блокнот[е]?|стим[е]?|ватсап[е]?)\s+(.+)$",
            cmd,
        )
        if m_chat_app:
            app_target = m_chat_app.group(1).strip()
            raw_val = m_chat_app.group(2).strip()
            send_after = cmd.startswith("отправь")
            if re.search(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", raw_val):
                raw_val = re.sub(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", "", raw_val).strip()
                send_after = True
            return Intent(kind="type", target=app_target, text=raw_val, send=send_after, risky=is_risky)

        m_type = re.match(r"^(?:напиши(?:\s+в\s+чат[е]?|\s+сообщение|\s+текст)?|напечатай(?:\s+текст)?|введи\s+текст|отправь\s+в\s+чат[е]?)\s+(.+)$", cmd)
        if m_type:
            raw_val = m_type.group(1).strip()
            send_after = cmd.startswith("отправь")
            if re.search(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", raw_val):
                raw_val = re.sub(r"\s+и\s+(?:отправь|нажми\s+энтер|нажми\s+enter)$", "", raw_val).strip()
                send_after = True
            return Intent(kind="type", text=raw_val, send=send_after, risky=is_risky)

        # 9. Quick 1-2 word media, mouse & window reflexes (checked BEFORE generic click/close regexes)
        quick_map = {
            "пауза": ("window_media", "pause_play"),
            "продолжи": ("window_media", "pause_play"),
            "продолжай": ("window_media", "pause_play"),
            "плей": ("window_media", "pause_play"),
            "вперёд": ("key", "right"),
            "вперед": ("key", "right"),
            "перемотай вперёд": ("key", "right"),
            "перемотай вперед": ("key", "right"),
            "назад": ("key", "left"),
            "перемотай назад": ("key", "left"),
            "сверни": ("window_media", "minimize"),
            "сверни окно": ("window_media", "minimize"),
            "закрой": ("close_app", "окно"),
            "мышь вверх": ("mouse", "move_up"),
            "мышку вверх": ("mouse", "move_up"),
            "мышь вниз": ("mouse", "move_down"),
            "мышку вниз": ("mouse", "move_down"),
            "мышь влево": ("mouse", "move_left"),
            "мышку влево": ("mouse", "move_left"),
            "мышь вправо": ("mouse", "move_right"),
            "мышку вправо": ("mouse", "move_right"),
            "мышь в центр": ("mouse", "move_center"),
            "клик": ("mouse", "click"),
            "кликни мышкой": ("mouse", "click"),
            "двойной клик": ("mouse", "double_click"),
            "правый клик": ("mouse", "right_click"),
            "зажми мышку": ("mouse", "mouse_down"),
            "отпусти мышку": ("mouse", "mouse_up"),
            "прокрути вниз": ("mouse", "scroll_down"),
            "листай вниз": ("mouse", "scroll_down"),
            "прокрути вверх": ("mouse", "scroll_up"),
            "листай вверх": ("mouse", "scroll_up"),
            "громче": ("window_media", "volume_up"),
            "сделай громче": ("window_media", "volume_up"),
            "тише": ("window_media", "volume_down"),
            "сделай тише": ("window_media", "volume_down"),
            "выключи звук": ("window_media", "mute"),
            "включи звук": ("window_media", "mute"),
            "без звука": ("window_media", "mute"),
            "сверни все окна": ("window_media", "minimize_all"),
            "покажи рабочий стол": ("window_media", "minimize_all"),
            "закрой вкладку": ("window_media", "close_tab"),
            "новая вкладка": ("window_media", "new_tab"),
            "следующая вкладка": ("window_media", "next_tab"),
            "предыдущая вкладка": ("window_media", "prev_tab"),
            "верни вкладку": ("window_media", "reopen_tab"),
            "на весь экран": ("window_media", "fullscreen"),
            "полноэкранный режим": ("window_media", "fullscreen"),
            "нажми энтер": ("key", "enter"),
            "отправь": ("key", "enter"),
        }
        if cmd in quick_map:
            k_type, k_target = quick_map[cmd]
            return Intent(kind=k_type, target=k_target)

        # 10. Screen click / hover (UIA -> OCR -> Learned)
        m_click = re.match(r"^(?:нажми|кликни|щёлкни)(?:\s+мышкой)?(?:\s+на|\s+по)?(?:\s+кнопк[уе]|\s+надпис[ьи]|\s+ссылк[уе])?\s+(.+)$", cmd)
        if m_click and not any(k in cmd for k in ("клавиш", "энтер", "enter", "пробел", "эскейп")):
            target_btn = m_click.group(1).strip(" \"'«»")
            if target_btn and target_btn not in ("мышкой", "правой кнопкой", "дважды"):
                return Intent(kind="click", target=target_btn, risky=is_risky)

        m_hover = re.match(r"^(?:наведи(?:\s+мышку|\s+мышь|\s+стрелку)?\s+на)\s+(.+)$", cmd)
        if m_hover:
            return Intent(kind="hover", target=m_hover.group(1).strip(" \"'«»"))

        # 11. Open / close app
        m_direct_open = re.match(r"^(?:открой|открыть|открывай|запусти|запустить)\s+(?:пожалуйста\s+)?(?:приложение\s+|программу\s+|браузер\s+)?([а-яa-z0-9\s._-]{2,35})$", cmd)
        if m_direct_open and not any(w in cmd for w in ("сайт", "истори", "ютуб", "youtube", "вкладк", "файл", "папк", "экран", "сериал", "видео")):
            return Intent(kind="open_app", target=m_direct_open.group(1).strip())

        m_direct_close = re.match(r"^(?:закрой|закрыть|закрывай)\s+(?:пожалуйста\s+)?(?:приложение\s+|программу\s+)?([а-яa-z0-9\s._-]{2,35})$", cmd)
        if m_direct_close and "вкладк" not in cmd:
            return Intent(kind="close_app", target=m_direct_close.group(1).strip(), risky=is_risky)

        return Intent(kind="chat", text=prompt, risky=is_risky, source="llm")

    def execute(self, it: Intent, confirmed: bool = False) -> ActionResult:
        """Safe Executor: enforces voice confirmation on risky intents and verifies post-action truth."""
        if it.kind == "wake_up":
            self.sleep_mode = False
            self.active_dialog_until = time.time() + 5.5
            self.ui(lambda: self.status_label.config(text=f"Готова ({self.active_model})", fg="#a6e3a1"))
            msg = "Я здесь."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return ActionResult(ok=True, spoken=msg)

        if it.kind == "sleep":
            if it.target == "enter":
                self.sleep_mode = True
                self.active_dialog_until = 0.0
                self.ui(lambda: self.status_label.config(text="😴 Сплю (скажите «проснись»)", fg="#9399b2"))
                msg = "Засыпаю."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return ActionResult(ok=True, spoken=msg)
            return ActionResult(ok=True, spoken="")

        if it.kind == "ask_clarify":
            self.pending_chat_target = it.target
            self.active_dialog_until = time.time() + 6.5
            msg = it.text or "Что написать?"
            self.ui(lambda m=msg: (self.append_text("ИИ: ", "ai"), self.append_text(m + "\n\n")))
            return ActionResult(ok=True, spoken=msg)

        if it.kind == "cancel":
            self.pending_risky_intent = None
            self.pending_chat_target = None
            msg = "Отменено."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return ActionResult(ok=True, spoken=msg)

        if it.kind == "confirm":
            pending = self.pending_risky_intent
            self.pending_risky_intent = None
            if pending is None:
                return ActionResult(ok=False, spoken="Нет ожидающих подтверждения действий.")
            return self.execute(pending, confirmed=True)

        if it.risky and not confirmed:
            self.pending_risky_intent = it
            desc = it.target or it.text
            msg = f"Подтвердите потенциально опасное действие ({desc}). Скажите 'да' или 'отмена'."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return ActionResult(ok=False, spoken=msg, risky=True)

        if it.kind == "voice_setting":
            if it.target == "clear_chat":
                self.ui(self.clear_chat)
                return ActionResult(ok=True, spoken="Чат очищен.")
            if it.target == "voice_male":
                self.settings["voice"] = "Мужской (Дмитрий)"
                self.save_settings()
                msg = "Голос изменён на мужской."
            elif it.target == "voice_female":
                self.settings["voice"] = "Женский (Ирина)"
                self.save_settings()
                msg = "Голос изменён на женский."
            elif it.target == "rename":
                new_name = it.text or "Алекса"
                self.settings["name"] = new_name
                self.save_settings()
                self.ui(lambda n=new_name: self.root.title(f"{n} — Настольный ИИ"))
                msg = f"Хорошо, теперь меня зовут {new_name}."
            elif it.target == "mood":
                mood_name = it.text if it.text in MOODS else "Дружелюбная"
                self._mood = mood_name
                self.settings["mood"] = mood_name
                self.save_settings()
                self.ui(lambda m=mood_name: self.mood_var.set(m))
                msg = f"Настроение изменено: {mood_name}."
            elif it.target == "wake_by_name":
                self.set_no_wake_state(False)
                msg = f"Теперь слушаю команды только по имени {self.settings.get('name', 'Алекса')}."
            elif it.target == "wake_no_name":
                self.set_no_wake_state(True)
                msg = "Теперь слушаю команды сразу без обращения по имени."
            else:
                return ActionResult(ok=False, spoken="Настройка не распознана.")
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return ActionResult(ok=True, spoken=msg)

        if it.kind == "list_buttons":
            hwnd = self._activate_last_or_previous_window()
            win_title = ""
            if hwnd:
                buf = ctypes.create_unicode_buffer(256)
                ctypes.windll.user32.GetWindowTextW(int(hwnd), buf, 256)
                win_title = buf.value.strip()
            els = self._uia_scan_elements(hwnd)
            seen = set()
            picked: list[UIElement] = []
            for e in els:
                key = e.name.strip().lower()
                if key and key not in seen and len(e.name.strip()) >= 2:
                    seen.add(key)
                    picked.append(e)
                if len(picked) >= 10:
                    break
            if len(picked) < 2:
                scan = self.scan_screen_ocr(exclude_self=True)
                if not win_title:
                    win_title = scan.get("active_window", "")
                for item in scan.get("items", []):
                    if item.get("kind") == "line":
                        key = item["text"].strip().lower()
                        if key and key not in seen and 2 <= len(item["text"].strip()) <= 45:
                            seen.add(key)
                            picked.append(UIElement(name=item["text"].strip(), x=int(item["x"]), y=int(item["y"]), via="ocr", hwnd=hwnd))
                    if len(picked) >= 10:
                        break
            self.numbered_elements = picked
            if not picked:
                msg = f"В окне {win_title or 'на экране'} доступные кнопки не обнаружены."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return ActionResult(ok=False, spoken=msg)
            numbered_str = ", ".join(f"{idx} — {el.name}" for idx, el in enumerate(picked, 1))
            prefix = f"Окно {win_title}. " if win_title else ""
            msg = f"{prefix}Элементы: {numbered_str}. Скажите 'нажми' и номер."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return ActionResult(ok=True, spoken=msg)

        if it.kind == "click_numbered":
            if pyautogui is None:
                return ActionResult(ok=False, spoken="Модуль мыши недоступен.")
            idx = int(it.target) - 1
            if idx < 0 or idx >= len(self.numbered_elements):
                msg = "Сначала скажите 'перечисли кнопки', чтобы пронумеровать элементы окна."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return ActionResult(ok=False, spoken=msg)
            el = self.numbered_elements[idx]
            if el.hwnd:
                self._force_foreground_hwnd(el.hwnd)
                time.sleep(0.08)
            self._smooth_move_mouse(el.x, el.y, duration=0.38)
            pyautogui.click(el.x, el.y)
            msg = f"Нажала {idx + 1} — {el.name}."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return ActionResult(ok=True, spoken=msg, element=el)

        if it.kind == "dictate":
            if pyautogui is None:
                return ActionResult(ok=False, spoken="")
            self._activate_last_or_previous_window()
            cmd = it.target
            if cmd in ("отправь", "отправить", "энтер", "enter", "нажми энтер"):
                pyautogui.press("enter")
                self.ui(lambda: self.append_text("[Диктовка: отправлено (Enter)]\n", "system"))
            elif cmd in ("новая строка", "абзац", "перенос строки"):
                pyautogui.hotkey("shift", "enter")
                self.ui(lambda: self.append_text("[Диктовка: новая строка]\n", "system"))
            elif cmd in ("сотри", "отмени", "удали последнее"):
                pyautogui.hotkey("ctrl", "z")
                self.ui(lambda: self.append_text("[Диктовка: отмена]\n", "system"))
            elif cmd in ("очисти всё", "стереть всё"):
                pyautogui.hotkey("ctrl", "a")
                pyautogui.press("backspace")
                self.ui(lambda: self.append_text("[Диктовка: поле очищено]\n", "system"))
            else:
                self._insert_text(self.last_target_hwnd, " " + it.text)
                self.ui(lambda p=it.text: self.append_text(f"[Диктовка -> чат]: {p}\n", "system"))
            return ActionResult(ok=True, spoken="")

        if it.kind == "mode":
            if it.target == "voice_off":
                self.set_wake_state(False)
                msg = "Голосовое управление выключено."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return ActionResult(ok=True, spoken=msg)
            if it.target == "gestures_off":
                self.finger_tracking = False
                msg = "Управление жестами выключено."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return ActionResult(ok=True, spoken=msg)
            res = self.execute_tool("switch_control_mode", {"mode": it.target})
            return ActionResult(ok=True, spoken=res)

        tool_dispatch = {
            "open_app": ("open_app", {"name": it.target}),
            "close_app": ("close_app", {"name": it.target}),
            "focus_window": ("window_and_media_control", {"action": "focus_window", "target": it.target}),
            "type": ("write_in_chat", {"text": it.text, "target_app": it.target, "send": it.send}),
            "click": ("click_on_screen", {"target_text": it.target, "double_click": it.double_click, "right_click": it.right_click}),
            "hover": ("click_on_screen", {"target_text": it.target, "hover_only": True}),
            "mouse": ("mouse_control", {"action": it.target}),
            "window_media": ("window_and_media_control", {"action": it.target}),
            "key": ("window_and_media_control", {"action": "press_key", "value": it.target}),
        }
        if it.kind in tool_dispatch:
            t_name, t_args = tool_dispatch[it.kind]
            res = self.execute_tool(t_name, t_args)
            ok = not any(err in res.lower() for err in ("не удалось", "не найден", "не нашла", "ошибка", "внимание:"))
            return ActionResult(ok=ok, spoken=res)

        return ActionResult(ok=False, spoken="Неизвестное намерение.")

    def process_user_input(self, prompt: str):
        prompt = prompt.strip()
        if not prompt:
            return
        now = time.time()
        self._handle_utterance(Utterance(text=prompt, confidence=1.0, started_at=now, ended_at=now, during_tts=False, from_voice=False))

    def _handle_utterance(self, utt: Utterance):
        prompt = utt.text.strip()
        if not prompt:
            return

        intent = self.route(utt)
        if intent.kind == "sleep" and intent.target == "ignore":
            return

        media_active = self._is_media_or_fullscreen_active()
        # In movie/fullscreen mode, ignore stray voice phrases that do not match an explicit command!
        if media_active and utt.from_voice and intent.kind == "chat" and not _USER_ACTION_INTENT_RE.search(prompt):
            return

        self.stop_speaking()
        self.gen_epoch += 1
        my_gen_epoch = self.gen_epoch
        my_speech_epoch = self.speech_epoch

        if intent.kind == "stop":
            self.active_dialog_until = 0.0
            self.is_generating = False
            self.send_btn.config(state=tk.NORMAL, text="Отправить")
            self.append_text(f"Вы: {prompt}\n", "user")
            self.append_text("[Озвучка остановлена]\n\n", "system")
            return

        if intent.kind == "dictate":
            self.execute(intent)
            return

        self.play_earcon("ack")
        self.append_text("Вы: ", "user")
        self.append_text(prompt + "\n\n")

        if intent.kind == "chat" and not intent.risky:
            self.messages.append({"role": "user", "content": prompt})
            self.save_history()
            self.is_generating = True
            self.send_btn.config(state=tk.DISABLED, text="Думаю...")
            threading.Thread(target=self.query_ollama, args=(my_gen_epoch, my_speech_epoch, prompt), daemon=True).start()
            return

        self.messages.append({"role": "user", "content": prompt})
        self.is_generating = True
        threading.Thread(target=self._run_safe_intent, args=(intent, my_speech_epoch, media_active), daemon=True).start()

    def _run_safe_intent(self, intent: Intent, speech_ep: int, media_active: bool = False):
        try:
            res = self.execute(intent)
            if not res.ok and not res.risky:
                self.play_earcon("error")

            # Silent execution for fast media/window commands during movie/video/fullscreen playback
            silent_media_cmd = media_active and (
                (intent.kind in ("window_media", "key") and intent.target in self._SILENT_MEDIA_TARGETS)
                or intent.kind == "close_app"
            )
            if res.spoken:
                self.messages.append({"role": "assistant", "content": res.spoken, "tool_turn": True})
                self.save_history()
                if not silent_media_cmd:
                    self.enqueue_speech(res.spoken, speech_ep)
            if not media_active and not self.sleep_mode and intent.kind != "sleep":
                self.active_dialog_until = time.time() + 5.5
        finally:
            self.is_generating = False

    def _extract_inline_tool_calls(self, text: str):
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

    def _get_recent_screen_summary(self) -> str:
        """Build compact summary of the latest ScreenEvent (active window + up to 20 UIA element names) for LLM context."""
        ev = self.screen_buffer[-1] if self.screen_buffer else None
        if ev is None and self.last_target_hwnd:
            buf = ctypes.create_unicode_buffer(256)
            ctypes.windll.user32.GetWindowTextW(int(self.last_target_hwnd), buf, 256)
            title = buf.value.strip()
            if title and "Настольный ИИ" not in title:
                proc = _get_hwnd_process_name(self.last_target_hwnd)
                els = self._uia_scan_elements(self.last_target_hwnd, max_nodes=250, timeout_sec=0.25)
                ev = ScreenEvent(ts=time.time(), hwnd=self.last_target_hwnd, proc=proc, title=title, elements=tuple(els[:40]))
        if not ev or not ev.title:
            return ""
        names = list(dict.fromkeys(e.name.strip() for e in ev.elements if e.name and len(e.name.strip()) >= 2))[:20]
        btn_part = f" Видимые элементы/кнопки UIA: {', '.join(names)}." if names else ""
        return f"\nКонтекст экрана сейчас: активное окно '{ev.title}' ({ev.proc}).{btn_part}"

    def query_ollama(self, gen_ep: int = None, speech_ep: int = None, user_prompt: str = ""):
        if gen_ep is None:
            gen_ep = self.gen_epoch
        if speech_ep is None:
            speech_ep = self.speech_epoch
        if not user_prompt and self.messages:
            user_prompt = self.messages[-1].get("content", "")

        try:
            sys_prompt = self.build_system_prompt() + self._get_recent_screen_summary()
            working_msgs = [{"role": "system", "content": sys_prompt}] + self._build_llm_context_messages()
            retried_hallucination = False
            user_wanted_action = bool(_USER_ACTION_INTENT_RE.search(user_prompt))

            for _step in range(3):
                if self.closing or gen_ep != self.gen_epoch:
                    return

                # Stream plain conversational replies sentence-by-sentence; use non-stream when executing/retrying tools
                use_stream = (not user_wanted_action) and (not retried_hallucination) and (_step == 0)

                payload = json.dumps({
                    "model": self.active_model,
                    "messages": working_msgs,
                    "tools": AGENT_TOOLS,
                    "stream": use_stream,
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

                tool_calls = []
                raw_reply = ""
                streamed_ui_started = False
                streamed_spoken_any = False

                if use_stream:
                    speech_buf = ""
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        for raw_line in resp:
                            if self.closing or gen_ep != self.gen_epoch:
                                return
                            line_str = raw_line.decode("utf-8", errors="ignore").strip()
                            if not line_str:
                                continue
                            chunk = json.loads(line_str)
                            c_msg = chunk.get("message", {})
                            if c_msg.get("tool_calls"):
                                tool_calls.extend(c_msg["tool_calls"])
                            delta = str(c_msg.get("content") or "")
                            if delta:
                                raw_reply += delta
                                if not tool_calls and "[" not in raw_reply and "<tool_call>" not in raw_reply:
                                    if not streamed_ui_started:
                                        streamed_ui_started = True
                                        self.ui(lambda: self.append_text("ИИ: ", "ai"))
                                    self.ui(lambda d=delta: self.append_text(d))
                                    speech_buf += delta
                                    while True:
                                        m_sent = re.search(r"^(.+?[.!?…])(?:\s+|$)(.*)$", speech_buf, flags=re.DOTALL)
                                        if not m_sent:
                                            break
                                        ready_sent = m_sent.group(1).strip()
                                        speech_buf = m_sent.group(2)
                                        if ready_sent and not _FAKE_ACTION_CLAIM_RE.search(ready_sent):
                                            streamed_spoken_any = True
                                            self.enqueue_speech(ready_sent, speech_ep)
                    if streamed_ui_started:
                        self.ui(lambda: self.append_text("\n\n"))
                    if not tool_calls and speech_buf.strip() and "[" not in raw_reply and "<tool_call>" not in raw_reply:
                        rem = speech_buf.strip()
                        if not _FAKE_ACTION_CLAIM_RE.search(rem):
                            streamed_spoken_any = True
                            self.enqueue_speech(rem, speech_ep)
                    raw_reply = raw_reply.strip()
                else:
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
                    is_fake_claim = bool(_FAKE_ACTION_CLAIM_RE.search(reply_text))
                    if _step == 0 and not retried_hallucination and (is_fake_claim or user_wanted_action):
                        retried_hallucination = True
                        if streamed_spoken_any:
                            self.stop_speaking()
                            speech_ep = self.speech_epoch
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
                        self.play_earcon("error")
                        reply_text = "Не удалось выполнить команду автоматически — пожалуйста, назовите кнопку или окно чуть точнее."

                    if reply_text and gen_ep == self.gen_epoch:
                        if not streamed_ui_started:
                            self.ui(lambda r=reply_text: (self.append_text("ИИ: ", "ai"), self.append_text(r + "\n\n")))
                        self.messages.append({"role": "assistant", "content": reply_text, "tool_turn": False})
                        self.save_history()
                        if not streamed_spoken_any:
                            self.enqueue_speech(reply_text, speech_ep)
                    break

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
                    if any(err in tool_result.lower() for err in ("не удалось", "не найден", "не нашла", "ошибка", "внимание:")):
                        self.play_earcon("error")
                    verified_results.append(tool_result.split("\n")[0])
                    working_msgs.append({"role": "tool", "content": tool_result})
                    if fn_name in ("search_web_answer", "inspect_screen") or "не найдена на экране" in tool_result.lower():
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
                self.play_earcon("error")
                self.ui(lambda e=exc: self.append_text(f"\n[Ошибка ИИ: {e}]\n\n", "system"))
        finally:
            if gen_ep == self.gen_epoch:
                self.is_generating = False
                if not self._tts_on and not self.sleep_mode and not self._is_media_or_fullscreen_active():
                    self.active_dialog_until = time.time() + 5.5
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

                    pinch_dist = math.hypot(lm[4].x - lm[8].x, lm[4].y - lm[8].y)
                    if not dragging and pinch_dist < 0.042:
                        pyautogui.mouseDown(_pause=False)
                        dragging = True
                    elif dragging and pinch_dist > 0.068:
                        pyautogui.mouseUp(_pause=False)
                        dragging = False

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

    # ---------------- Seamless Offline Piper TTS & Semantic Echo Protection ----------------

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

    def _synthesize_edge_tts_pcm(self, text: str) -> tuple["np.ndarray", int] | None:
        """Synthesize lifelike Russian neural voice via edge-tts (~2.5s timeout) and decode to float32 PCM via miniaudio."""
        if time.time() < getattr(self, "_edge_tts_retry_after", 0.0):
            return None
        try:
            import edge_tts
            import miniaudio
        except Exception:
            return None

        is_male = "Мужской" in self.settings.get("voice", "")
        edge_voice = "ru-RU-DmitryNeural" if is_male else "ru-RU-SvetlanaNeural"
        mood_cfg = MOODS.get(self._mood, MOODS["Дружелюбная"])
        rate = mood_cfg.get("edge_rate", "+0%")
        pitch = mood_cfg.get("edge_pitch", "+0Hz")

        async def _fetch_mp3() -> bytes:
            comm = edge_tts.Communicate(text, voice=edge_voice, rate=rate, pitch=pitch)
            audio_parts = []
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    audio_parts.append(chunk["data"])
            return b"".join(audio_parts)

        try:
            mp3_bytes = asyncio.run(asyncio.wait_for(_fetch_mp3(), timeout=2.5))
            if not mp3_bytes:
                self._edge_tts_retry_after = time.time() + 60.0
                return None
            decoded = miniaudio.decode(mp3_bytes, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
            pcm = np.frombuffer(decoded.samples, dtype=np.int16).astype(np.float32) / 32768.0
            if len(pcm) == 0:
                return None
            self._edge_tts_retry_after = 0.0
            return pcm, int(decoded.sample_rate)
        except Exception:
            self._edge_tts_retry_after = time.time() + 60.0
            return None

    def _play_pcm_stream(self, pcm: "np.ndarray", sr: int, ep: int, flush_tail: bool = True) -> bool:
        """Play float32 mono PCM through sd.OutputStream with <40ms epoch abort. Returns True if interrupted."""
        step = max(256, int(sr * 0.035))
        interrupted = False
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
            if not interrupted and flush_tail and ep == self.speech_epoch and not self.closing:
                out_stream.write(np.zeros((int(sr * 0.16), 1), dtype=np.float32))
        return interrupted

    def speak_text(self, text: str, ep: int = None):
        """Hybrid TTS: lifelike edge-tts (SvetlanaNeural/DmitryNeural) with seamless offline Piper TTS fallback."""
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
        self.is_speaking = True
        self.speaking_started_at = time.time()
        self.recent_spoken.append((time.time() + 15.0, clean.lower()))
        try:
            # 1. Try lifelike neural voice via edge-tts first (2.5s timeout)
            edge_res = self._synthesize_edge_tts_pcm(clean) if ep == self.speech_epoch else None
            if edge_res is not None and ep == self.speech_epoch and not self.closing:
                pcm, sr = edge_res
                interrupted = self._play_pcm_stream(pcm, sr, ep, flush_tail=True)
            elif ep == self.speech_epoch and not self.closing:
                # 2. Seamless 100% offline Piper TTS fallback
                from piper import SynthesisConfig
                voice = self._get_piper_voice()
                mood_cfg = MOODS.get(self._mood, MOODS["Дружелюбная"])
                syn_cfg = SynthesisConfig(
                    length_scale=mood_cfg["length_scale"],
                    noise_scale=mood_cfg["noise_scale"],
                    noise_w_scale=0.8,
                )
                sr = int(voice.config.sample_rate)
                step = max(256, int(sr * 0.035))
                with sd.OutputStream(samplerate=sr, channels=1, dtype="float32", blocksize=step) as out_stream:
                    wrote_any = False
                    for audio_chunk in voice.synthesize(clean, syn_config=syn_cfg):
                        if ep != self.speech_epoch or self.closing:
                            interrupted = True
                            try:
                                out_stream.abort()
                            except Exception:
                                pass
                            break
                        pcm = np.frombuffer(audio_chunk.audio_int16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                        if len(pcm) == 0:
                            continue
                        wrote_any = True
                        for offset in range(0, len(pcm), step):
                            if ep != self.speech_epoch or self.closing:
                                interrupted = True
                                try:
                                    out_stream.abort()
                                except Exception:
                                    pass
                                break
                            out_stream.write(pcm[offset : offset + step].reshape(-1, 1))
                        if interrupted:
                            break
                    if wrote_any and not interrupted and ep == self.speech_epoch and not self.closing:
                        out_stream.write(np.zeros((int(sr * 0.16), 1), dtype=np.float32))
        except Exception as exc:
            self.ui(lambda e=exc: self.append_text(f"[Ошибка голоса: {e}]\n", "system"))
        finally:
            if not interrupted:
                self.mute_mic_until = time.time() + 0.85
            self.recent_spoken.append((time.time(), clean.lower()))
            if ep == self.speech_epoch and self.tts_queue.empty():
                self.is_speaking = False
                if not interrupted and not self.sleep_mode and not self._is_media_or_fullscreen_active():
                    self.active_dialog_until = time.time() + 5.5

    def _extract_non_echo_user_speech(self, heard: str) -> str:
        """Strip any words matching Alexa's own loudspeaker output. Returns '' if heard audio is purely her own voice!"""
        if not heard:
            return ""
        now = time.time()
        active_spoken = [txt for ts, txt in self.recent_spoken if self.is_speaking or (now - ts < 4.5)]
        if not active_spoken:
            return heard.strip()

        heard_low = heard.lower().strip()
        # Whole-phrase similarity check
        for sp in active_spoken:
            if difflib.SequenceMatcher(None, heard_low, sp).ratio() >= 0.50:
                return ""

        combined_spoken = " ".join(active_spoken)
        spoken_words = [w for w in re.findall(r"\w+", combined_spoken) if len(w) >= 2]
        if not spoken_words:
            return heard.strip()

        raw_tokens = re.findall(r"\w+", heard)
        non_echo_tokens = []
        echo_count = 0
        for tok in raw_tokens:
            tl = tok.lower()
            if len(tl) <= 2:
                if tl in spoken_words:
                    echo_count += 1
                continue
            # Fuzzy word match catches speaker-distorted Whisper transcriptions ("уголком" vs "google chrome")
            is_word_echo = (tl in spoken_words) or any(
                difflib.SequenceMatcher(None, tl, sw).ratio() >= 0.72 for sw in spoken_words if abs(len(tl) - len(sw)) <= 3
            )
            if is_word_echo:
                echo_count += 1
            else:
                non_echo_tokens.append(tok)

        if not non_echo_tokens:
            return ""
        # If >= 50% of words came from Alexa's own speech and only 1 stray distorted word remained, treat as speaker echo!
        if echo_count > 0 and (echo_count / max(echo_count + len(non_echo_tokens), 1)) >= 0.45 and len(non_echo_tokens) <= 1:
            return ""
        return " ".join(non_echo_tokens).strip()

    def _is_own_echo(self, heard: str) -> bool:
        return self._extract_non_echo_user_speech(heard) == ""

    # ---------------- Offline Whisper Microphone Loop (Zero Self-Interruption + Verified Barge-In) ----------------

    def _is_hallucination(self, text: str) -> bool:
        low = text.lower().strip(" .!?,;-")
        if len(low) < 2:
            return True
        return any(h in low for h in WHISPER_HALLUCINATIONS)

    def _ensure_vad(self):
        if self.vad_model is None and get_vad_model is not None:
            self.vad_model = get_vad_model()
        return self.vad_model

    def _frame_speech_prob(self, block_1024: "np.ndarray") -> float:
        """Compute neural Silero VAD human-speech probability (0..1) on a 1024-sample (64ms @ 16kHz) frame."""
        vad = self._ensure_vad()
        if vad is None:
            peak = float(np.max(np.abs(block_1024)))
            return 0.8 if peak >= 0.015 else 0.0
        try:
            probs = vad(block_1024)
            return float(np.max(probs))
        except Exception:
            return 0.0

    def _record_until_silence(self, max_seconds=18, silence_limit=1.25, vad_start=0.45, vad_continue=0.25):
        """
        Strict echo-free Silero VAD recorder with hysteresis:
        - Completely ignores incoming audio and clears buffers while `self.is_speaking` or `not self.tts_queue.empty()`.
        - Starts recording at `s_prob >= 0.45` and holds speech open down to `s_prob >= 0.25` with `1.25s` silence tail.
        """
        fs = 16000
        block_samples = 1024  # 64ms @ 16kHz (2 x 512 Silero VAD frames)
        block_sec = block_samples / float(fs)
        preroll = collections.deque(maxlen=8)
        speech_chunks = []
        silent_time = 0.0
        heard_speech = False
        started_at = 0.0
        active_voice_frames = 0
        max_blocks = int(max_seconds / block_sec)

        with sd.InputStream(samplerate=fs, channels=1, dtype="float32", blocksize=block_samples) as stream:
            for _ in range(max_blocks):
                if self.closing:
                    return None, 0.0, 0.0
                data, _ = stream.read(block_samples)

                # Full hardware echo lockout while assistant is speaking or queued to speak
                if self.is_speaking or not self.tts_queue.empty():
                    preroll.clear()
                    speech_chunks.clear()
                    heard_speech = False
                    silent_time = 0.0
                    active_voice_frames = 0
                    continue

                # Post-TTS 0.85s reverb tail lockout
                if not heard_speech and time.time() < self.mute_mic_until:
                    preroll.clear()
                    continue

                block_np = np.squeeze(data).copy()
                peak = float(np.max(np.abs(block_np)))
                s_prob = self._frame_speech_prob(block_np) if peak >= 0.004 else 0.0

                # VAD with hysteresis: start >= 0.45, continue >= 0.25
                if not heard_speech:
                    preroll.append(block_np)
                    if s_prob >= vad_start:
                        heard_speech = True
                        started_at = time.time() - (len(preroll) * block_sec)
                        active_voice_frames = 1
                        speech_chunks.extend(preroll)
                        silent_time = 0.0
                else:
                    speech_chunks.append(block_np)
                    if s_prob >= vad_continue:
                        active_voice_frames += 1
                        silent_time = 0.0
                    else:
                        silent_time += block_sec
                        if silent_time >= silence_limit:
                            break

        if not heard_speech or active_voice_frames < 3 or not speech_chunks:
            return None, 0.0, 0.0
        return np.concatenate(speech_chunks), started_at, time.time()

    def _ensure_whisper(self):
        if self.whisper_model is None:
            cuda_loaded = False
            try:
                local_app = os.environ.get("LOCALAPPDATA", "")
                for dll_dir in (
                    os.path.join(local_app, "Programs", "Ollama", "lib", "ollama"),
                    os.path.join(local_app, "Programs", "Ollama", "lib", "ollama", "cuda_v12"),
                ):
                    if os.path.isfile(os.path.join(dll_dir, "cublas64_12.dll")):
                        try:
                            os.add_dll_directory(dll_dir)
                            os.environ["PATH"] = dll_dir + os.pathsep + os.environ.get("PATH", "")
                        except Exception:
                            pass
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    dummy = np.zeros(3200, dtype=np.float32)
                    for model_name in ("large-v3-turbo", "medium", "small"):
                        for ctype in ("int8_float16", "float16", "int8"):
                            try:
                                cand = WhisperModel(model_name, device="cuda", compute_type=ctype)
                                segs, _ = cand.transcribe(dummy, language="ru", beam_size=1, vad_filter=False)
                                list(segs)
                                self.whisper_model = cand
                                self._whisper_on_cuda = True
                                cuda_loaded = True
                                break
                            except Exception:
                                continue
                        if cuda_loaded:
                            break
            except Exception:
                pass
            if not cuda_loaded:
                for cpu_model in ("medium", "small"):
                    try:
                        self.whisper_model = WhisperModel(cpu_model, device="cpu", compute_type="int8", cpu_threads=4)
                        self._whisper_on_cuda = False
                        break
                    except Exception:
                        continue
        return self.whisper_model

    def _transcribe_utterance(self, audio_np, started_at: float = 0.0, ended_at: float = 0.0, from_voice: bool = False) -> Utterance | None:
        if audio_np is None or len(audio_np) == 0:
            return None

        # DC-offset removal + RMS normalization to ~0.08 with safe [-1.0, 1.0] clipping
        audio_np = audio_np.astype(np.float32) - float(np.mean(audio_np))
        rms = float(np.sqrt(np.mean(audio_np * audio_np)))
        if rms > 1e-5:
            audio_np = np.clip(audio_np * min(12.0, 0.08 / rms), -1.0, 1.0).astype(np.float32)

        wm = self._ensure_whisper()
        name_hint = self.settings.get("name", "Алекса")
        prompt_bias = (
            f"{name_hint}, открой Хром, Стим, Дискорд, Телеграм, Блокнот, Антигравити, "
            "нажми, кликни, закрой, сверни, пауза, громче, тише, напиши в чат, перечисли кнопки"
        )
        segments, _ = wm.transcribe(
            audio_np,
            language="ru",
            beam_size=5,
            temperature=0.0,
            vad_filter=False,
            initial_prompt=prompt_bias,
            condition_on_previous_text=False,
            no_speech_threshold=0.60,
        )
        valid_parts = []
        logprobs = []
        for seg in segments:
            if getattr(seg, "no_speech_prob", 0.0) >= 0.62:
                continue
            lp = float(getattr(seg, "avg_logprob", -0.5))
            if lp < -1.35:
                continue
            t = seg.text.strip()
            if t:
                valid_parts.append(t)
                logprobs.append(lp)
        full_text = " ".join(valid_parts).strip()
        if not full_text or self._is_hallucination(full_text):
            return None
        low_ft = full_text.lower()
        if low_ft.count(",") >= 5 and "перечисли кнопки" in low_ft and "антигравити" in low_ft:
            return None
        avg_lp = sum(logprobs) / max(len(logprobs), 1)
        conf = round(min(1.0, max(0.0, math.exp(avg_lp))), 3)
        now = time.time()
        return Utterance(
            text=full_text,
            confidence=conf,
            started_at=started_at or now,
            ended_at=ended_at or now,
            during_tts=False,
            from_voice=from_voice,
        )

    def _transcribe_clean(self, audio_np) -> str:
        utt = self._transcribe_utterance(audio_np)
        return utt.text if utt else ""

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
            audio_np, t_start, t_end = self._record_until_silence(max_seconds=22, silence_limit=1.25)
            if audio_np is None:
                self.ui(lambda: self.append_text("[Тишина — речь не услышана]\n\n", "system"))
                return
            if self.whisper_model is None:
                self.ui(lambda: self.voice_btn.config(text="⏳ Whisper..."))
            utt = self._transcribe_utterance(audio_np, started_at=t_start, ended_at=t_end, from_voice=True)
            if utt is not None:
                self.ui(lambda u=utt: self._handle_utterance(u))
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
                self.ui(lambda: self.append_text("[Загрузка Silero VAD + Whisper...]\n", "system"))
                self._ensure_vad()
                self._ensure_whisper()
                self.ui(lambda: self.append_text(f"[Микрофон активен! Скажите «{self.settings['name']}»...]\n\n", "system"))

            while self._wake_on and not self.closing:
                if self.is_recording or self.is_speaking or not self.tts_queue.empty():
                    time.sleep(0.08)
                    continue
                try:
                    audio_np, t_start, t_end = self._record_until_silence(max_seconds=18, silence_limit=1.25)
                    if not self._wake_on or self.closing:
                        break
                    if audio_np is None:
                        continue

                    utt = self._transcribe_utterance(audio_np, started_at=t_start, ended_at=t_end, from_voice=True)
                    if utt is None or self._is_own_echo(utt.text):
                        continue

                    text = utt.text.strip()
                    lower = text.lower()
                    name_hint = self.settings.get("name", "Алекса")
                    name_low = name_hint.lower()
                    wake_variants = (name_low, "алекса", "alexa", "алекс", "alex")
                    wake_rx = "|".join(re.escape(v) for v in wake_variants)

                    # Sleep mode: ignore everything except "проснись"
                    if self.sleep_mode:
                        if any(w in lower for w in ("проснись", "просыпайся", "хватит спать")):
                            w_utt = Utterance(text="проснись", confidence=utt.confidence, started_at=t_start, ended_at=t_end, from_voice=True)
                            self.ui(lambda u=w_utt: self._handle_utterance(u))
                        continue

                    media_active = self._is_media_or_fullscreen_active()
                    in_siri_dialog = (not media_active) and (
                        self._no_wake_on
                        or (time.time() < self.active_dialog_until)
                        or (self.pending_risky_intent is not None)
                        or (self.pending_chat_target is not None)
                    )

                    if self.dictation_mode or in_siri_dialog:
                        cleaned_cmd = text if self.dictation_mode else re.sub(rf"(?i)^(?:{wake_rx})[,!?.:\s]*", "", text).strip()
                        if cleaned_cmd:
                            final_utt = Utterance(text=cleaned_cmd, confidence=utt.confidence, started_at=t_start, ended_at=t_end, from_voice=True)
                            self.ui(lambda u=final_utt: self._handle_utterance(u))
                        else:
                            # User just called her name -> play ack earcon & open Siri dialog window!
                            self.play_earcon("ack")
                            self.active_dialog_until = time.time() + 6.0
                    elif any(w in lower for w in wake_variants):
                        cmd = re.sub(rf"(?i)^.*?(?:{wake_rx})[,!?.:\s]*", "", text).strip()
                        if cmd:
                            final_utt = Utterance(text=cmd, confidence=utt.confidence, started_at=t_start, ended_at=t_end, from_voice=True)
                            self.ui(lambda u=final_utt: self._handle_utterance(u))
                        else:
                            # Wake-word only ("Алекса!") -> Siri chime + open 6s follow-up window (even if media was playing, allow 1 command? No: per spec do not open active_dialog_until in media mode; prompt manual listen if media_active!)
                            self.play_earcon("ack")
                            if not media_active:
                                self.active_dialog_until = time.time() + 6.0
                            else:
                                self.ui(self.toggle_voice_input)
                except Exception:
                    time.sleep(0.35)
        finally:
            self.wake_thread_running = False


if __name__ == "__main__":
    root = tk.Tk()
    app = LocalAIApp(root)
    root.mainloop()
