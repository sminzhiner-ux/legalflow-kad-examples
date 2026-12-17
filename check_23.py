"""Внешний контроль № 23. Только стандартный сервер GitHub Actions.

Оба варианта получают одни и те же страницы до сопоставления с разметкой.
В ответе только обезличенные признаки и числа. Названий, дат и цитат нет.
"""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, time
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from corpus import Copy, groups, require
from extract import recognize
from metrics import KINDS, count, summarize
from reader import read_pdf
from reference import Audit, Target, read_again, verify

REFERENCE = "09ac3731ec545e3b5f47e81608ffee18dbad3e51211716e02aa5f989603fa523"
INPUT_SHA = "8edf76d5b89bb1549eca20b17250cc094beb87412b04e340a4c54fbd7e45a397"
INDEX_SHA = "ff9f0c14f8e41e5cd55f31e00926391849e5956102507507f97de99109fe9a83"

REASONS = (
    "Не найдена резолютивная часть", "Распоряжение зависит от условия",
    "Несколько распоряжений в одном предложении", "Не установлено окончание перерыва",
    "Невозможная дата или время", "Не установлена полная дата",
    "Неясно, какая дата заменяет прежнюю", "Не установлена новая дата",
    "Несколько возможных дат", "Несколько указаний времени",
    "Не установлено время до минуты", "Неясна связь даты и времени",
    "Указано несколько залов",
)


def to_target(r):
    return Target(r["action"], r["page"], date.fromisoformat(r["date"]),
                  time.fromisoformat(r["time"]))


def as_target(f):
    return Target(f.kind, f.page, f.day, f.at)


def public_row(d, examples, found, detail):
    """Порядок случайных псевдонимов известен только составителю набора."""
    direct = [r for r in examples if r["action"] in KINDS]
    possible = [r for r in examples if r["action"] == "conditional"]
    facts = [to_target(r) for r in direct]
    stats = count(facts, found, d.pages)
    used = set()
    marks = []
    claims = []
    for i, e in enumerate(facts):
        ok = next((j for j, f in enumerate(found) if j not in used and
                   not f.reason and as_target(f) == e), None)
        if ok is not None:
            used.add(ok)
            marks.append(("correct", ok))
        else:
            marks.append(None)
    for i, e in enumerate(facts):
        if marks[i] is not None:
            continue
        check = next((j for j, f in enumerate(found) if j not in used and f.reason
                      and (f.kind, f.page) == (e.kind, e.page)), None)
        if check is not None:
            used.add(check)
            marks[i] = ("referred", check)
        else:
            marks[i] = ("missed", None)
    for j, f in enumerate(found):
        claim = {"kind": f.kind, "page": f.page}
        if f.reason:
            require(f.reason in REASONS)
            claim.update(state="check", reason=REASONS.index(f.reason))
        else:
            x = as_target(f)
            match = next((i for i, m in enumerate(marks) if m == ("correct", j)), None)
            if match is None:
                claim.update(state="extra", conditional=any(
                    to_target(r).stamp() == x.stamp() for r in possible))
                claim["fields"] = [[int(x.kind == e.kind), int(x.day == e.day),
                                   int(x.at == e.at), int(x.page == e.page)] for e in facts]
            else:
                src = direct[match]
                room = src["room"]
                room_state = "absent" if not f.room else "match" if f.room == room else (
                    "prefix" if room.startswith(f.room + ".") else "different")
                old = f.previous.isoformat() if f.previous else ""
                claim.update(state="correct", room=room_state,
                             moscow=f.zone == "Москва", zone_given=bool(f.zone),
                             old="absent" if not old else "match" if old == src["old"] else "different")
        claims.append(claim)
    for status in ("correct", "referred", "missed"):
        require(sum(m[0] == status for m in marks) == sum(row[status] for row in stats.values()))
    require(sum(c["state"] == "extra" for c in claims) == sum(row["extra"] for row in stats.values()))
    return dict(outcome=[m[0] for m in marks], claims=claims,
                reference_filter=detail.exclusion or "complete", readable=bool(d.pages))


def get_answers(z, variant, data):
    docs, answers, refs, machine = [], {"basic": {}, "dictionary": {}}, {}, {}
    n_secondary = 0
    filled = Counter()
    for i, r in enumerate(data):
        ident = str(i)
        item = z.getinfo(f"{'o' if variant == 'original' else 'w'}/{i}.pdf")
        require(0 < item.file_size <= 32 * 1024**2)
        raw = z.read(item)
        digest = sha256(raw).hexdigest()
        require(digest == r["sha"][int(variant == "copy")])
        pages = read_pdf(raw)
        if len(pages) != r["n"]:
            pages = ()
        for mode in answers:
            options = {"dictionary": mode == "dictionary"}
            found = recognize(pages, **options) if pages else []
            require(not pages or found == recognize(pages, **options))
            answers[mode][ident] = found

        # Разметка не передаётся в recognize. Данные для сравнения готовим после вызовов.
        targets = tuple(to_target(e) for e in r["expected"] if e["action"] in KINDS)
        tags = tuple({"Код": ident, "Группа акта": ident, "Страница": str(t.page),
                      "Местная дата и время": f"{t.day} {t.at}"} for t in targets)
        doc = Copy(ident, str(r["case"]), digest, r["n"], pages, tags)
        docs.append(doc)
        other = read_again(raw)
        other_ok = len(other) == r["n"] and all(x.strip() for x in other)
        n_secondary += other_ok
        machine[ident] = verify(pages, other, tags)
        # Независимый эталон известен и при отказе машинного чтения.
        refs[ident] = Audit(targets, len(tags), len(tags), None)
        filled.update(t.kind for t in targets)
    clusters = groups(docs)
    require(len(clusters) == len(docs) == 150)
    require(len({d.case for d in docs}) == 54 and sum(d.count for d in docs) == 435)
    require(filled == {"set": 46, "move": 23, "break": 17})
    require(sum(s["action"] == "conditional" for r in data for s in r["expected"]) == 5)
    output = {}
    for mode, findings in answers.items():
        rows, totals = summarize(clusters, refs, findings)
        filtered, baseline = summarize(clusters, machine, findings)
        details = [public_row(d, data[i]["expected"], findings[d.key], machine[d.key])
                   for i, d in enumerate(docs)]
        for kind in KINDS:
            r = rows[kind]
            require(r["expected"] == r["correct"] + r["referred"] + r["missed"])
            require(r["automatic"] == r["correct"] + r["extra"])
        require(totals["evaluated"] == 150 and totals["positive"] == 85 and totals["negative"] == 65)
        output[mode] = {"totals": totals, "kinds": rows, "records": details,
                        "checked_by_protocol": dict(totals=baseline, kinds=filtered)}
    output["readers"] = {"primary": sum(bool(d.pages) for d in docs), "secondary": n_secondary,
                         "pages": sum(len(d.pages) for d in docs)}
    return output


def run():
    path = Path("/input.zip")
    require(sha256(path.read_bytes()).hexdigest() == INPUT_SHA)
    with ZipFile(path) as z:
        require(len(z.infolist()) == 301)
        meta = z.read("blank.json")
        require(sha256(meta).hexdigest() == INDEX_SHA)
        docs = json.loads(meta)
        return dict(reference=REFERENCE, original=get_answers(z, "original", docs),
                    copy=get_answers(z, "copy", docs))


def show(result):
    require(result["reference"] == REFERENCE)
    print("REFERENCE", REFERENCE)
    for source in ("original", "copy"):
        print("READ", source, result[source]["readers"])
        for mode in ("basic", "dictionary"):
            summary = result[source][mode]
            print("SUMMARY", source, mode, summary["totals"])
            for k in KINDS + ("conflict",):
                print("RESULT", source, mode, k, summary["kinds"].get(k, {}))
            keep = summary["checked_by_protocol"]
            print("AUTOMATED REFERENCE FILTER", source, mode, keep["totals"])


if __name__ == "__main__":
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            if "--summary" in sys.argv:
                payload = json.load(sys.stdin)
            else:
                payload = run()
        if "--summary" in sys.argv:
            show(payload)
        else:
            print(json.dumps(payload, sort_keys=True, ensure_ascii=True))
    except Exception as error:
        trace = error.__traceback__
        while trace:
            filename = Path(trace.tb_frame.f_code.co_filename)
            if filename.parent == Path("/study"):
                print("check failed", filename.name, trace.tb_lineno, file=sys.stderr)
            trace = trace.tb_next
        sys.exit(1)
