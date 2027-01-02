import re

LATEX_CMD_RE = re.compile(r"\\(sqrt|frac|int|sin|cos|tan|cot|log|ln|lim|sum|pm|le|ge|neq|cdot|times|pi|infty|alpha|beta|gamma|Delta|vec|overline)")

def fix_latex(text):
    if not isinstance(text, str) or "$" in text or not LATEX_CMD_RE.search(text):
        return text
    lines = []
    for line in text.split("\n"):
        if not LATEX_CMD_RE.search(line):
            lines.append(line)
        elif not re.search(r"[А-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі]", line):
            lines.append(f"${line.strip()}$")
        elif ":" in line and LATEX_CMD_RE.search(line.split(":", 1)[1]):
            left, right = line.split(":", 1)
            lines.append(f"{left}: ${right.strip()}$")
        else:
            lines.append(line)
    return "\n".join(lines)

import glob, json, os, urllib.request, urllib.error

SUPABASE_URL = "https://rmcgqsqnfewgcydzqdyj.supabase.co"

if os.path.exists(".env"):
    for line in open(".env", encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

KEY = os.environ.get("SUPABASE_SERVICE_KEY")
if not KEY:
    raise SystemExit("Ошибка: добавь SUPABASE_SERVICE_KEY в .env")

HEADERS = {
    "apikey": KEY,
    "Authorization": f"Bearer {KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=minimal",
}

def req(method, path, data=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    r = urllib.request.Request(f"{SUPABASE_URL}/rest/v1/{path}", data=body, headers=HEADERS, method=method)
    try:
        with urllib.request.urlopen(r) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Ошибка Supabase ({e.code}): {e.read().decode('utf-8')}")

existing = req("GET", "questions?select=id,question_text,video_url") or []
existing_map = {(q.get("question_text"), q.get("video_url")): q.get("id") for q in existing}

to_insert = []
updated = 0

for path in sorted(glob.glob("data/*.json")):
    if os.path.basename(path) == "subjects.json":
        continue
    items = json.load(open(path, encoding="utf-8"))
    if not isinstance(items, list):
        continue
    for item in items:
        q_text = item.get("question")
        options = item.get("options")
        correct = item.get("correct")
        subject = item.get("subject")
        video_url = item.get("videoUrl")
        context = item.get("context") or ""
        explanation = item.get("explanation") or ""
        has_image = bool(item.get("hasImage", False))

        if item.get("type") == "matching" and item.get("left") and item.get("right") and item.get("pairs"):
            if not subject:
                continue
            q_text = q_text or "Сәйкестендіріңіз:"
            options = {"__type": "matching", "left": item["left"], "right": item["right"], "pairs": item["pairs"]}
            correct_idx = 0
        else:
            if not q_text or not options or correct is None or not subject:
                continue
            correct_idx = correct[0] if isinstance(correct, list) else int(correct)
        key = (q_text, video_url)

        if key in existing_map:
            if context or explanation or has_image:
                req("PATCH", f"questions?id=eq.{existing_map[key]}", {
                    "context": fix_latex(context),
                    "explanation": fix_latex(explanation),
                    "has_image": has_image,
                })
                updated += 1
            continue

        existing_map[key] = True
        to_insert.append({
            "subject": subject,
            "question_text": fix_latex(q_text),
            "options": [fix_latex(o) for o in options] if isinstance(options, list) else options,
            "correct_index": correct_idx,
            "video_url": video_url,
            "context": fix_latex(context),
            "explanation": fix_latex(explanation),
            "has_image": has_image,
        })

if to_insert:
    req("POST", "questions", to_insert)

print(f"Готово! Новых: {len(to_insert)}, обновлено: {updated}")
