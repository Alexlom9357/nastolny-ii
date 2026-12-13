import json
import os
import re
import subprocess
import threading
import time
import tkinter as tk
from tkinter import scrolledtext, ttk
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
MODELS = ["qwen2.5:3b", "qwen2.5:7b"]
DEFAULT_MODEL = MODELS[0]

SYSTEM_PROMPT = (
    "Тебя зовут Алекс. Ты — локальный голосовой ИИ-помощник для Windows (как Сири или Джарвис). Отвечай кратко и по делу на русском языке. "
    "У тебя есть инструменты:\n"
    "1. Узнать факт, погоду, курс, новости: [SEARCH: поисковый запрос]\n"
    "2. Открыть программу, сайт, поиск YouTube/Google или управлять ПК: [CMD: команда PowerShell]\n"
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
        self.root.title("Алекс — Настольный ИИ")
        self.root.geometry("760x600")
        self.root.configure(bg="#1e1e2e")

        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.is_generating = False
        self.is_recording = False
        self.whisper_model = None
        self.tts_enabled = tk.BooleanVar(value=True)
        self.wake_enabled = tk.BooleanVar(value=False)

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

        self.model_var = tk.StringVar(value=DEFAULT_MODEL)
        model_menu = ttk.Combobox(
            top_frame,
            textvariable=self.model_var,
            values=MODELS,
            state="readonly",
            width=13,
            font=("Segoe UI", 9),
        )
        model_menu.pack(side=tk.LEFT, padx=(12, 0))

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
            text="👂 Ждать 'Алекс'",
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

        threading.Thread(target=self.init_backend, daemon=True).start()

    def init_backend(self):
        ok = ensure_ollama_running()
        if ok:
            self.root.after(0, lambda: self.status_label.config(text=f"Готов ({DEFAULT_MODEL})", fg="#a6e3a1"))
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
            self.root.after(0, lambda: self.append_text("\n[Запускаю Fooocus... При первом запуске скачается модель (~6.5 ГБ), прогресс виден в открывшемся окне]\n\n", "system"))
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

    def clear_chat(self):
        if self.is_generating:
            return
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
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

        self.is_generating = True
        self.send_btn.config(state=tk.DISABLED, text="Думаю...")
        threading.Thread(target=self.query_ollama, daemon=True).start()

    def query_ollama(self):
        self.root.after(0, lambda: self.append_text("ИИ: ", "ai"))
        payload = json.dumps({
            "model": self.model_var.get(),
            "messages": self.messages,
            "stream": True,
            "keep_alive": "30m",
            "options": {"num_ctx": 2048},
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
            self.messages.append({"role": "assistant", "content": reply_text})
            self.root.after(0, lambda: self.append_text("\n\n"))
            self.execute_agent_actions(reply_text)
            if self.tts_enabled.get() and VOICE_AVAILABLE:
                threading.Thread(target=self.speak_text, args=(reply_text,), daemon=True).start()
        except Exception as exc:
            self.root.after(0, lambda e=exc: self.append_text(f"\n[Ошибка: {e}]\n\n", "system"))
        finally:
            self.root.after(0, self.finish_generation)

    def execute_agent_actions(self, text: str):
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
                import urllib.parse
                url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    html = resp.read().decode("utf-8", errors="ignore")
                snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.DOTALL)
                clean_snippets = [re.sub(r"<[^>]+>", "", s).strip() for s in snippets[:4]]
                summary = "\n".join(clean_snippets) if clean_snippets else "Ничего не найдено."
                self.messages.append({"role": "user", "content": f"Результаты поиска по запросу '{query}':\n{summary}\nОтветь пользователю кратко на основе этих данных."})
                self.root.after(0, lambda: threading.Thread(target=self.query_ollama, daemon=True).start())
            except Exception as exc:
                self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка поиска: {e}]\n\n", "system"))

    def speak_text(self, text: str):
        clean = re.sub(r"\[CMD:.*?\]", "", text)
        clean = re.sub(r"\[WRITE_FILE:.*?\[/WRITE_FILE\]", "", clean, flags=re.DOTALL).strip()
        if not clean:
            return
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", 175)
            engine.say(clean)
            engine.runAndWait()
        except Exception:
            pass

    def toggle_voice_input(self):
        if not VOICE_AVAILABLE:
            self.append_text("[Голосовые библиотеки ещё устанавливаются или не найдены]\n\n", "system")
            return
        if self.is_recording or self.is_generating:
            return
        self.is_recording = True
        self.voice_btn.config(text="🔴 Слушаю (5с)...", bg="#f38ba8")
        threading.Thread(target=self._record_and_transcribe, daemon=True).start()

    def _record_and_transcribe(self):
        try:
            fs = 16000
            seconds = 5
            audio = sd.rec(int(seconds * fs), samplerate=fs, channels=1, dtype="float32")
            sd.wait()
            audio_np = np.squeeze(audio)
            if self.whisper_model is None:
                self.root.after(0, lambda: self.voice_btn.config(text="⏳ Загрузка Whisper..."))
                self.whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
            segments, _ = self.whisper_model.transcribe(audio_np, language="ru")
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
            self.root.after(0, lambda: self.append_text("[Загружаю точную голосовую модель Whisper small (~460 МБ, один раз)...]\n\n", "system"))
            try:
                self.whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
                self.root.after(0, lambda: self.append_text("[Голосовая модель готова! Алекс слушает...]\n\n", "system"))
            except Exception as exc:
                self.root.after(0, lambda e=exc: self.append_text(f"[Ошибка загрузки Whisper: {e}]\n\n", "system"))
                self.root.after(0, lambda: self.wake_enabled.set(False))
                return

        while self.wake_enabled.get():
            if self.is_recording or self.is_generating:
                time.sleep(0.5)
                continue
            try:
                audio = sd.rec(int(4 * fs), samplerate=fs, channels=1, dtype="float32")
                sd.wait()
                if not self.wake_enabled.get():
                    break
                audio_np = np.squeeze(audio)
                if np.max(np.abs(audio_np)) < 0.008:
                    continue
                segments, _ = self.whisper_model.transcribe(audio_np, language="ru", beam_size=1)
                text = " ".join(seg.text.strip() for seg in segments).strip()
                lower = text.lower()
                if any(w in lower for w in ("алекс", "alex", "олекс", "аликс")):
                    cmd = re.sub(r"(?i)^.*?(алекс|alex|олекс|аликс)[,:\s]*", "", text).strip()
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
