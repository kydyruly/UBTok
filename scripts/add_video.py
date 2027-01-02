import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import boto3
from botocore.config import Config
from google import genai
from google.genai import types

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

R2_BUCKET = os.environ.get("R2_BUCKET", "ubtok-videos")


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


def parse_time_to_sec(val) -> int:
    if isinstance(val, (int, float)):
        return max(0, int(val))
    s = str(val or "").strip()
    if s.isdigit():
        return int(s)
    parts = [int(p) for p in s.split(":") if p.isdigit()]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0


def get_r2_client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["R2_ENDPOINT"].strip(),
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"].strip(),
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"].strip(),
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def download_video(clean_url: str, output_path: Path) -> bool:
    cmd = [
        "yt-dlp",
        "-f",
        "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best",
        "--merge-output-format",
        "mp4",
        "--no-playlist",
        "-o",
        str(output_path),
        clean_url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0 or not output_path.exists():
        print("Не удалось скачать видео через yt-dlp:")
        print(res.stderr[-1000:])
        return False
    return True


def cut_and_upload_clips(clean_url: str, slug: str, questions: list[dict]) -> int:
    r2_public_url = os.environ["R2_PUBLIC_URL"].strip().rstrip("/")
    s3 = get_r2_client()
    uploaded = 0

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        source_video = tmp / "source.mp4"

        print(f"Скачиваю видео {clean_url}...")
        if not download_video(clean_url, source_video):
            raise RuntimeError("yt-dlp не смог скачать видео с YouTube.")

        for q in questions:
            if q.get("videoUrl"):
                continue

            start = parse_time_to_sec(q.get("start", 0))
            end = parse_time_to_sec(q.get("end", 0))
            q["start"] = start
            q["end"] = max(start + 5, end)
            duration = min(q["end"] - start, 300)

            q_id = q["id"]
            clip_path = tmp / f"{q_id}.mp4"
            r2_key = f"clips/{slug}/{q_id}.mp4"

            ffmpeg_cmd = [
                "ffmpeg",
                "-y",
                "-ss",
                str(start),
                "-i",
                str(source_video),
                "-t",
                str(duration),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "28",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                str(clip_path),
            ]
            res = subprocess.run(ffmpeg_cmd, capture_output=True, text=True)
            if res.returncode != 0 or not clip_path.exists():
                print(f"Ошибка нарезки {q_id}: {res.stderr[-300:]}")
                continue

            s3.upload_file(
                str(clip_path),
                R2_BUCKET,
                r2_key,
                ExtraArgs={"ContentType": "video/mp4"},
            )
            q["videoUrl"] = f"{r2_public_url}/{r2_key}"
            clip_path.unlink(missing_ok=True)
            uploaded += 1
            print(f"Загружен клип: {q['videoUrl']} ({start}s - {q['end']}s)")

    return uploaded


def find_existing_video(data_dir: Path, video_id: str):
    for json_file in data_dir.glob("*.json"):
        if json_file.name == "subjects.json":
            continue
        items = json.loads(json_file.read_text(encoding="utf-8"))
        matched = [q for q in items if q.get("videoId") == video_id]
        if matched:
            return json_file, json_file.stem, items, matched
    return None, None, None, None


def main():
    yt_url = os.environ["YOUTUBE_URL"].strip()
    api_key = os.environ["GEMINI_API_KEY"].strip()

    video_id = extract_video_id(yt_url)
    clean_url = f"https://www.youtube.com/watch?v={video_id}"

    data_dir = Path("data")
    data_dir.mkdir(exist_ok=True)

    existing_file, existing_slug, existing_all, matched = find_existing_video(data_dir, video_id)
    if matched:
        need_clips = [q for q in matched if not q.get("videoUrl")]
        if not need_clips:
            print(f"Видео {video_id} уже есть в {existing_file} с клипами R2. Пропускаю.")
            return
        print(f"Видео {video_id} уже распарсено в {existing_file}. Донарезаю {len(need_clips)} клипов в R2...")
        uploaded = cut_and_upload_clips(clean_url, existing_slug, need_clips)
        existing_file.write_text(
            json.dumps(existing_all, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Готово! Обновлено клипов в R2: {uploaded}")
        return

    allowed_subjects = "\n".join([f'- "{k}": "{v}"' for k, v in SUBJECT_MAP.items()])

    prompt = f"""Ты — точный парсер видеоразборов ЕНТ (ҰБТ) для приложения UBTok.
Внимательно посмотри видео по порядку от начала до конца, определи предмет ЕНТ и извлеки ВСЕ вопросы варианта в строго валидный JSON-объект (без ```json и лишнего текста). Игнорируй вступление, чат и рекламу.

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
      "start": "02:15",
      "end": "03:40",
      "hasImage": false,
      "context": "",
      "question": "Текст вопроса на языке видео",
      "options": ["Вариант A", "Вариант B", "Вариант C", "Вариант D"],
      "correct": [0],
      "explanation": "Короткое объяснение ответа (1-2 предложения)."
    }}
  ]
}}

Критически важные правила по таймкодам:
- "start" и "end" указывай СТРОГО в формате "MM:SS" (или "HH:MM:SS"), глядя на реальное время видео, когда на экране появляется именно ЭТОТ вопрос и когда преподаватель заканчивает его объяснять.
- Таймкоды вопросов должны идти строго по возрастанию и точно совпадать с вопросом на слайде.
- "videoId": всегда строго "{video_id}".
- "type": "single", "context" (заполни "context"), "multiple" или "matching" (сәйкестендіру).
- ВАЖНО: ставь "type": "matching" ТОЛЬКО если на слайде явно есть задание на соответствие (две колонки, слово "Сәйкестендіріңіз" или сопоставление 1-A, 2-B). Если на слайде обычный вопрос с вариантами A, B, C, D — это ВСЕГДА "single", НИКОГДА не выдумывай "matching" сам!
- Если "type": "matching", обязательно добавь поля: "left": ["1. Пункт 1", "2. Пункт 2"], "right": ["Вариант A", "Вариант B", "Вариант C", "Вариант D"], "pairs": [0, 2] (индексы правильных вариантов из "right" для каждого пункта из "left").
- "hasImage": true, если для решения обязательно видеть карту, график или рисунок на слайде; иначе false.
- "options": без букв "A)", "B)" в начале.
- "correct": массив индексов (A=0, B=1, C=2, D=3).
- Все математические, физические и химические формулы, дроби, корни, степени, интегралы и символы ОБЯЗАТЕЛЬНО оформляй в LaTeX внутри одинарных долларов $...$ (например, $\\frac{x^2 + 1}{2}$, $\\sqrt{x}$, $\\sin^2 x$). Не забывай экранировать обратный слэш в JSON (\\frac, \\sqrt). НИКОГДА не пиши LaTeX-команды без долларов (НЕПРАВИЛЬНО: \\sqrt{x}, ПРАВИЛЬНО: $\\sqrt{x}$).
Выведи ТОЛЬКО чистый JSON-объект."""

    print("Отправляю видео в Gemini 2.5 Flash для точного парсинга...")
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

    target_file = data_dir / f"{slug}.json"
    existing = []
    if target_file.exists():
        existing = json.loads(target_file.read_text(encoding="utf-8"))

    start_num = len(existing) + 1
    for i, q in enumerate(new_questions):
        q["videoId"] = video_id
        q["subject"] = subject
        q["id"] = f"{slug}_{start_num + i}"
        q["start"] = parse_time_to_sec(q.get("start", 0))
        q["end"] = max(q["start"] + 5, parse_time_to_sec(q.get("end", 0)))

    uploaded = cut_and_upload_clips(clean_url, slug, new_questions)

    existing.extend(new_questions)
    target_file.write_text(
        json.dumps(existing, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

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

    print(
        f"Готово! Предмет: {subject} ({slug}), добавлено вопросов: {len(new_questions)}, "
        f"загружено клипов в R2: {uploaded}"
    )


if __name__ == "__main__":
    main()
