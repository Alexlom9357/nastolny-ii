import collections
import ctypes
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

# Safe stdio under pythonw.exe (windowless mode)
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


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OLLAMA_URL = "http://127.0.0.1:11434"
PREFERRED_MODELS = ["qwen2.5:7b", "qwen2.5:3b"]
HISTORY_FILE = os.path.join(BASE_DIR, "chat_history.json")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
MEMORY_FILE = os.path.join(BASE_DIR, "memory.json")
KNOWLEDGE_FILE = os.path.join(BASE_DIR, "knowledge.json")
OCR_SCRIPT = os.path.join(BASE_DIR, "screen_ocr.ps1")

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

# Known Whisper silence/noise hallucinations in Russian
WHISPER_HALLUCINATIONS = (
    "субтитры сделал",
    "субтитры создавал",
    "редактор субтитров",
    "корректор а.егорова",
    "продолжение следует",
    "dimatorzok",
    "спасибо за просмотр",
    "подписывайтесь на канал",
)

BASE_SYSTEM_PROMPT = (
    "Тебя зовут {name}. Ты — умный локальный голосовой ИИ-ассистент и собеседник для Windows, "
    "созданный для полного управления компьютером без рук и помощи людям с ограниченными возможностями. "
    "Отвечай ТОЛЬКО на чистом русском языке (никогда не используй китайские иероглифы). "
    "Когда пользователь просит выполнить действие на ПК, в браузере, с окнами, звуком, текстом или экраном — "
    "вызывай подходящий инструмент (tool) БЕЗ лишней болтовни и БЕЗ вопросов 'что будем делать первым делом?'. "
    "НИКОГДА не пиши инструкции 'откройте сами и нажмите'. "
    "В обычной беседе (когда действие на ПК не требуется) общайся живо, умно и естественно (1-3 предложения, если не просят подробнее)."
)

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Открыть или активировать любую установленную программу, игру или системное окно Windows по названию (Steam, Google Chrome, Telegram, Discord, TikTok Live Studio, Блокнот, Калькулятор, Проводник, Настройки, Диспетчер задач и т.д.).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Название программы или игры"}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Закрыть указанную программу по названию или текущее активное окно.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Название программы (или 'окно' для текущего окна)"}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_browser_search",
            "description": "Открыть сайт, видео на YouTube, музыку в YouTube Music или поиск в Google прямо в браузере.",
            "parameters": {
                "type": "object",
                "properties": {
                    "platform": {
                        "type": "string",
                        "enum": ["youtube", "youtube_music", "google", "url"],
                        "description": "Куда перейти: youtube, youtube_music, google или прямой url",
                    },
                    "query": {"type": "string", "description": "Поисковый запрос или адрес сайта"},
                },
                "required": ["platform", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_browser_history",
            "description": "Найти сериал, видео или сайт в истории браузера Chrome (например, серию на которой остановился) и сразу открыть эту страницу.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Название сериала, видео или сайта для поиска в истории"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web_answer",
            "description": "Найти актуальную информацию в интернете (погода, курс валют/BTC, новости, факты), чтобы ответить пользователю голосом.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковый запрос"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_screen",
            "description": "Сделать захват экрана и прочитать все открытые окна, кнопки и надписи на экране (офлайн-зрение), чтобы понять что сейчас на экране или проверить результат действия.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "На что обратить внимание на экране"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_on_screen",
            "description": "Найти на экране кнопку, ссылку, пункт меню или значок по тексту/названию, навести туда мышку, нажать и проверить что изменилось на экране.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_text": {"type": "string", "description": "Текст кнопки, ссылки или значка на экране"},
                    "double_click": {"type": "boolean", "description": "True если нужен двойной клик (например по ярлыку)"},
                    "right_click": {"type": "boolean", "description": "True если нужен правый клик"},
                },
                "required": ["target_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_and_media_control",
            "description": "Управление окнами, звуком, видео, мышкой и клавиатурой без рук.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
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
                            "press_key",
                        ],
                    },
                    "target": {"type": "string", "description": "Название окна (если нужно применить к конкретному окну, например 'Google Chrome')"},
                    "value": {"type": "string", "description": "Текст для печати (type_text) или клавиша (press_key, например 'enter', 'escape', 'space', 'w')"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_control_mode",
            "description": "Переключить режим управления: 'voice' (полное голосовое управление), 'gestures' (управление жестами/пальцем через камеру), 'manual' (ручное управление — выключить голос и жесты).",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["voice", "gestures", "manual"]}
                },
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_timer",
            "description": "Поставить таймер или голосовое напоминание через указанное количество минут.",
            "parameters": {
                "type": "object",
                "properties": {
                    "minutes": {"type": "number", "description": "Через сколько минут напомнить (можно дробное, например 0.5 для 30 секунд)"},
                    "message": {"type": "string", "description": "О чём напомнить"},
                },
                "required": ["minutes", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_fact",
            "description": "Запомнить важный факт о пользователе в долговременную память.",
            "parameters": {
                "type": "object",
                "properties": {
                    "fact": {"type": "string", "description": "Факт для запоминания"}
                },
                "required": ["fact"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_file",
            "description": "Создать текстовый файл на компьютере (например на рабочем столе).",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Имя файла или полный путь"},
                    "content": {"type": "string", "description": "Содержимое файла"},
                },
                "required": ["filename", "content"],
            },
        },
    },
]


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
        self.mute_mic_until = 0.0
        self.tts_abort = False
        self.finger_tracking = False
        self.wake_thread_running = False

        self.tts_queue = queue.Queue()
        self.piper_voices = {}
        self.whisper_model = None
        self.recent_spoken = collections.deque(maxlen=6)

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
        threading.Thread(target=self._tts_worker, daemon=True).start()
        if auto_start_workers:
            self.root.after(150, self._start_workers)

    def ui(self, fn):
        if self.closing:
            return
        try:
            self.root.after(0, fn)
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
            prompt += " Общайся максимально живо, свободно, по-простому, с разговорным сленгом и без цензуры, как близкий друг."
        mem = self.load_memory()
        if mem:
            prompt += "\nЧто ты помнишь о пользователе: " + "; ".join(mem) + "."
        kb = self.load_knowledge()
        if kb:
            kb_text = "\n".join(f"[{k['name']}]: {k['content']}" for k in kb[-3:])
            prompt += f"\nБаза знаний из загруженных файлов:\n{kb_text}"
        return prompt

    def init_backend(self):
        self.ui(lambda: self.status_label.config(text="Запуск Ollama...", fg="#f9e2af"))
        installed = ensure_ollama_running()
        if installed is None:
            self.ui(lambda: self.status_label.config(text="Ошибка: Ollama не отвечает", fg="#f38ba8"))
            return

        # Pick best installed model (prefer qwen2.5:7b for accurate tool calling)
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
                "messages": [{"role": "user", "content": "привет"}],
                "stream": False,
                "keep_alive": "24h",
                "options": {"num_ctx": 2048, "num_predict": 1},
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{OLLAMA_URL}/api/chat",
                data=warm_payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60):
                pass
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

    def enqueue_speech(self, text: str):
        if self._tts_on and VOICE_AVAILABLE and text and text.strip():
            self.tts_abort = False
            self.tts_queue.put(text.strip())

    def stop_speaking(self):
        self.tts_abort = True
        if VOICE_AVAILABLE:
            try:
                while not self.tts_queue.empty():
                    self.tts_queue.get_nowait()
                    self.tts_queue.task_done()
            except Exception:
                pass
            try:
                sd.stop()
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
                    if role in ("user", "assistant") and isinstance(content, str) and 0 < len(content) < 1500:
                        # Skip old corrupted bracket-tag dumps
                        if content.count("https://www.") > 4:
                            continue
                        self.messages.append({"role": role, "content": content})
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
            {"role": m["role"], "content": m["content"]}
            for m in self.messages
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str) and m["content"].strip()
        ]
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(clean_msgs[-20:], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def attach_file(self):
        if self.is_generating:
            return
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
        self.stop_speaking()
        if self.is_generating:
            return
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
                if w.title and w.visible and "Настольный ИИ" not in w.title and w.title != "Program Manager"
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

    # ---------------- Tool Execution Engine ----------------

    def _force_foreground_hwnd(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        try:
            user32 = ctypes.windll.user32
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            else:
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
            # Press & release virtual Alt key so Windows allows SetForegroundWindow from background process
            user32.keybd_event(0x12, 0, 0, 0)
            user32.SetForegroundWindow(hwnd)
            user32.keybd_event(0x12, 0, 2, 0)
            return True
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

    def _find_target_window(self, query_name: str):
        try:
            import pygetwindow as gw
            q = (query_name or "").strip().lower()
            win_aliases = {
                "хром": "chrome", "гугл": "chrome", "гугл хром": "chrome", "google chrome": "chrome", "браузер": "chrome",
                "стим": "steam", "телеграм": "telegram", "дискорд": "discord",
                "блокнот": "блокнот", "notepad": "блокнот", "ютуб": "youtube",
                "калькулятор": "калькулятор", "calc": "калькулятор",
                "проводник": "проводник", "explorer": "проводник",
            }
            q_mapped = win_aliases.get(q, q)
            words = [w for w in re.split(r"\s+", q_mapped) if len(w) > 2]
            for w in gw.getAllWindows():
                if not w.title or not w.visible or "Настольный ИИ" in w.title or w.title == "Program Manager":
                    continue
                tl = w.title.lower()
                if (q_mapped and q_mapped in tl) or any(wd in tl for wd in words):
                    return w
        except Exception:
            pass
        return None

    def _wait_and_verify_window(self, search_key: str, timeout: float = 4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            w = self._find_target_window(search_key)
            if w is not None:
                self._force_foreground_hwnd(getattr(w, "_hWnd", 0))
                return w
            time.sleep(0.25)
        return None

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
                "блокнот": ("notepad.exe", "блокнот"), "notepad": ("notepad.exe", "блокнот"),
                "калькулятор": ("calc.exe", "калькулятор"), "calc": ("calc.exe", "калькулятор"), "calculator": ("calc.exe", "калькулятор"),
                "проводник": ("explorer.exe", "проводник"), "explorer": ("explorer.exe", "проводник"),
                "диспетчер задач": ("taskmgr.exe", "диспетчер"), "taskmgr": ("taskmgr.exe", "диспетчер"),
                "настройки": ("ms-settings:", "параметры"), "параметры": ("ms-settings:", "параметры"),
                "paint": ("mspaint.exe", "paint"), "пейнт": ("mspaint.exe", "paint"),
                "командная строка": ("cmd.exe", "cmd"), "терминал": ("powershell.exe", "powershell"),
            }
            for k, (exe, verify_key) in builtin_cmds.items():
                if k in low_name:
                    try:
                        os.startfile(exe)
                    except Exception as exc:
                        msg = f"Ошибка запуска {raw_name}: {exc}"
                        self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                        return msg
                    win = self._wait_and_verify_window(verify_key, timeout=3.5)
                    msg = f"Открыла {raw_name}, окно активно на экране." if win else f"Команда запуска {raw_name} отправлена."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg

            aliases = {
                "стим": "steam", "с тем": "steam", "тем": "steam",
                "телеграм": "telegram", "телеграмм": "telegram",
                "дискорд": "discord",
                "хром": "chrome", "гугл хром": "chrome", "браузер": "chrome", "google chrome": "chrome", "гугл": "chrome",
                "тикток": "tiktok", "тик ток": "tiktok",
                "обс": "obs", "блендер": "blender", "роблокс": "roblox",
            }
            search_key = aliases.get(low_name, low_name)
            for k, v in aliases.items():
                if k in low_name:
                    search_key = v
                    break

            # 1. If window is already visibly open on desktop, bring it straight to foreground via Win32!
            existing_win = self._find_target_window(search_key)
            if existing_win:
                self._force_foreground_hwnd(getattr(existing_win, "_hWnd", 0))
                msg = f"Окно {raw_name} уже открыто — вывела его на передний план."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            # 2. Check Windows Registry App Paths (exact path for Chrome, Steam, Edge, etc.)
            launch_path = self._find_in_app_paths_registry(search_key)

            # 3. Otherwise search Start Menu & Desktop shortcuts
            if not launch_path:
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
                                score = difflib.SequenceMatcher(None, search_key, stem).ratio()
                                if search_key in stem:
                                    score += 0.5
                                candidates.append((score, os.path.join(root_dir, fn), fn))
                candidates.sort(key=lambda x: x[0], reverse=True)
                if candidates and candidates[0][0] >= 0.55:
                    launch_path = candidates[0][1]

            if launch_path:
                try:
                    if launch_path.lower().endswith(".exe"):
                        subprocess.Popen([launch_path])
                    else:
                        os.startfile(launch_path)
                except Exception as exc:
                    msg = f"Не удалось запустить {raw_name}: {exc}"
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg

                # Verify that a real visible window actually appeared on screen!
                win = self._wait_and_verify_window(search_key, timeout=4.5)
                if win:
                    msg = f"Открыла {raw_name} — окно активно на экране."
                else:
                    msg = f"Запустила {raw_name}, программа загружается."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg

            msg = f"Не удалось открыть '{raw_name}' — программа не найдена на этом компьютере."
            self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
            return msg

        if name == "close_app":
            raw_name = str(args.get("name", "")).strip().lower()
            close_map = {
                "хром": "chrome.exe", "chrome": "chrome.exe", "браузер": "chrome.exe",
                "стим": "steam.exe", "steam": "steam.exe",
                "телеграм": "Telegram.exe", "telegram": "Telegram.exe",
                "дискорд": "Discord.exe", "discord": "Discord.exe",
                "блокнот": "notepad.exe", "notepad": "notepad.exe",
                "калькулятор": "CalculatorApp.exe",
            }
            for k, proc in close_map.items():
                if k in raw_name:
                    subprocess.run(["taskkill", "/f", "/im", proc], capture_output=True)
                    msg = f"Закрыла {k}."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg
            win = self._find_target_window(raw_name)
            if win:
                try:
                    win.close()
                    msg = f"Закрыла окно {win.title}."
                    self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                    return msg
                except Exception:
                    pass
            if pyautogui and raw_name in ("окно", "текущее окно", "приложение", ""):
                pyautogui.hotkey("alt", "tab")
                time.sleep(0.15)
                pyautogui.hotkey("alt", "f4")
                msg = "Закрыла активное окно."
                self.ui(lambda m=msg: self.append_text(f"[{m}]\n\n", "system"))
                return msg
            return f"Не нашла открытое окно '{raw_name}' для закрытия."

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
            words = [w.lower() for w in re.findall(r"\w+", query) if len(w) > 2 and w.lower() not in ("сериал", "серию", "фильм", "видео", "сайт", "остановился", "остановилась")]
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

            # If not found, our own window might be covering it — briefly minimize & rescan!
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
                time.sleep(0.65)
                after = self.scan_screen_ocr(exclude_self=not minimized_self)
                if minimized_self:
                    self.ui(self.root.deiconify)
                after_lines = list(dict.fromkeys(it["text"] for it in after["items"] if it["kind"] == "line"))[:12]
                msg = f"Нажала на '{best_match['text']}' ({cx}, {cy}). Активное окно после клика: {after['active_window']}."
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

            # Focus target window first if specified (or previous window so we don't act on our own chat window)
            if target:
                win = self._find_target_window(target)
                if win:
                    try:
                        if win.isMinimized:
                            win.restore()
                        win.activate()
                        time.sleep(0.2)
                    except Exception:
                        pass
            elif action in ("fullscreen", "close_tab", "new_tab", "go_back", "refresh", "scroll_down", "scroll_up", "type_text", "press_key"):
                # Switch focus back to the user's previous active window if our app is currently focused
                try:
                    import pygetwindow as gw
                    act = gw.getActiveWindow()
                    if act and "Настольный ИИ" in (act.title or ""):
                        pyautogui.hotkey("alt", "tab")
                        time.sleep(0.2)
                except Exception:
                    pass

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
                    win.maximize()
                else:
                    pyautogui.hotkey("win", "up")
                msg = "Развернула окно."
            elif action == "minimize":
                win = self._find_target_window(target) if target else None
                if win:
                    win.minimize()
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
            elif action == "type_text":
                # Clipboard paste supports full Russian Cyrillic + English instantaneously
                import pyperclip
                pyperclip.copy(val)
                time.sleep(0.05)
                pyautogui.hotkey("ctrl", "v")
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

    # ---------------- Chat & Fast Reflexes ----------------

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

    def process_user_input(self, prompt: str):
        prompt = prompt.strip()
        if not prompt:
            return

        # Always interrupt ongoing TTS immediately when user speaks/sends new input!
        self.stop_speaking()

        low = prompt.lower().strip(" .!?,")
        # Instant 0ms stop/silence command
        if low in ("стоп", "тихо", "замолчи", "хватит", "пауза голоса"):
            self.append_text(f"Вы: {prompt}\n", "user")
            self.append_text("[Озвучка остановлена]\n\n", "system")
            return

        # Instant 0ms mode switches (works even while LLM is busy!)
        if "ручное управление" in low:
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            res = self.execute_tool("switch_control_mode", {"mode": "manual"})
            self.enqueue_speech(res)
            return
        if any(k in low for k in ("выключи управление голосом", "отключи управление голосом", "выключи голосовое управление", "отключи голосовое управление", "выключи голос", "отключи голос")):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.set_wake_state(False)
            self.append_text("[Голосовое управление выключено]\n\n", "system")
            self.enqueue_speech("Голосовое управление выключено.")
            return
        if any(k in low for k in (
            "полное управление голосом", "включи управление голосом", "включить голосовое управление",
            "включи голосовое управление", "включение голосового управления", "клацового управления",
            "гласового управления", "голосвого управления", "управление голосом", "голосовое управление",
        )):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            res = self.execute_tool("switch_control_mode", {"mode": "voice"})
            self.enqueue_speech(res)
            return
        if any(k in low for k in ("выключи жесты", "отключи жесты", "отключить управление жестами", "выключить управление жестами", "хватит следить", "останови жесты")):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.finger_tracking = False
            self.append_text("[Управление жестами выключено]\n\n", "system")
            self.enqueue_speech("Управление жестами выключено.")
            return
        if any(k in low for k in ("управление жестами", "включи жесты", "включить управление жестами", "следи за пальцем", "следи за рукой")):
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            res = self.execute_tool("switch_control_mode", {"mode": "gestures"})
            self.enqueue_speech(res)
            return

        # Fast 0ms verified execution for direct open/close app commands (no LLM hallucination possible!)
        m_direct_open = re.match(r"^(?:открой|открыть|открывай|запусти|запустить)\s+(?:приложение\s+|программу\s+)?([а-яa-z0-9\s._-]{2,35})$", low)
        if m_direct_open and not any(w in low for w in ("сайт", "истори", "ютуб", "youtube", "вкладк", "файл", "папк", "экран", "сериал", "видео")):
            target_app = m_direct_open.group(1).strip()
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.messages.append({"role": "user", "content": prompt})
            threading.Thread(target=self._run_verified_direct_tool, args=("open_app", {"name": target_app}), daemon=True).start()
            return

        m_direct_close = re.match(r"^(?:закрой|закрыть)\s+(?:приложение\s+|программу\s+)?([а-яa-z0-9\s._-]{2,35})$", low)
        if m_direct_close and "вкладк" not in low:
            target_app = m_direct_close.group(1).strip()
            self.append_text("Вы: ", "user")
            self.append_text(prompt + "\n\n")
            self.messages.append({"role": "user", "content": prompt})
            threading.Thread(target=self._run_verified_direct_tool, args=("close_app", {"name": target_app}), daemon=True).start()
            return

        if self.is_generating:
            return

        self.append_text("Вы: ", "user")
        self.append_text(prompt + "\n\n")
        self.messages.append({"role": "user", "content": prompt})
        self.save_history()

        self.is_generating = True
        self.send_btn.config(state=tk.DISABLED, text="Думаю...")
        threading.Thread(target=self.query_ollama, daemon=True).start()

    def _run_verified_direct_tool(self, tool_name: str, tool_args: dict):
        res = self.execute_tool(tool_name, tool_args)
        self.messages.append({"role": "assistant", "content": res})
        self.save_history()
        self.enqueue_speech(res)

    def _extract_inline_tool_calls(self, text: str):
        """Catch inline '[tool_name {...}]' or '<tool_call>{...}</tool_call>' emitted in text by Qwen."""
        valid_names = {t["function"]["name"] for t in AGENT_TOOLS}
        extracted = []
        cleaned = text

        # Pattern 1: [tool_name {"arg": ...}] or [tool_name]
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

        # Pattern 2: <tool_call>{"name": "...", "arguments": {...}}</tool_call>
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

    def query_ollama(self):
        try:
            sys_prompt = self.build_system_prompt()
            working_msgs = [{"role": "system", "content": sys_prompt}] + list(self.messages[-12:])

            for _step in range(3):
                payload = json.dumps({
                    "model": self.active_model,
                    "messages": working_msgs,
                    "tools": AGENT_TOOLS,
                    "stream": False,
                    "keep_alive": "24h",
                    "options": {
                        "num_ctx": 2048,
                        "num_predict": 200,
                        "temperature": 0.2,
                        "repeat_penalty": 1.18,
                    },
                }).encode("utf-8")

                req = urllib.request.Request(
                    f"{OLLAMA_URL}/api/chat",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )

                with urllib.request.urlopen(req, timeout=90) as resp:
                    data = json.loads(resp.read().decode("utf-8"))

                if self.closing:
                    break

                msg_obj = data.get("message", {})
                tool_calls = list(msg_obj.get("tool_calls") or [])
                raw_reply = str(msg_obj.get("content") or "").strip()

                # Also catch any inline '[open_app {"name": ...}]' text calls and strip them from text!
                inline_calls, reply_text = self._extract_inline_tool_calls(raw_reply)
                tool_calls.extend(inline_calls)

                if not tool_calls:
                    if reply_text:
                        self.ui(lambda r=reply_text: (self.append_text("ИИ: ", "ai"), self.append_text(r + "\n\n")))
                        self.messages.append({"role": "assistant", "content": reply_text})
                        self.save_history()
                        for sent in re.split(r"(?<=[.!?])\s+|\n+", reply_text):
                            if sent.strip():
                                self.enqueue_speech(sent.strip())
                    break

                # Execute tools FIRST and speak ONLY verified ground-truth results (critical for blind users!)
                working_msgs.append({"role": "assistant", "content": "", "tool_calls": tool_calls})
                needs_followup_llm = False
                verified_results = []
                for tc in tool_calls:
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
                    if fn_name in ("search_web_answer", "inspect_screen") or "не найден" in tool_result.lower():
                        needs_followup_llm = True

                if not needs_followup_llm:
                    spoken_truth = " ".join(verified_results).strip()
                    if spoken_truth:
                        self.messages.append({"role": "assistant", "content": spoken_truth})
                        self.save_history()
                        self.enqueue_speech(spoken_truth)
                    break

        except Exception as exc:
            self.ui(lambda e=exc: self.append_text(f"\n[Ошибка ИИ: {e}]\n\n", "system"))
        finally:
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
            model_path = os.path.join(BASE_DIR, "voices", "hand_landmarker.task")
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
            margin = 0.12  # 12% margin so fingers comfortably reach all 4 screen corners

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

                    # Map active camera box [margin .. 1-margin] -> [0 .. sw/sh]
                    nx = min(1.0, max(0.0, (lm[8].x - margin) / (1.0 - 2 * margin)))
                    ny = min(1.0, max(0.0, (lm[8].y - margin) / (1.0 - 2 * margin)))
                    tx, ty = nx * sw, ny * sh
                    dist = math.hypot(tx - smooth_x, ty - smooth_y)
                    if dist > 7:
                        alpha = 0.42 if dist > 90 else 0.18
                        smooth_x = smooth_x * (1.0 - alpha) + tx * alpha
                        smooth_y = smooth_y * (1.0 - alpha) + ty * alpha
                        pyautogui.moveTo(int(smooth_x), int(smooth_y), _pause=False)

                    # Pinch Thumb + Index -> Drag & Drop (with hysteresis so it never drops mid-drag)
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

    # ---------------- Offline Piper TTS & Echo Filter ----------------

    def _tts_worker(self):
        while not self.closing:
            try:
                text = self.tts_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if not self.tts_abort and not self.closing:
                    self.speak_text(text)
            finally:
                self.tts_queue.task_done()

    def _get_piper_voice(self):
        from piper import PiperVoice
        voice_label = self.settings.get("voice", "Женский (Ирина)")
        onnx_name = VOICES.get(voice_label, "ru_RU-irina-medium.onnx")
        voice_path = os.path.join(BASE_DIR, "voices", onnx_name)
        if not os.path.isfile(voice_path):
            voice_path = os.path.join(BASE_DIR, "voices", "ru_RU-irina-medium.onnx")
        if voice_path not in self.piper_voices:
            self.piper_voices[voice_path] = PiperVoice.load(voice_path)
        return self.piper_voices[voice_path]

    def speak_text(self, text: str):
        clean = re.sub(r"\[\s*[a-zA-Z_]+(?:\s+\{.*?\})?\s*\]", "", text, flags=re.DOTALL)
        clean = re.sub(r"<tool_call>.*?</tool_call>", "", clean, flags=re.DOTALL)
        clean = re.sub(r"\{[^{}]*\"(?:name|arguments|mode)\"[^{}]*\}", "", clean)
        clean = re.sub(r"https?://\S+", "", clean)
        clean = re.sub(r"[*_`#~<>]", "", clean).strip()
        if not clean or not self._tts_on:
            return

        self.is_speaking = True
        self.recent_spoken.append((time.time(), clean.lower()))
        try:
            from piper import SynthesisConfig
            voice = self._get_piper_voice()
            mood_cfg = MOODS.get(self._mood, MOODS["Дружелюбная"])
            syn_cfg = SynthesisConfig(
                length_scale=mood_cfg["length_scale"],
                noise_scale=mood_cfg["noise_scale"],
                noise_w_scale=0.8,
            )
            chunks = [c.audio_int16_bytes for c in voice.synthesize(clean, syn_config=syn_cfg)]
            if chunks and not self.tts_abort and not self.closing:
                pcm = np.frombuffer(b"".join(chunks), dtype=np.int16).astype(np.float32) / 32768.0
                sr = voice.config.sample_rate
                duration = len(pcm) / float(sr)
                self.recent_spoken.append((time.time() + duration, clean.lower()))
                sd.play(pcm, samplerate=sr)
                t_end = time.time() + duration + 0.05
                while time.time() < t_end:
                    if self.tts_abort or self.closing:
                        sd.stop()
                        break
                    time.sleep(0.04)
        except Exception as exc:
            self.ui(lambda e=exc: self.append_text(f"[Ошибка голоса: {e}]\n", "system"))
        finally:
            self.mute_mic_until = time.time() + 0.45
            self.recent_spoken.append((time.time(), clean.lower()))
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
        if (overlap / len(heard_words)) >= 0.42:
            return True
        # Fuzzy match against each recently spoken phrase (catches distorted speaker echo!)
        for sp in active_spoken:
            if difflib.SequenceMatcher(None, heard_low, sp).ratio() >= 0.52:
                return True
        return False

    # ---------------- Offline Whisper Microphone Loop (with Instant Barge-In) ----------------

    def _is_hallucination(self, text: str) -> bool:
        low = text.lower().strip(" .!?,;-")
        if len(low) < 2:
            return True
        return any(h in low for h in WHISPER_HALLUCINATIONS)

    def _record_until_silence(self, max_seconds=18, silence_limit=1.25, threshold=0.010):
        fs = 16000
        block_sec = 0.12
        block_samples = int(fs * block_sec)
        preroll = collections.deque(maxlen=5)  # 0.60s pre-roll so first letter is never clipped
        speech_chunks = []
        silent_time = 0.0
        heard_speech = False
        barge_hits = 0
        bleed_rms = 0.018
        max_blocks = int(max_seconds / block_sec)

        with sd.InputStream(samplerate=fs, channels=1, dtype="float32", blocksize=block_samples) as stream:
            for _ in range(max_blocks):
                if self.closing:
                    return None
                data, _ = stream.read(block_samples)
                block_np = np.squeeze(data).copy()
                peak = float(np.max(np.abs(block_np)))
                rms = float(np.sqrt(np.mean(block_np * block_np)))

                # STATE 1: Alexa is currently speaking -> discard speaker bleed, listen ONLY for louder user barge-in!
                if self.is_speaking:
                    barge_gate_rms = max(0.038, min(0.11, bleed_rms * 2.25))
                    if rms > barge_gate_rms and peak > 0.095:
                        barge_hits += 1
                        preroll.append(block_np)
                        if barge_hits >= 2:  # 0.24s of loud user voice -> CUT HER SPEECH IMMEDIATELY!
                            self.stop_speaking()
                            self.mute_mic_until = 0.0
                            heard_speech = True
                            speech_chunks.extend(preroll)
                            silent_time = 0.0
                            barge_hits = 0
                    else:
                        barge_hits = 0
                        # Track steady speaker bleed level
                        if 0.004 < rms < 0.075:
                            bleed_rms = bleed_rms * 0.85 + rms * 0.15
                        preroll.clear()
                    continue

                # STATE 2: Room reverb tail (0.45s right after natural end of speech) -> flush echo
                if not heard_speech and time.time() < self.mute_mic_until:
                    preroll.clear()
                    continue

                # STATE 3: Normal clean listening
                if not heard_speech:
                    preroll.append(block_np)
                    if peak >= threshold:
                        heard_speech = True
                        speech_chunks.extend(preroll)
                        silent_time = 0.0
                else:
                    speech_chunks.append(block_np)
                    if peak >= threshold * 0.9:
                        silent_time = 0.0
                    else:
                        silent_time += block_sec
                        if silent_time >= silence_limit:
                            break
        if not heard_speech or not speech_chunks:
            return None
        return np.concatenate(speech_chunks)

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
            audio_np = self._record_until_silence(max_seconds=22, silence_limit=1.6, threshold=0.008)
            if audio_np is None:
                self.ui(lambda: self.append_text("[Тишина — речь не услышана]\n\n", "system"))
                return
            if self.whisper_model is None:
                self.ui(lambda: self.voice_btn.config(text="⏳ Whisper..."))
            wm = self._ensure_whisper()
            name_hint = self.settings.get("name", "Алекса")
            segments, _ = wm.transcribe(
                audio_np,
                language="ru",
                beam_size=1,
                vad_filter=True,
                initial_prompt=f"{name_hint}, привет, открой, закрой, нажми на экране, громче, тише, стоп.",
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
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
                    time.sleep(0.15)
                    continue
                try:
                    audio_np = self._record_until_silence(max_seconds=16, silence_limit=1.4, threshold=0.009)
                    if not self._wake_on or self.closing:
                        break
                    if audio_np is None:
                        continue
                    name_hint = self.settings.get("name", "Алекса")
                    segments, _ = self.whisper_model.transcribe(
                        audio_np,
                        language="ru",
                        beam_size=1,
                        vad_filter=True,
                        initial_prompt=f"{name_hint}, привет, открой, закрой, нажми на экране, история браузера, управление жестами, стоп.",
                    )
                    text = " ".join(seg.text.strip() for seg in segments).strip()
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
                    time.sleep(0.5)
        finally:
            self.wake_thread_running = False


if __name__ == "__main__":
    root = tk.Tk()
    app = LocalAIApp(root)
    root.mainloop()
