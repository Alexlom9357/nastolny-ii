# LocalAI (Локальный ИИ-чат на базе Ollama)

Лёгкое десктопное приложение для Windows, которое позволяет общаться с локальной нейросетью (`qwen2.5:7b`) без интернета.

## Возможности
- Автоматический запуск сервера `ollama serve` в фоне.
- Потоковый вывод ответов (как в ChatGPT).
- Минималистичный тёмный интерфейс на `tkinter` (без лишних зависимостей).

## Как запустить из исходников
1. Установите [Ollama](https://ollama.com/) и скачайте модель:
   ```powershell
   ollama pull qwen2.5:7b
   ```
2. Запустите программу:
   ```powershell
   python local_ai_app.py
   ```

## Сборка в один `.exe` файл
```powershell
pip install pyinstaller
pyinstaller --onefile --windowed --name LocalAI local_ai_app.py
```
Готовый файл появится в папке `dist/LocalAI.exe`.
