import json
import os
import re
from pathlib import Path
from google import genai
from google.genai import types

# Фиксированный словарь предметов ЕНТ (чтобы не было дубликатов вкладок)
SUBJECT_MAP = {
    "history": "Қазақстан тарихы",
    "geo": "География",
    "math_lit": "Математикалық сауаттылық",
    "read_lit": "Оқу сауаттылығы",
    "math": "Математика",
    "physics": "Физика",
    "bio": "Биология",
    "chem": "Химия",
    "world_history": "Дүниежүзі тарихы",
    "english": "Ағылшын тілі",
    "info": "Информатика",
    "kaz_lang": "Қазақ тілі",
    "kaz_lit": "Қазақ әдебиеті",
    "law": "Құқық негіздері",
}

def extract_video_id(url: str) -> str:
    patterns = [
        r"[?&]v=([a-zA-Z0-9_-]{11})",
        r"youtu\.be/([a-zA-Z0-9_-]{11})",
        r"youtube\.com/live/([a-zA-Z0-9_-]{11})",
        r"youtube\.com/embed/([a-zA-Z0-9_-]{11})",
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    raise ValueError(f"Не удалось найти YouTube ID в ссылке: {url}")

def main():
    yt_url = os.environ["YOUTUBE_URL"].strip()
    api_key = os.environ["GEMINI_API_KEY"].strip()

    video_id = extract_video_id(yt_url)
    clean_url = f"https://www.youtube.com/watch?v={video_id}"
    allowed_subjects = "\n".join([f'- "{k}": "{v}"' for k, v in SUBJECT_MAP.items()])

    prompt = f"""Ты — автоматический парсер видеоразборов ЕНТ (ҰБТ) для приложения UBTok.
Посмотри видео, САМ определи предмет ЕНТ и извлеки ВСЕ вопросы варианта в строго валидный JSON-объект (без ```json и лишнего текста). Игнорируй вступление, чат и рекламу.

Доступные slug и названия предметов (выбери строго один из списка):
{allowed_subjects}

Формат ответа:
{{
  "slug": "history",
  "subject": "Қазақстан тарихы",
  "questions": [
    {{
      "type": "single",
      "videoId": "{video_id}",
      "start": 120,
      "end": 185,
      "hasImage": false,
      "context": "",
      "question": "Текст вопроса на языке видео",
      "options": ["Вариант A", "Вариант B", "Вариант C", "Вариант D"],
      "correct": [0],
      "explanation": "Короткое объяснение ответа (1-2 предложения)."
    }}
  ]
}}

Правила:
- "videoId": всегда строго "{video_id}".
- "start" и "end": целые числа в СЕКУНДАХ.
- "type": "single", "context" (заполни "context") или "multiple".
- "hasImage": true, если для решения обязательно видеть карту, график или рисунок на слайде; иначе false.
- "options": без букв "A)", "B)" в начале.
- "correct": массив индексов (A=0, B=1, C=2, D=3).
Выведи ТОЛЬКО чистый JSON-объект."""

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=types.Content(
            parts=[
                types.Part(file_data=types.FileData(file_uri=clean_url)),
                types.Part(text=prompt),
            ]
        ),
    )

    raw = response.text.strip()
    raw = re.sub(r"^```json\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"```$", "", raw).strip()

    result = json.loads(raw)
    slug = str(result.get("slug", "other")).strip().lower()
    subject = SUBJECT_MAP.get(slug, result.get("subject", "Басқа"))
    new_questions = result.get("questions", [])

    if not isinstance(new_questions, list) or not new_questions:
        raise ValueError("Gemini вернул пустой список вопросов")

    data_dir = Path("data")
    data_dir.mkdir(exist_ok=True)
    target_file = data_dir / f"{slug}.json"

    existing = []
    if target_file.exists():
        existing = json.loads(target_file.read_text(encoding="utf-8"))

    # Защита от дублирования, если то же самое видео запустили второй раз
    if any(q.get("videoId") == video_id for q in existing):
        print(f"Видео {video_id} уже есть в {target_file}. Пропускаю.")
        return

    start_num = len(existing) + 1
    for i, q in enumerate(new_questions):
        q["videoId"] = video_id
        q["subject"] = subject
        q["id"] = f"{slug}_{start_num + i}"

    existing.extend(new_questions)
    target_file.write_text(
        json.dumps(existing, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Обновляем data/subjects.json
    subjects_file = data_dir / "subjects.json"
    subjects = []
    if subjects_file.exists():
        subjects = json.loads(subjects_file.read_text(encoding="utf-8"))

    entry = next((s for s in subjects if s.get("id") == slug), None)
    if entry:
        entry.pop("embedded", None)
        entry["file"] = f"./data/{slug}.json"
    else:
        subjects.append({
            "id": slug,
            "name": subject,
            "file": f"./data/{slug}.json",
        })

    subjects_file.write_text(
        json.dumps(subjects, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Готово! Предмет: {subject} ({slug}), добавлено вопросов: {len(new_questions)}")

if __name__ == "__main__":
    main()
