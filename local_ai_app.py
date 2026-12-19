import base64
import io
import json
import os
import queue
import re
import subprocess
import sys

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
import threading
import time
import tkinter as tk
from tkinter import filedialog, scrolledtext, ttk
import urllib.error
import urllib.request
import webbrowser

try:
    import numpy as np
    import pyttsx3
    import sounddevice as sd
    from faster_whisper import WhisperModel
    VOICE_AVAILABLE = True
except Exception:
    VOICE_AVAILABLE = False


OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5:3b"
HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat_history.json")
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
MEMORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory.json")
KNOWLEDGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knowledge.json")

VOICES = {
    "Женский (Ксения)": "xenia",
    "Мужской (Айдар)": "aidar",
}

MOODS = {
    "Дружелюбная": {"prompt": "Ты в тёплом, дружелюбном настроении.", "rate": "+8%", "pitch": "+0Hz"},
    "Весёлая": {"prompt": "Ты в очень весёлом, бодром настроении, любишь шутить.", "rate": "+15%", "pitch": "+6Hz"},
    "Саркастичная": {"prompt": "Ты в лёгком саркастичном настроении, отвечаешь с иронией и остроумием.", "rate": "+0%", "pitch": "-4Hz"},
    "Задумчивая": {"prompt": "Ты в спокойном, задумчивом, философском настроении.", "rate": "-6%", "pitch": "-3Hz"},
}

SYSTEM_PROMPT = (
    "Тебя зовут Алекса. Ты — умная, дружелюбная и эрудированная голосовая ИИ-собеседница и помощница для Windows. "
    "Ты отлично разбираешься в науке, философии, технологиях, психологии, истории и повседневной жизни. "
    "Умеешь интересно рассуждать, поддерживать диалог и делиться мыслями. Отвечай живо и ёмко (2-3 предложения, если не просят подробно). "
    "Отвечай ТОЛЬКО на русском языке (никогда не используй китайские иероглифы). "
    "НИКОГДА не пиши пользователю пошаговые инструкции 'открой и нажми' — сразу выполняй действие нужным тегом.\n"
    "У тебя есть инструменты:\n"
    "1. Узнать факт, погоду, курс, новости: [SEARCH: поисковый запрос]\n"
    "2. Открыть любую установленную программу или игру по названию: [OPEN: название_программы]\n"
    "Примеры: [OPEN: Steam], [OPEN: TikTok Live Studio], [OPEN: Telegram], [OPEN: Discord], [OPEN: Chrome]\n"
    "3. Открыть сайт (YouTube, YouTube Music, Google), поиск или системную команду PowerShell: [CMD: start \"https://music.youtube.com\"]\n"
    "4. Посмотреть на экран пользователя (сделать скриншот): [SCREENSHOT]\n"
    "5. Поставить таймер/напоминание: [TIMER: минуты | текст напоминания]\n"
    "6. Запомнить важный факт о пользователе навсегда: [REMEMBER: факт]\n"
    "7. Напечатать текст на клавиатуре в активном окне: [TYPE: текст]\n"
    "8. Управление без рук (скролл, клик, клавиши): используй [CMD: python -c \"import pyautogui; ...\"]\n"
    "Примеры: pyautogui.scroll(-500), pyautogui.scroll(500), pyautogui.press('enter'), pyautogui.hotkey('alt','tab'), pyautogui.click()\n"
    "9. Следить за пальцем через вебкамеру и двигать мышку: [FINGER_MOUSE_ON] и [FINGER_MOUSE_OFF]\n"
    "Примеры:\n"
    "- Открыть YouTube поиск: [CMD: start \"https://www.youtube.com/results?search_query=игры\"]\n"
    "- Открыть Google поиск: [CMD: start \"https://www.google.com/search?q=рецепт\"]\n"
    "- Программы: [CMD: start notepad], [CMD: start calc], [CMD: start explorer], [CMD: start taskmgr], [CMD: start ms-settings:]\n"
    "- Выключить/перезагрузить ПК: [CMD: shutdown /s /t 10] или [CMD: shutdown /r /t 10]\n"
    "- Выключить/включить звук: [CMD: (New-Object -ComObject WScript.Shell).SendKeys([char]173)]\n"
    "- Громче/тише: [CMD: (New-Object -ComObject WScript.Shell).SendKeys([char]175)] / [char]174\n"
    "3. Создать файл на ПК:\n"
    "[WRITE_FILE: полный_путь_к_файлу]\n"
    "содержимое\n"
    "[/WRITE_FILE]\n"
    "Используй теги сразу, когда пользователь просит выполнить действие или найти что-то."
)


def find_ollama_exe():
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidate = os.path.join(local_app, "Programs", "Ollama", "ollama.exe")
    if os.path.isfile(candidate):
        return candidate
    return "ollama"


def is_ollama_running():
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_ollama_running():
    if is_ollama_running():
        return True
    exe = find_ollama_exe()
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    subprocess.Popen(
        [exe, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        startupinfo=startupinfo,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    for _ in range(20):
        time.sleep(0.5)
        if is_ollama_running():
            return True
    return False


class LocalAIApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Алекса — Настольный ИИ")
        self.root.geometry("760x600")
        self.root.configure(bg="#1e1e2e")

        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.is_generating = False
        self.is_recording = False
        self.is_speaking = False
        self.finger_tracking = False
        self.tts_queue = queue.Queue()
        self.silero_model = None
        self.settings = self.load_settings()
        self.root.title(f"{self.settings['name']} — Настольный ИИ")
        threading.Thread(target=self._tts_worker, daemon=True).start()
        self.whisper_model = None
        self.tts_enabled = tk.BooleanVar(value=True)
        self.wake_enabled = tk.BooleanVar(value=True)
        self.no_wake_word = tk.BooleanVar(value=True)

        # Top bar
        top_frame = tk.Frame(root, bg="#181825", pady=8, padx=12)
        top_frame.pack(fill=tk.X)

        self.status_label = tk.Label(
            top_frame,
            text="Запуск Ollama...",
            fg="#f9e2af",
            bg="#181825",
            font=("Segoe UI", 10, "bold"),
        )
        self.status_label.pack(side=tk.LEFT)

        self.mood_var = tk.StringVar(value="Дружелюбная")
        mood_menu = ttk.Combobox(
            top_frame,
            textvariable=self.mood_var,
            values=list(MOODS.keys()),
            state="readonly",
            width=14,
            font=("Segoe UI", 9),
        )
        mood_menu.pack(side=tk.LEFT, padx=(10, 0))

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
        photo_btn.pack(side=tk.RIGHT, padx=(0, 8))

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
        file_btn.pack(side=tk.RIGHT, padx=(0, 8))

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
        settings_btn.pack(side=tk.RIGHT, padx=(0, 8))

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
        tts_check.pack(side=tk.RIGHT, padx=(0, 8))

        wake_check = tk.Checkbutton(
            top_frame,
            text="👂 Ждать 'Алекса'",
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
        wake_check.pack(side=tk.RIGHT, padx=(0, 8))

        no_wake_check = tk.Checkbutton(
            top_frame,
            text="💬 Без 'Алекса'",
            variable=self.no_wake_word,
            bg="#181825",
            fg="#cdd6f4",
            selectcolor="#313244",
            activebackground="#181825",
            activeforeground="#cdd6f4",
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        no_wake_check.pack(side=tk.RIGHT, padx=(0, 8))

        # Input area (pack at bottom first so it's never hidden)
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
        self.input_text.bind("<Shift-Return>", lambda e: None)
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
        threading.Thread(target=self.init_backend, daemon=True).start()
        if VOICE_AVAILABLE and self.wake_enabled.get():
            threading.Thread(target=self._wake_loop, daemon=True).start()

    def init_backend(self):
        ok = ensure_ollama_running()
        if ok:
            self.root.after(0, lambda: self.status_label.config(text=f"Готов ({DEFAULT_MODEL})", fg="#a6e3a1"))
            if self.tts_enabled.get() and VOICE_AVAILABLE:
                self.tts_queue.put(f"{self.settings['name']} готова к работе. Чем могу помочь?")
        else:
            self.root.after(0, lambda: self.status_label.config(text="Ошибка: Ollama не отвечает", fg="#f38ba8"))

    def append_text(self, text, tag=None):
        self.chat_box.config(state=tk.NORMAL)
        if tag:
            self.chat_box.insert(tk.END, text, tag)
        else:
            self.chat_box.insert(tk.END, text)
        self.chat_box.see(tk.END)
        self.chat_box.config(state=tk.DISABLED)

    def open_fooocus(self):
        def _launch():
            fooocus_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Fooocus")
            py_exe = os.path.join(fooocus_dir, ".venv", "Scripts", "python.exe")
            entry = os.path.join(fooocus_dir, "entry_with_update.py")
            if not os.path.isfile(py_exe) or not os.path.isfile(entry):
                self.root.after(0, lambda: self.append_text("\n[Fooocus ещё устанавливается или не найден]\n\n", "system"))
                return
            try:
                with urllib.request.urlopen("http://127.0.0.1:7865", timeout=1) as resp:
                    if resp.status == 200:
                        webbrowser.open("http://127.0.0.1:7865")
                        return
            except Exception:
                pass
            self.root.after(0, lambda: self.append_text("\n[Запускаю генератор фото Fooocus, подождите ~15 сек...]\n\n", "system"))
            subprocess.Popen(
                [py_exe, entry, "--listen", "127.0.0.1", "--port", "7865"],
                cwd=fooocus_dir,
            )
            for _ in range(30):
                time.sleep(1)
                try:
                    with urllib.request.urlopen("http://127.0.0.1:7865", timeout=1) as resp:
                        if resp.status == 200:
                            webbrowser.open("http://127.0.0.1:7865")
                            return
                except Exception:
                    continue

        threading.Thread(target=_launch, daemon=True).start()

    def load_memory(self):
        if not os.path.isfile(MEMORY_FILE):
            return []
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def add_memory(self, fact: str):
        mem = self.load_memory()
        if fact not in mem:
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
        kb.append({"name": name, "content": content[:4000]})
        try:
            with open(KNOWLEDGE_FILE, "w", encoding="utf-8") as f:
                json.dump(kb[-10:], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def load_settings(self):
        defaults = {"name": "Алекса", "voice": "Женский (Светлана)", "extra_prompt": "", "uncensored": False}
        if not os.path.isfile(SETTINGS_FILE):
            return defaults
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            defaults.update(data)
        except Exception:
            pass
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
        win.geometry("420x280")
        win.configure(bg="#1e1e2e")
        win.resizable(False, False)

        tk.Label(win, text="Имя ИИ:", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(14, 2))
        name_entry = tk.Entry(win, bg="#313244", fg="#cdd6f4", insertbackground="#cdd6f4", relief=tk.FLAT, font=("Segoe UI", 10))
        name_entry.insert(0, self.settings.get("name", "Алекса"))
        name_entry.pack(fill=tk.X, padx=16, ipady=4)

        tk.Label(win, text="Голос:", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(12, 2))
        voice_var = tk.StringVar(value=self.settings.get("voice", "Женский (Светлана)"))
        voice_box = ttk.Combobox(win, textvariable=voice_var, values=list(VOICES.keys()), state="readonly", font=("Segoe UI", 10))
        voice_box.pack(fill=tk.X, padx=16)

        tk.Label(win, text="Дополнительный характер / инструкции:", bg="#1e1e2e", fg="#cdd6f4", font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(12, 2))
        extra_entry = tk.Entry(win, bg="#313244", fg="#cdd6f4", insertbackground="#cdd6f4", relief=tk.FLAT, font=("Segoe UI", 10))
        extra_entry.insert(0, self.settings.get("extra_prompt", ""))
        extra_entry.pack(fill=tk.X, padx=16, ipady=4)

        uncensored_var = tk.BooleanVar(value=self.settings.get("uncensored", False))
        tk.Checkbutton(
            win, text="Живой стиль без цензуры (разговорный)", variable=uncensored_var,
            bg="#1e1e2e", fg="#cdd6f4", selectcolor="#313244",
            activebackground="#1e1e2e", activeforeground="#cdd6f4", font=("Segoe UI", 9)
        ).pack(anchor="w", padx=16, pady=(10, 0))

        def _save():
            new_name = name_entry.get().strip() or "Алекса"
            self.settings["name"] = new_name
            self.settings["voice"] = voice_var.get()
            self.settings["extra_prompt"] = extra_entry.get().strip()
            self.settings["uncensored"] = uncensored_var.get()
            self.save_settings()
            self.root.title(f"{new_name} — Настольный ИИ")
            win.destroy()

        tk.Button(
            win, text="Сохранить", command=_save, bg="#a6e3a1", fg="#11111b",
            relief=tk.FLAT, padx=16, pady=6, font=("Segoe UI", 10, "bold"), cursor="hand2"
        ).pack(pady=18)

    def load_history(self):
        if not os.path.isfile(HISTORY_FILE):
            return
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, list) and saved:
                self.messages = saved
                for msg in saved:
                    role = msg.get("role")
                    content = msg.get("content", "")
                    if role == "user":
                        self.append_text("Вы: ", "user")
                        self.append_text(content + "\n\n")
                    elif role == "assistant":
                        self.append_text("ИИ: ", "ai")
                        self.append_text(content + "\n\n")
        except Exception:
            pass

    def save_history(self):
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(self.messages[-40:], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def attach_file(self):
        if self.is_generating:
            return
        path = filedialog.askopenfilename(
            title="Выберите файл для Алекса",
            filetypes=[("Текстовые файлы", "*.txt *.py *.md *.json *.csv *.log"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read(12000)
            name = os.path.basename(path)
            self.add_knowledge(name, content)
            self.append_text(f"[Обучилась по файлу: {name} (сохранено в базу знаний)]\n\n", "system")
            self.messages.append({"role": "user", "content": f"Содержимое файла '{name}':\n```\n{content}\n```\nИзучи и запомни этот файл для моих следующих вопросов."})
            self.save_history()
        except Exception as exc:
            self.append_text(f"[Ошибка чтения файла: {exc}]\n\n", "system")

    def clear_chat(self):
        if self.is_generating:
            return
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.save_history()
        self.chat_box.config(state=tk.NORMAL)
        self.chat_box.delete("1.0", tk.END)
        self.chat_box.config(state=tk.DISABLED)

    def on_enter(self, event):
        if not (event.state & 0x1):  # Shift not pressed
            self.send_message()
            return "break"
        return None

    def send_message(self):
        if self.is_generating:
            return
        prompt = self.input_text.get("1.0", tk.END).strip()
        if not prompt:
            return
        self.input_text.delete("1.0", tk.END)

        self.append_text("Вы: ", "user")
        self.append_text(prompt + "\n\n")
        self.messages.append({"role": "user", "content": prompt})
        self.save_history()

        if VOICE_AVAILABLE:
            try:
                sd.stop()
                while not self.tts_queue.empty():
                    self.tts_queue.get_nowait()
                    self.tts_queue.task_done()
            except Exception:
                pass
        low = prompt.lower()
        if "ручное управление" in low:
            self.wake_enabled.set(False)
            self.execute_agent_actions("[FINGER_MOUSE_OFF]")
            self.append_text("[Режим: Ручное управление (голос и жесты отключены)]\n\n", "system")
            return
        if any(k in low for k in ("выключи управление голосом", "отключи управление голосом", "выключи голосовое управление", "отключи голосовое управление", "выключи голос", "отключи голос")):
            self.wake_enabled.set(False)
            self.append_text("[Голосовое управление выключено]\n\n", "system")
            return
        if any(k in low for k in ("полное управление голосом", "включи управление голосом", "управление голосом", "голосовое управление")):
            self.execute_agent_actions("[FINGER_MOUSE_OFF]")
            self.no_wake_word.set(True)
            if not self.wake_enabled.get():
                self.wake_enabled.set(True)
                self.toggle_wake_word()
            self.append_text("[Режим: Полное управление голосом]\n\n", "system")
            return
        if any(k in low for k in ("выключи жесты", "отключи жесты", "отключить управление жестами", "выключить управление жестами", "хватит следить", "останови жесты")):
            self.execute_agent_actions("[FINGER_MOUSE_OFF]")
            return
        if any(k in low for k in ("управление жестами", "включи жесты", "следи за пальцем", "следи за рукой")):
            self.wake_enabled.set(False)
            self.execute_agent_actions("[FINGER_MOUSE_ON]")
            return
        if "открой браузер" in low:
            self.execute_agent_actions('[CMD: start "https://google.com"]')
            return
        if "посмотри на экран" in low or "что на экране" in low:
            self.execute_agent_actions("[SCREENSHOT]")
            return
        m_timer = re.search(r"напомни через\s+(\d+)\s*(минут|мин|секунд|сек)\w*\s*(.*)", low)
        if m_timer:
            val = float(m_timer.group(1))
            if "сек" in m_timer.group(2):
                val = val / 60.0
            note = m_timer.group(3).strip() or "Время вышло!"
            self.execute_agent_actions(f"[TIMER: {val} | {note}]")
            return
        if "истори" in low and ("браузер" in low or "хром" in low):
            import shutil
            import sqlite3
            import tempfile
            q = re.sub(r"(?i).*?(истори[яию]\s+(браузера|хрома)[,\s]*|найди\s+там\s+|сериал\s+)", "", prompt).strip()
            hist_src = os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\User Data\Default\History")
            if q and os.path.isfile(hist_src):
                try:
                    tmp_h = os.path.join(tempfile.gettempdir(), "chrome_hist_copy")
                    shutil.copy2(hist_src, tmp_h)
                    conn = sqlite3.connect(tmp_h)
                    cur = conn.cursor()
                    cur.execute("SELECT url, title FROM urls WHERE lower(title) LIKE ? OR lower(url) LIKE ? ORDER BY last_visit_time DESC LIMIT 1", (f"%{q.lower()}%", f"%{q.lower()}%"))
                    row = cur.fetchone()
                    conn.close()
                    if row:
                        os.startfile(row[0])
                        self.append_text(f"[Открыла из истории: {row[1]}]\n\n", "system")
                        return
                except Exception:
                    pass
            self.append_text(f"[В истории Chrome ничего не найдено по запросу: {q}]\n\n", "system")
            return
            self.execute_agent_actions('[CMD: start "https://music.youtube.com"]')
            return
        if any(k in low for k in ("на весь экран", "полный экран")):
            import pyautogui
            import pygetwindow as gw
            target_win = None
            words = [w for w in re.split(r"\s+", low) if len(w) > 2 and w not in ("весь", "экран", "полный", "открой", "сделай", "разверни")]
            for w in gw.getAllWindows():
                if not w.title or "Настольный ИИ" in w.title:
                    continue
                tl = w.title.lower()
                if any(word in tl for word in words):
                    target_win = w
                    break
            if target_win:
                try:
                    target_win.activate()
                    time.sleep(0.2)
                    target_win.maximize()
                except Exception:
                    pass
            else:
                pyautogui.hotkey("alt", "tab")
                time.sleep(0.2)
            pyautogui.press("f11")
            self.append_text("[На весь экран]\n\n", "system")
            return
        if "сверни всё" in low or "свернуть всё" in low:
            import pyautogui
            pyautogui.hotkey("win", "d")
            self.append_text("[Свернула все окна]\n\n", "system")
            return
        if "закрой вкладку" in low:
            import pyautogui
            pyautogui.hotkey("ctrl", "w")
            self.append_text("[Закрыла вкладку]\n\n", "system")
            return
        if "закрой " in low:
            close_map = {
                "хром": "chrome.exe", "chrome": "chrome.exe", "браузер": "chrome.exe",
                "стим": "steam.exe", "steam": "steam.exe",
                "телеграм": "Telegram.exe", "telegram": "Telegram.exe",
                "дискорд": "Discord.exe", "discord": "Discord.exe",
                "блокнот": "notepad.exe", "калькулятор": "CalculatorApp.exe",
            }
            for k, proc in close_map.items():
                if k in low:
                    self.execute_agent_actions(f"[CMD: taskkill /f /im {proc}]")
                    return
            import pyautogui
            pyautogui.hotkey("alt", "f4")
            self.append_text("[Закрыла окно]\n\n", "system")
            return
        if low in ("пауза", "продолжить", "стоп видео"):
            import pyautogui
            pyautogui.press("space")
            self.append_text("[Пауза/Плей]\n\n", "system")
            return
        if "громче" in low:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.press("volumeup", presses=5)
            self.append_text("[Сделала громче]\n\n", "system")
            return
        if "тише" in low:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.press("volumedown", presses=5)
            self.append_text("[Сделала тише]\n\n", "system")
            return
        if "без звука" in low or "выключи звук" in low:
            import pyautogui
            pyautogui.press("volumemute")
            self.append_text("[Звук переключён]\n\n", "system")
            return

        m_open = re.match(r"^(?:открой|запусти|включи)\s+(.+)", low)
        if m_open:
            target_app = m_open.group(1).strip(" .!?")
            self.execute_agent_actions(f"[OPEN: {target_app}]")
            return

        self.is_generating = True
        self.send_btn.config(state=tk.DISABLED, text="Думаю...")
        threading.Thread(target=self.query_ollama, daemon=True).start()

    def query_ollama(self):
        self.root.after(0, lambda: self.append_text("ИИ: ", "ai"))
        mood_cfg = MOODS.get(self.mood_var.get(), MOODS["Дружелюбная"])
        msgs = list(self.messages)
        if msgs and msgs[0].get("role") == "system":
            is_male = "Мужской" in self.settings.get("voice", "")
            gender_line = "Ты — парень, общаешься в мужском роде." if is_male else "Ты — молодая девушка, общаешься в женском роде, нежно и тепло."
            custom_prompt = gender_line + " " + SYSTEM_PROMPT.replace("Алекса", self.settings["name"])
            extra = self.settings.get("extra_prompt", "").strip()
            if extra:
                custom_prompt += " " + extra
            if self.settings.get("uncensored"):
                custom_prompt += " Общайся максимально живо, по-простому, без формальностей и цензуры, как близкий друг."
            mem = self.load_memory()
            if mem:
                custom_prompt += " Память о пользователе: " + "; ".join(mem) + "."
            kb = self.load_knowledge()
            if kb:
                kb_text = "\n".join(f"[{k['name']}]: {k['content']}" for k in kb[-3:])
                custom_prompt += f"\nБаза знаний из файлов:\n{kb_text}"
            msgs[0] = {"role": "system", "content": custom_prompt + " " + mood_cfg["prompt"]}
        payload = json.dumps({
            "model": DEFAULT_MODEL,
            "messages": msgs,
            "stream": True,
            "keep_alive": "60m",
            "options": {"num_ctx": 1536, "repeat_penalty": 1.2, "num_predict": 250},
        }).encode("utf-8")

        req = urllib.request.Request(
            f"{OLLAMA_URL}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        full_reply = []
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                for raw_line in resp:
                    if not raw_line:
                        continue
                    data = json.loads(raw_line.decode("utf-8"))
                    chunk = data.get("message", {}).get("content", "")
                    if chunk:
                        full_reply.append(chunk)
                        self.root.after(0, lambda c=chunk: self.append_text(c))
                    if data.get("done"):
                        break
            reply_text = "".join(full_reply)
            if self.tts_enabled.get() and VOICE_AVAILABLE and reply_text.strip():
                self.tts_queue.put(reply_text)
            self.messages.append({"role": "assistant", "content": reply_text})
            self.save_history()
            self.root.after(0, lambda: self.append_text("\n\n"))
            self.execute_agent_actions(reply_text)
        except Exception as exc:
            self.root.after(0, lambda e=exc: self.append_text(f"\n[Ошибка: {e}]\n\n", "system"))
        finally:
            self.root.after(0, self.finish_generation)

    def execute_agent_actions(self, text: str):
        aliases = {
            "стим": "steam", "с тем": "steam", "тем": "steam",
            "телеграм": "telegram", "телеграмм": "telegram",
            "дискорд": "discord", "хром": "chrome", "браузер": "chrome",
            "блокнот": "notepad", "калькулятор": "calc",
        }
        for app_name in re.findall(r"\[I?OPEN:\s*(.+?)\]", text, re.IGNORECASE):
            app_name = app_name.strip().lower()
            app_name = aliases.get(app_name, app_name)
            search_dirs = [
                os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
                os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
                os.path.join(os.path.expanduser("~"), "Desktop"),
            ]
            found = None
            for base in search_dirs:
                if not os.path.isdir(base):
                    continue
                for root_dir, _, files in os.walk(base):
                    for fn in files:
                        if fn.lower().endswith((".lnk", ".exe", ".url")) and app_name in fn.lower():
                            found = os.path.join(root_dir, fn)
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                exe_name = os.path.splitext(os.path.basename(found))[0].lower()
                try:
                    import psutil
                    already_running = any(
                        exe_name in (p.info.get("name") or "").lower()
                        for p in psutil.process_iter(["name"])
                    )
                except Exception:
                    already_running = False
                if already_running:
                    self.root.after(0, lambda f=found: self.append_text(f"[Уже запущено: {os.path.basename(f)}]\n\n", "system"))
                else:
                    os.startfile(found)
                    self.root.after(0, lambda f=found: self.append_text(f"[Запущено: {os.path.basename(f)}]\n\n", "system"))
            else:
                self.root.after(0, lambda a=app_name: self.append_text(f"[Программа '{a}' не найдена в Пуск/Рабочий стол]\n\n", "system"))

        for cmd in re.findall(r"\[CMD:\s*(.+?)\]", text):
            cmd = cmd.strip()
            try:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", cmd],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                out = (res.stdout or res.stderr or "Команда выполнена").strip()
                self.root.after(0, lambda c=cmd, o=out: self.append_text(f"[Выполнено: {c}]\n{o}\n\n", "system"))
            except Exception as exc:
                self.root.after(0, lambda c=cmd, e=exc: self.append_text(f"[Ошибка команды {c}: {e}]\n\n", "system"))

        for path, content in re.findall(r"\[WRITE_FILE:\s*(.+?)\]\s*\n(.*?)\[/WRITE_FILE\]", text, re.DOTALL):
            path = os.path.expandvars(os.path.expanduser(path.strip()))
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
                self.root.after(0, lambda p=path: self.append_text(f"[Файл создан: {p}]\n\n", "system"))
            except Exception as exc:
                self.root.after(0, lambda p=path, e=exc: self.append_text(f"[Ошибка записи {p}: {e}]\n\n", "system"))

        for query in re.findall(r"\[SEARCH:\s*(.+?)\]", text):
            query = query.strip()
            self.root.after(0, lambda q=query: self.append_text(f"[Ищу в интернете: {q}...]\n", "system"))
            try:
                from ddgs import DDGS
                results = list(DDGS().text(query, max_results=4))
                clean_snippets = [f"- {r.get('title', '')}: {r.get('body', '')}" for r in results]
                summary = "\n".join(clean_snippets) if clean_snippets else "Ничего не найдено."
                self.messages.append({"role": "user", "content": f"Результаты поиска по запросу '{query}':\n{summary}\nОтветь пользователю кратко на основе этих данных."})
                self.root.after(0, lambda: threading.Thread(target=self.query_ollama, daemon=True).start())
            except Exception as exc:
                self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка поиска: {e}]\n\n", "system"))

        for fact in re.findall(r"\[REMEMBER:\s*(.+?)\]", text):
            fact = fact.strip()
            self.add_memory(fact)
            self.root.after(0, lambda f=fact: self.append_text(f"[Запомнила: {f}]\n\n", "system"))

        for mins_str, note in re.findall(r"\[TIMER:\s*([\d.]+)\s*\|\s*(.+?)\]", text):
            try:
                mins = float(mins_str)
                note = note.strip()
                self.root.after(0, lambda m=mins, n=note: self.append_text(f"[Таймер на {m} мин: {n}]\n\n", "system"))
                def _timer_fn(sec=mins * 60, msg=note):
                    time.sleep(sec)
                    self.root.after(0, lambda: self.append_text(f"\n⏰ Напоминание: {msg}\n\n", "system"))
                    if self.tts_enabled.get() and VOICE_AVAILABLE:
                        self.tts_queue.put(f"Напоминание: {msg}")
                threading.Thread(target=_timer_fn, daemon=True).start()
            except Exception:
                pass

        for txt in re.findall(r"\[TYPE:\s*(.+?)\]", text):
            try:
                import pyautogui
                pyautogui.write(txt, interval=0.02)
                self.root.after(0, lambda t=txt: self.append_text(f"[Напечатано: {t}]\n\n", "system"))
            except Exception as exc:
                self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка ввода: {e}]\n\n", "system"))

        upper_text = text.upper()
        if "[FINGER_MOUSE_ON]" in upper_text:
            if not self.finger_tracking:
                self.finger_tracking = True
                self.root.after(0, lambda: self.append_text("[Слежение за пальцем включено]\n\n", "system"))
                threading.Thread(target=self._finger_mouse_loop, daemon=True).start()

        if "[FINGER_MOUSE_OFF]" in upper_text:
            self.finger_tracking = False
            self.root.after(0, lambda: self.append_text("[Слежение за пальцем выключено]\n\n", "system"))

        if "[SCREENSHOT]" in upper_text:
            try:
                import pyautogui
                img = pyautogui.screenshot()
                img.thumbnail((1024, 1024))
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=80)
                b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
                self.root.after(0, lambda: self.append_text("[Смотрю на экран...]\n", "system"))
                self.messages.append({
                    "role": "user",
                    "content": "Вот скриншот моего экрана. Кратко опиши, что на нём, или ответь на мой предыдущий вопрос.",
                    "images": [b64],
                })
                self.root.after(0, lambda: threading.Thread(target=self.query_ollama, daemon=True).start())
            except Exception as exc:
                self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка скриншота: {e}]\n\n", "system"))

    def _finger_mouse_loop(self):
        try:
            import math
            import cv2
            import mediapipe as mp
            from mediapipe.tasks import python as mp_py
            from mediapipe.tasks.python import vision as mp_vis
            import pyautogui
            pyautogui.FAILSAFE = False
            sw, sh = pyautogui.size()
            model_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voices", "hand_landmarker.task")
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
            smooth_x, smooth_y = sw / 2, sh / 2
            prev_scroll_y = None
            while self.finger_tracking and cap.isOpened():
                ok, frame = cap.read()
                if not ok:
                    continue
                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                res = landmarker.detect(mp_img)
                if res.hand_landmarks:
                    lm = res.hand_landmarks[0]
                    two_fingers = (lm[8].y < lm[6].y) and (lm[12].y < lm[10].y) and (lm[16].y > lm[14].y)
                    if two_fingers and not dragging:
                        if prev_scroll_y is not None:
                            dy = lm[8].y - prev_scroll_y
                            if abs(dy) > 0.008:
                                pyautogui.scroll(int(-dy * 1200), _pause=False)
                        prev_scroll_y = lm[8].y
                        continue
                    prev_scroll_y = None

                    tx, ty = lm[8].x * sw, lm[8].y * sh
                    if math.hypot(tx - smooth_x, ty - smooth_y) > 8:
                        smooth_x = smooth_x * 0.88 + tx * 0.12
                        smooth_y = smooth_y * 0.88 + ty * 0.12
                        pyautogui.moveTo(int(smooth_x), int(smooth_y), _pause=False)

                    pinch_dist = math.hypot(lm[4].x - lm[8].x, lm[4].y - lm[8].y)
                    if not dragging and pinch_dist < 0.040:
                        pyautogui.mouseDown(_pause=False)
                        dragging = True
                    elif dragging and pinch_dist > 0.065:
                        pyautogui.mouseUp(_pause=False)
                        dragging = False

                    pinch_dbl = math.hypot(lm[4].x - lm[12].x, lm[4].y - lm[12].y) < 0.028
                    if pinch_dbl and time.time() - last_click > 1.0:
                        pyautogui.doubleClick(_pause=False)
                        last_click = time.time()
            if dragging:
                pyautogui.mouseUp(_pause=False)
            cap.release()
        except Exception as exc:
            self.finger_tracking = False
            self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка камеры/жестов: {e}]\n\n", "system"))

    def _tts_worker(self):
        while True:
            text = self.tts_queue.get()
            try:
                self.speak_text(text)
            finally:
                self.tts_queue.task_done()

    def speak_text(self, text: str):
        clean = re.sub(r"\[CMD:.*?\]", "", text)
        clean = re.sub(r"\[OPEN:.*?\]", "", clean)
        clean = re.sub(r"\[SEARCH:.*?\]", "", clean)
        clean = re.sub(r"\[REMEMBER:.*?\]", "", clean)
        clean = re.sub(r"\[TIMER:.*?\]", "", clean)
        clean = re.sub(r"\[TYPE:.*?\]", "", clean)
        clean = re.sub(r"\[SCREENSHOT\]", "", clean)
        clean = re.sub(r"\[WRITE_FILE:.*?\[/WRITE_FILE\]", "", clean, flags=re.DOTALL)
        clean = re.sub(r"[*_`#]", "", clean).strip()
        if not clean:
            return
        self.is_speaking = True
        try:
            from piper import PiperVoice, SynthesisConfig
            voice_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voices", "ru_RU-irina-medium.onnx")
            if self.silero_model is None:
                self.silero_model = PiperVoice.load(voice_path)
            syn_cfg = SynthesisConfig(length_scale=0.92, noise_scale=0.667, noise_w_scale=0.8)
            chunks = [c.audio_int16_bytes for c in self.silero_model.synthesize(clean, syn_config=syn_cfg)]
            if chunks:
                pcm = np.frombuffer(b"".join(chunks), dtype=np.int16).astype(np.float32) / 32768.0
                sd.play(pcm, samplerate=self.silero_model.config.sample_rate)
                sd.wait()
        except Exception as exc:
            self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка голоса: {e}]\n", "system"))
        finally:
            time.sleep(0.6)
            self.is_speaking = False
        self.finger_tracking = False
        self.tts_queue = queue.Queue()
        self.silero_model = None
        self.settings = self.load_settings()
        self.root.title(f"{self.settings['name']} — Настольный ИИ")
        threading.Thread(target=self._tts_worker, daemon=True).start()

    def toggle_voice_input(self):
        if not VOICE_AVAILABLE:
            self.append_text("[Голосовые библиотеки ещё устанавливаются или не найдены]\n\n", "system")
            return
        if self.is_recording or self.is_generating:
            return
        self.is_recording = True
        self.voice_btn.config(text="🔴 Слушаю (5с)...", bg="#f38ba8")
        threading.Thread(target=self._record_and_transcribe, daemon=True).start()

    def _record_until_silence(self, max_seconds=25, silence_limit=2.0, threshold=0.008):
        fs = 16000
        block_sec = 0.25
        block_samples = int(fs * block_sec)
        chunks = []
        silent_time = 0.0
        heard_speech = False
        max_blocks = int(max_seconds / block_sec)

        with sd.InputStream(samplerate=fs, channels=1, dtype="float32", blocksize=block_samples) as stream:
            for _ in range(max_blocks):
                data, _ = stream.read(block_samples)
                block_np = np.squeeze(data).copy()
                chunks.append(block_np)
                if np.max(np.abs(block_np)) >= threshold:
                    heard_speech = True
                    silent_time = 0.0
                elif heard_speech:
                    silent_time += block_sec
                    if silent_time >= silence_limit:
                        break
        if not heard_speech:
            return None
        return np.concatenate(chunks)

    def _record_and_transcribe(self):
        try:
            self.root.after(0, lambda: self.voice_btn.config(text="🔴 Говорите..."))
            audio_np = self._record_until_silence(max_seconds=25, silence_limit=2.5, threshold=0.005)
            if audio_np is None:
                self.root.after(0, lambda: self.append_text("[Тишина — речь не услышана]\n\n", "system"))
                return
            if self.whisper_model is None:
                self.root.after(0, lambda: self.voice_btn.config(text="⏳ Загрузка Whisper..."))
                self.whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
            segments, _ = self.whisper_model.transcribe(audio_np, language="ru", beam_size=1, vad_filter=True, initial_prompt="Алекса, привет, открой")
            text = " ".join(seg.text.strip() for seg in segments).strip()
            if text:
                self.root.after(0, lambda t=text: self._send_voice_text(t))
            else:
                self.root.after(0, lambda: self.append_text("[Речь не распознана]\n\n", "system"))
        except Exception as exc:
            self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка микрофона: {e}]\n\n", "system"))
        finally:
            self.is_recording = False
            self.root.after(0, lambda: self.voice_btn.config(text="🎤 Голос", bg="#a6e3a1"))

    def toggle_wake_word(self):
        if not VOICE_AVAILABLE:
            self.wake_enabled.set(False)
            self.append_text("[Голосовые библиотеки не найдены]\n\n", "system")
            return
        if self.wake_enabled.get():
            self.append_text("[Режим ожидания 'Алекс' включён]\n\n", "system")
            threading.Thread(target=self._wake_loop, daemon=True).start()
        else:
            self.append_text("[Режим ожидания 'Алекс' выключен]\n\n", "system")

    def _wake_loop(self):
        fs = 16000
        if self.whisper_model is None:
            self.root.after(0, lambda: self.append_text("[Загружаю точную голосовую модель Whisper...]\n\n", "system"))
            try:
                self.whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
                self.root.after(0, lambda: self.append_text("[Голосовая модель готова! Алекс слушает...]\n\n", "system"))
            except Exception as exc:
                self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка загрузки Whisper: {e}]\n\n", "system"))
                self.root.after(0, lambda: self.wake_enabled.set(False))
                return

        while self.wake_enabled.get():
            if self.is_recording or self.is_generating or self.is_speaking:
                time.sleep(0.5)
                continue
            try:
                audio_np = self._record_until_silence(max_seconds=20, silence_limit=2.5, threshold=0.005)
                if not self.wake_enabled.get():
                    break
                if audio_np is None:
                    continue
                segments, _ = self.whisper_model.transcribe(audio_np, language="ru", beam_size=1, vad_filter=True, initial_prompt="Алекса, привет, открой")
                text = " ".join(seg.text.strip() for seg in segments).strip()
                lower = text.lower()
                name_low = self.settings["name"].lower()
                if self.no_wake_word.get():
                    if text:
                        self.root.after(0, lambda c=text: self._send_voice_text(c))
                elif name_low in lower or any(w in lower for w in ("алекса", "alexa", "алекс", "alex")):
                    cmd = re.sub(rf"(?i)^.*?({re.escape(name_low)}|алекса|alexa|алекс|alex)[,:\s]*", "", text).strip()
                    if cmd:
                        self.root.after(0, lambda c=cmd: self._send_voice_text(c))
                    else:
                        self.root.after(0, self.toggle_voice_input)
                elif text:
                    self.root.after(0, lambda t=text: self.append_text(f"[Мимо (нет 'Алекс'): {t}]\n", "system"))
            except Exception:
                time.sleep(1)

    def _send_voice_text(self, text: str):
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", text)
        self.send_message()

    def finish_generation(self):
        self.is_generating = False
        self.send_btn.config(state=tk.NORMAL, text="Отправить")


if __name__ == "__main__":
    root = tk.Tk()
    app = LocalAIApp(root)
    root.mainloop()
