"""Снимки из отдельного браузера сбора. Совпадение по дате или названию запрещено."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import re

from corpus import require


LEVELS = {"Первая инстанция": 1, "Апелляция": 2, "Кассация": 3}
CLOCK = re.compile(r"Дата и время судебного заседания:?\s+(\d\d\.\d\d\.\d{4}),?\s+(\d\d:\d\d)(?:\s+МСК)?(?:,.*)?", re.I)


def utc(raw):
    return datetime.fromtimestamp(int(re.fullmatch(r"/Date\((\d+)\)/", raw)[1]) / 1000, timezone.utc)


def printable(r):
    """Читаем местные часы только с подписью источника. Поле сервера не задаёт пояс суда."""
    if not r["time"] or len(r["lines"]) != 1 or r["deleted"] or r["timesOutside"]:
        return None
    line = r["lines"][0]
    m = CLOCK.fullmatch(line)
    if not m or len(re.findall(r"\d{1,2}:\d\d", line)) != 1:
        return None
    t = datetime.strptime(m[1] + " " + m[2], "%d.%m.%Y %H:%M")
    # Сверка сериализации с надписью, без пересчёта времени заседания.
    if t != (utc(r["time"]) + timedelta(hours=3)).replace(tzinfo=None):
        return None
    return t.strftime("%Y-%m-%d %H:%M")


def court_matches(source, r):
    if r["level"] != LEVELS[source["level"]]:
        return False
    if r["court"] == source["court"]:
        return True
    short = re.fullmatch(r"(\d+) ААС", source["court"])
    return bool(short and r["level"] == 2 and r["tag"] == short[1] + "AAS" and
                r["court"] == short[1] + " арбитражный апелляционный суд")


def room(value):
    # Сравнивается только номер. Полная подпись остаётся в выписке.
    text = re.sub(r"\s+", " ", value.lower().strip())
    number = r"(\d+(?:[.-]\d+)*[а-яa-z]?)"
    plain = re.fullmatch(r"(?:№\s*)?" + number, text)
    if plain:
        return plain[1]
    named = re.fullmatch(
        r"(?:корп\.\s*\d+\s+)?(?:зал(?: (?:судебных )?заседаний)?|каб\.?|кабинет|к\.)\s*(?:№\s*)?"
        + number + r"(?:\s+(?:[а-яё-]+ д\.\s*\d+|\(\d+ этаж\)))?", text)
    return named[1] if named else text


def kind(title):
    """Тема нужна для разбора расхождений. Ею нельзя подтвердить время."""
    if re.search(r"перерыв", title, re.I):
        return "break"
    if re.search(r"отлож|перенос|перенести", title, re.I):
        return "move"
    if re.search(r"назнач\w* (?:дел[ао] к |(?:предварительн\w+ )?судебн\w+ заседани)", title, re.I):
        return "set"
    return ""


def span(values):
    return [min(values), max(values)] if values else []


def view(source, receipts):
    """Нет доступа ни к PDF, ни к порядку/меткам для оценки распознавателя."""
    index = source["source"]
    require(len(index) == len({d["doc"] for d in index}) == len({d["sha"] for d in index}) == 150)
    cases = {d["case"]: d["group"] for d in index}
    require(len(cases) == len(set(cases.values())) == 54)
    accepted = {r["sha"]: r["at"] for r in receipts}
    require(accepted.keys() <= {d["sha"] for d in index})
    stages = {d["case"]: d["stages"] for d in index}
    history = source["history"]
    pages = defaultdict(list)
    links = defaultdict(list)
    case_sections = defaultdict(set)
    distinct = set()
    valid = []
    rows, other, no_line, no_id = 0, 0, 0, 0
    for n, p in enumerate(history, 1):
        case, inst = p["case"], p["instance"]
        require(cases[case] == p["group"] and inst)
        require(p["page"] == p["requested"] and p["size"] == p["capacity"])
        require(p["count"] == len(p["rows"]) and p["count"] <= p["size"])
        require(0 < p["page"] <= p["pages"] and p["pages"] == -(-p["total"] // p["size"]))
        require(abs((utc(p["server"]) - datetime.fromisoformat(p["saved_utc"])).total_seconds()) < 300)
        pages[case, inst, p["page"]].append(p)
        case_sections[case].add(inst)
        for pos, r in enumerate(p["rows"], 1):
            require(r["case"] == case and pos == r["position"])
            rows += 1
            other += r["instance"] != inst
            moment = printable(r)
            no_line += bool(r["time"] and not r["lines"])
            if moment:
                valid.append((case, r["instance"], r["court"], moment, room(r["place"])))
                no_id += not r["doc"]
            if r["doc"]:
                require(r["instance"])
                links[case, r["doc"]].append(dict(r, page=n, section=inst, saved=p["saved_utc"],
                                                  moment=moment, server=utc(p["server"]).isoformat()))
            distinct.add((case, inst, p["page"], pos, r["doc"], r["issued"], r["time"]))
    complete_sections = set()
    for copies in pages.values():
        copies.sort(key=lambda p: p["saved_utc"])
    for case, inst, number in pages:
        if number != 1:
            continue
        first = pages[case, inst, 1][-1]
        parts = [pages.get((case, inst, k), []) for k in range(1, first["pages"] + 1)]
        if (all(parts) and all(p["total"] == first["total"] for part in parts for p in part)
                and sum(part[-1]["count"] for part in parts) == first["total"]):
            complete_sections.add((case, inst))
    full = {c for c, count in stages.items() if count and count == len(case_sections[c]) and
            all((c, inst) in complete_sections for inst in case_sections[c])}
    results = {}
    for d in index:
        case = d["case"]
        evidence = sorted(links[case, d["doc"]], key=lambda r: (r["saved"], r["page"], r["position"]))
        slot, faults = None, []
        if not evidence:
            status = "not_in_page" if case_sections[case] else "no_snapshot"
        else:
            if any(not r["act"] or r["deleted"] for r in evidence):
                faults.append("статус")
            if any(not court_matches(d, r) for r in evidence):
                faults.append("суд или инстанция")
            if any(r["instance"] != r["section"] for r in evidence):
                faults.append("производство строки отличается от раздела")
            if len({(r["instance"], r["issued"], r["time"], r["moment"], room(r["place"]),
                     r["kind"], r["tag"]) for r in evidence}) != 1:
                faults.append("разные версии строки")
            if any((r["lines"] or r["time"]) and not r["moment"] for r in evidence):
                faults.append("неподтверждённые часы в строке")
            if faults:
                status = "uncertain"
            else:
                slot = evidence[-1]["moment"]
                status = "timed" if slot else "empty"
        results[d["key"]] = dict(source=d, rows=evidence, status=status, faults=faults, slot=slot,
                                 receipt=accepted.get(d["sha"]), full=case in full)
    attached = [r for r in results.values() if r["status"] in ("timed", "empty")]
    timed = [r for r in attached if r["slot"]]
    sources = [(r["source"]["case"], r["rows"][-1]["instance"], r["rows"][-1]["court"],
                r["slot"], room(r["rows"][-1]["place"])) for r in timed]
    stats = dict(pages=len(history), different_pages=len(pages), rows=rows, distinct_positions=len(distinct),
                 cases=sum(bool(s) for s in case_sections.values()), sections=sum(map(len, case_sections.values())),
                 complete_sections=len(complete_sections), full_cases=len(full),
                 unknown_sections=sum(not n for n in stages.values()), different_instance=other,
                 received=span([p["saved_utc"][:19] for p in history]),
                 pdf_received=span(list(accepted.values())), receipt_count=len(accepted),
                 dated_rows=len(valid), no_doc=no_id, no_line=no_line,
                 calendar_keys=len(set(valid)), calendar_cases=len({x[0] for x in valid}),
                 calendar_range=span([x[3][:10] for x in valid]), buckets=Counter(r["status"] for r in results.values()),
                 linked_rows=sum(len(r["rows"]) for r in results.values()),
                 attached_cases=len({r["source"]["case"] for r in attached}),
                 tied_cases=len({x[0] for x in sources}), tied_keys=len(set(sources)),
                 tied_range=span([r["slot"][:10] for r in timed]),
                 timed_before_pdf=sum(bool(r["receipt"]) and datetime.fromisoformat(r["rows"][0]["saved"]) < datetime.fromisoformat(r["receipt"]) for r in timed),
                 timed_with_receipt=sum(bool(r["receipt"]) for r in timed),
                 timed_rooms=sum(bool(r["rows"][-1]["place"]) for r in timed),
                 timed_zones=sum("МСК" in r["rows"][-1]["lines"][0].upper() for r in timed))
    stats["alias_acts"] = sum(r["rows"][-1]["court"] != r["source"]["court"] for r in attached)
    stats["timed_alias"] = sum(r["rows"][-1]["court"] != r["source"]["court"] for r in timed)
    stats["cases_any_page_missing"] = len({case for (case, inst, page) in pages
                                          if (case, inst) not in complete_sections})
    stats["reported_total"] = sum(v[-1]["total"] for (case, inst, page), v in pages.items() if page == 1)
    stats["observed_total"] = sum(v[-1]["count"] for v in pages.values())
    stats["calendar_without_eligible_row"] = len(set(valid) - set(sources))
    stats["calendar_day_minutes"] = len({r[:4] for r in valid})
    stats["distinct_linked_day_minutes"] = len({r[:4] for r in sources})
    stats["missing_slots"] = sum(bool(r["lines"] or r["time"]) and not printable(r)
                                 for p in history for r in p["rows"])
    stats["bound_copies"] = sum(len(d["rows"]) - 1 for d in timed)
    stats["rows_incomplete_cases"] = sum(not d["full"] for d in timed)
    stats["timed_issue_range"] = span([datetime.strptime(d["rows"][-1]["issued"], "%d.%m.%Y").date().isoformat()
                                      for d in timed])
    return results, stats
