"""Разовый прогон на стандартном сервере GitHub. В журнале только итоги."""
import csv
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

binary = Path(sys.argv[1]).resolve()


def rows(name):
    with open(name, encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream, delimiter=";"))


def pdfs():
    documents = rows("manifest.csv")
    pages = {}
    for doc in documents:
        key = doc["id"]
        file = Path("pdf", key + ".pdf")
        assert key not in pages
        assert hashlib.sha256(file.read_bytes()).hexdigest() == doc["sha256"]
        text = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", str(file), "-"],
            capture_output=True, check=True, timeout=30,
        ).stdout.decode("utf-8")
        parts = text.rstrip("\n\f").split("\f")
        assert len(parts) == int(doc["pages"]), key
        pages[key] = [re.sub(r"[^а-я0-9]", "", p.lower().replace("ё", "е")) for p in parts]
    assert len(pages) == len(list(Path("pdf").glob("*.pdf"))) == 151
    print("Документы и страницы", len(pages), sum(map(len, pages.values())), flush=True)
    return pages


def evidence(pages):
    months = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
    dates = {}
    for row in rows("schedule.csv"):
        doc = row["Код"]
        page = pages[doc][int(row["Страница"]) - 1]
        date = datetime.fromisoformat(row["Местная дата и время"])
        forms = [date.strftime("%d%m%Y"), f"{date.day}{months[date.month - 1]}{date.year}"]
        assert any(form in page for form in forms), doc
        assert re.search(fr"{date.hour}(?:часов|часа|час|ч)?{date.minute:02d}", page), doc
        key = (row["История"], doc)
        assert key not in dates
        dates[key] = row
    assert len(dates) == 91
    print("Сверено дат и времени на указанных страницах", len(dates), flush=True)
    return dates


def run(cmd, scenario, db):
    file = db.with_suffix(".json")
    file.write_text(json.dumps(scenario), encoding="utf-8")
    result = subprocess.run(
        [str(binary), cmd, str(file), "--db", str(db)], cwd=db.parent,
        capture_output=True, timeout=20, env={"LANG": "C.UTF-8"},
    )
    assert result.returncode == 0, scenario["hearing"]["hearing_id"]
    return result.stdout.decode("utf-8")


def counts(db):
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        return tuple(con.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                     for name in ("reports", "positions", "pending"))


def check(scenario, db, dates, used):
    name = scenario["hearing"]["hearing_id"]
    reports = scenario["reports"]
    before = counts(db) if db.exists() else (0, 0, 0)
    uid = None
    changes = 0
    last = None
    for pos, record in enumerate(reports):
        key = (name, record["record_id"])
        assert key not in used
        used.add(key)
        expected = dates[key]
        assert expected["Группа акта"] == record["act_id"]
        assert expected["Код дела"] == scenario["hearing"]["case_id"]
        assert record["source"] == "pdf"
        part = dict(scenario, offset=pos, reports=[record], as_of=record["act_date"] + "T00:00:00Z")
        plan = run("replay", part, db)
        assert "На сверку" not in plan
        moment = datetime.fromisoformat(expected["Местная дата и время"])
        assert moment.strftime("%d.%m.%Y %H:%M") in plan.splitlines()[-1]
        lines = run("calendar", part, db).splitlines()
        start = expected["Ожидаемое начало UTC"]
        assert [s for s in lines if s.startswith("DTSTART:")] == ["DTSTART:" + start]
        assert "SEQUENCE:" + expected["Порядок"] in lines
        new_uid, = [s for s in lines if s.startswith("UID:")]
        assert uid is None or uid == new_uid
        uid = new_uid
        changes += int(start != last)
        last = start
    assert counts(db) == (before[0]+len(reports), before[1]+len(reports), before[2]+changes)
    saved = run("calendar", scenario, db)
    run("replay", scenario, db)
    run("replay", dict(scenario, reports=[reports[0]], offset=len(reports)), db)
    assert counts(db) == (before[0]+len(reports), before[1]+len(reports)+1, before[2]+changes)
    assert saved == run("calendar", dict(scenario, reports=[]), db)
    return uid, saved


def main():
    dates = evidence(pdfs())
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        db = path / "chronology.db"
        reverse = path / "reverse.db"
        cases = [json.loads(p.read_text()) for p in sorted(Path("inputs").glob("*.json"))]
        used, uids, calendars = set(), set(), []
        for case in cases:
            uid, saved = check(case, db, dates, used)
            assert uid not in uids
            uids.add(uid)
            calendars.append(saved)
            backward = dict(case, reports=case["reports"][::-1])
            run("replay", backward, reverse)
            assert saved == run("calendar", case, reverse)
        assert used == set(dates)
        assert len(uids) == 29
        assert counts(db) == (91, 120, 84)
        assert counts(reverse) == (91, 91, 29)
        for case, content in zip(cases, calendars):
            assert run("calendar", dict(case, reports=[]), db) == content
        print("Истории, записи, задания", len(uids), len(used), counts(db)[2], flush=True)
        print("Повтор после открытия, запоздалые копии и обратный порядок проверены", flush=True)
        pair = json.loads(Path("same-title.json").read_text())
        a, b = pair["reports"]
        assert a["act"] == b["act"] and a["act_id"] != b["act_id"]
        test = path / "pair.db"
        run("replay", dict(pair, reports=[a]), test)
        initial = run("calendar", pair, test)
        run("replay", pair, test)
        plan = run("replay", dict(pair, reports=[]), test)
        assert "На сверку" in plan and b["record_id"] in plan
        assert run("calendar", pair, test) == initial
        assert counts(test) == (2, 2, 1)
        print("Отдельно проверены два одноимённых акта без второго назначения", flush=True)


try:
    main()
except Exception as error:
    trace = error.__traceback__
    while trace.tb_next and trace.tb_next.tb_frame.f_code.co_filename == __file__:
        trace = trace.tb_next
    label = str(error) if isinstance(error, AssertionError) else ""
    print("Расхождение в строке", trace.tb_lineno, type(error).__name__, label)
    sys.exit(1)
