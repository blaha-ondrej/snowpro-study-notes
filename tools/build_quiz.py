"""Builds <exam>/quiz.html from <exam>/data/*.json and tools/template.html.

Run:  python3 tools/build_quiz.py
Each result is one self-contained file that works offline.
"""
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXAMS = {
    "genai-ges-c02": dict(title="GES-C02 trainer · SnowPro Specialty: Gen AI", heading="SnowPro Specialty: <em>Gen AI</em> · GES-C02",
                          storage="gesc02_v1", weights=dict(D1=18, D2=38, D3=29, D4=15), full=(55, 85), short=(25, 40)),
    "architect-ara-c02": dict(title="ARA-C02 trainer · SnowPro Advanced: Architect", heading="SnowPro Advanced: <em>Architect</em> · ARA-C02",
                              storage="arac02_v1", weights=dict(D1=27, D2=27, D3=20, D4=26), full=(65, 115), short=(30, 53)),
}


def load(exam):
    out, errors = [], []
    for p in sorted(glob.glob(os.path.join(ROOT, exam, "data", "d*.json"))):
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        for q in d["questions"]:
            n = len(q["options"])
            if not q["answer"] or any(a >= n or a < 0 for a in q["answer"]):
                errors.append(f"{q['id']}: answer index out of range")
            if q["type"] == "single" and len(q["answer"]) != 1:
                errors.append(f"{q['id']}: single with several answers")
            if q["type"] == "multi" and len(q["answer"]) < 2:
                errors.append(f"{q['id']}: multi with one answer")
        out.append(d)
    ids = [q["id"] for d in out for q in d["questions"]] + [f["id"] for d in out for f in d.get("flashcards", [])]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        errors.append(f"duplicate id: {sorted(dup)}")
    return out, errors


def main():
    with open(os.path.join(ROOT, "tools", "template.html"), encoding="utf-8") as f:
        template = f.read()
    for exam, cfg in EXAMS.items():
        data, errors = load(exam)
        if errors:
            sys.exit("\n".join(f"ERROR {exam}: {e}" for e in errors))
        w = cfg["weights"]
        html = template
        for key, value in {
            "__PAGE_TITLE__": cfg["title"], "__HEADING__": cfg["heading"], "__STORAGE__": cfg["storage"],
            "__WEIGHTS_TEXT__": ", ".join(f"{k} {v} %" for k, v in w.items()),
            "__WEIGHTS__": json.dumps({k: v / 100 for k, v in w.items()}),
            "__SHORT_N__": cfg["short"][0], "__SHORT_MIN__": cfg["short"][1], "__N__": cfg["full"][0], "__MIN__": cfg["full"][1],
            "__DATA__": json.dumps(data, ensure_ascii=False).replace("</", "<\\/"),
        }.items():
            html = html.replace(key, str(value))
        with open(os.path.join(ROOT, exam, "quiz.html"), "w", encoding="utf-8") as f:
            f.write(html)
        print(f"{exam}: {sum(len(d['questions']) for d in data)} questions, {sum(len(d.get('flashcards', [])) for d in data)} cards")


if __name__ == "__main__":
    main()
