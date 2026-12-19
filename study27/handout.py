"""Выписка для владельца. Выходит с сервера только в зашифрованном виде."""

from collections import Counter
from html import escape
import json
from pathlib import Path
import re

from corpus import require
from snapshot import printable


OUT = Path("/export")
OLD, NEW = "c571796", "a952c80"
NAMES = {"set": "Назначение", "move": "Перенос", "break": "После перерыва",
         "cancel": "Отмена", "conditional": "Условная дата"}
GRADE = dict(correct="найдено", conditional="условие отмечено", missed="нет адресного сигнала",
             referred="сверить", extra="лишний ответ", unrelated="сигнал без зачёта")
PAIR = dict(partial="Один момент совпал, второе время только в PDF", agree="Часы совпали", prefer_pdf="Разные часы, выбрано время из PDF",
            kad_only="Часы только у КАД, сверить", kad_review="КАД указал время, PDF требует сверки",
            unclear="Неясная связь, без выбора", uncertain="Строка КАД требует сверки",
            pdf_only="В строке КАД нет времени", neither="У обоих нет однозначного времени",
            no_snapshot="Нет сохранённой истории", not_in_page="Нет строки акта в сохранённой части")
FIELD = dict(equal="совпал", different="различается", not_paired="нет пары", pdf_only="только в PDF",
             kad_only="только у КАД", neither="не указан", explicit_both="указан у обоих")


def safe(value):
    return escape(re.sub(r"\s+", " ", str(value or "")).strip()).replace("|", "&#124;").replace("[", "&#91;").replace(chr(96), "&#96;")


def stamp(value):
    return value[:19].replace("T", " ") + " UTC" if value else "нет отметки"


def written(place, lines):
    place.write_text("\n".join(lines) + "\n", encoding="utf-8")


def link(doc, page=1, prefix=""):
    require(1 <= page <= doc["pages"] and re.fullmatch("[DZK][0-9]{3}", doc["key"]))
    folder = "control" if doc["tag"] == "early" else "repeat"
    path = "../../KAD-20261218-25c/review/" + folder + "/originals/" + doc["key"] + ".pdf"
    return f"[{doc['key']}, стр. {page}]({prefix}{path}#page={page})"


def display_slot(value):
    day, clock = value.split(" ")
    return ".".join(day.split("-")[::-1]) + " " + clock


def show_pdf(doc, prefix=""):
    output = []
    for f, claim in zip(doc["findings"], doc["score"]["claims"], strict=True):
        text = f["reason"] or display_slot(f["day"] + " " + f["at"])
        if not f["reason"]:
            text = ", ".join(filter(None, (text, "зал " + f["room"] if f["room"] else "", f["zone"])))
        result = GRADE[claim["state"]]
        gaps = ["зал" if k == "room" else "прежняя дата" if k == "previous" else "пояс"
                for k in ("room", "previous", "zone") if claim.get(k) in ("missing", "wrong")]
        if gaps:
            result += ", требуется сверка (" + ", ".join(gaps) + ")"
        output.append(link(doc, f["page"], prefix) + " " + safe(text) + " (" + result + ")")
    fallback = doc["marks"][0]["page"] if doc["marks"] else 1
    return "<br>".join(output) or link(doc, fallback, prefix) + " нет сигнала"


def describe(doc, mark=None):
    e = doc["evidence"]
    status = PAIR[doc["pair"]["bucket"]]
    if e["status"] == "no_snapshot" and doc["tag"] == "early":
        return status
    if e["slot"]:
        if mark and mark["action"] == "conditional" and doc["stats"]["conditional_with_first"]:
            status = "Только первое назначение"
        status += ", " + display_slot(e["slot"])
    if doc["pair"]["rooms"] == "different":
        status += ". Расхождение в номере зала"
    elif doc["pair"]["rooms"] == "kad_only":
        status += ". Помещение только у КАД"
    return "[" + status + "](kad/" + doc["key"] + ".md)"


def notice(d):
    return (d["pair"]["joint_open"] or d["pair"]["bucket"] not in ("agree", "neither") and d["tag"] == "late" or
            d["pair"]["rooms"] == "kad_only" or d["stats"].get("kad_type_different") or
            "missed" in d["score"]["outcome"] or
            any(c["state"] == "extra" or any(c.get(field) in ("missing", "wrong")
                for field in ("room", "zone", "previous")) for c in d["score"]["claims"]))


def record(doc, other, source):
    e = doc["evidence"]
    name = doc["key"]
    s = e["source"]
    lines = [f"# {name}. Сохранённые строки КАД",
             "", "[К перечню](../register.md) · [К разбору](../details.md) · " + link(doc, 1, "../"),
             "", f"{safe(s['court'])}. {s['level']}. Группа {doc['group']}.",
             "", "Дата сохранения PDF по журналу - " + stamp(e["receipt"]) + ".",
             "", "Для сверки с исходным указателем приведены отпечатки идентификаторов.",
             "", f"- Карточка {s['case']}", f"- Акт {s['doc']}",
             "", "## Как прочитаны источники", ""]
    for version, item in ((OLD, doc), (NEW, other)):
        pair = item["pair"]
        lines.extend([f"**{version}**. {PAIR[pair['bucket']]}. Зал - {FIELD[pair['rooms']]}. "
                      f"Пояс - {FIELD[pair['zones']]}.", "", show_pdf(item, "../").replace("<br>", "\n\n"), ""])
    for mark in doc["marks"]:
        lines.append("- " + link(doc, mark["page"], "../") + " " + NAMES[mark["action"]] + ", " +
                     display_slot(mark["day"] + " " + mark["at"]) +
                     (", зал " + safe(mark["room"]) if mark["room"] else "") +
                     (", " + safe(mark["zone"]) if mark["zone"] else "") + " по разметке.")
    if doc["pair"]["rooms"] == "different":
        lines.extend(["", "**Причина сверки**. Дата и минута совпадают, номера помещений различаются. "
                      "Проверить зал по первоисточнику."])
    if doc["pair"]["bucket"] == "partial":
        lines.extend(["", "**Два назначения**. Одна строка КАД подтверждает только своё время. "
                      "Второе время не отменяется и не сливается с первым."])
    if doc["pair"]["type"] and any(mark["action"] != "conditional" and mark["action"] != doc["pair"]["type"]
                                   for mark in doc["marks"]):
        lines.extend(["", "**Тема**. В заголовке КАД и в разметке текста действия обозначены по-разному. "
                      "Темы не использовались как ключ."])
    if e["faults"]:
        lines.extend(["", "**Без выбора**. " + ", ".join(e["faults"]) + "."])
    if e["status"] == "no_snapshot":
        lines.extend(["", "Есть указатель на акт. Сам ответ с хронологией не сохранился."])
    elif not e["rows"]:
        lines.extend(["", "В доступной части нет строки с идентификатором этого акта. "
                      "Соседняя дата в том же деле не устанавливает связь."])
    for row in e["rows"]:
        page = source["history"][row["page"] - 1]
        lines.extend(["", f"## Снимок {row['page']}, страница {page['page']} из {page['pages']}, строка {row['position']}",
                      "", "Сохранено " + stamp(row["saved"]) + ". Время на сервере - " + stamp(row["server"]) + ".",
                      "", "Отпечаток ответа " + page["response_sha"] + ".",
                      "", "Раздел " + row["section"] + ". Производство строки " + row["instance"] + ".",
                      "", f"{safe(row['court'])}, {safe(row['form'])}. Дата строки - {safe(row['issued'])}. "
                      "Заголовок - " + safe(row["kind"]) + ".",
                      "", "Поле времени - " + safe(row["time"] or "пусто") + ". Помещение - " + safe(row["place"] or "нет") + ".",
                      "", *(["- " + safe(x) for x in row["lines"]] or ["Подписи с датой и временем заседания нет."])])
    lines.extend(["", "Время публикации, дата строки и порядок загрузки не заменяют время заседания. "
                  "Отпечатки не подтверждают подпись суда. Повторные наблюдения показаны отдельно."])
    written(OUT / "kad" / (name + ".md"), lines)


def deliver(versions, source, stats):
    old, new = versions[OLD], versions[NEW]
    (OUT / "kad").mkdir(exist_ok=True)
    table = ["| PDF и разметка | PDF c571796 | PDF a952c80 | Сведения КАД и сопоставление с c571796 |",
             "| --- | --- | --- | --- |"]
    report = ["# Какие документы проверить", "",
              "Сверка № 27 по сохранённым данным. [Все 296 актов](register.md) · [Снимки по разделам](history.md)",
              "", "Время по разметке № 25 приведено отдельно от результатов обеих версий PDF. "
              "Разные заседания в одной фразе сохраняют собственные результаты. "
              "Пять повторных экземпляров исключены. Переход к странице зависит от программы просмотра PDF.", "",
              "## Два пропуска, четыре сверки и девять условий", "",
              "Для условных дат в последнем столбце показано время первого заседания. Условие остаётся в PDF.", "",
              "| Страница и основание | По разметке | c571796 | a952c80 | КАД |", "| --- | --- | --- | --- | --- |"]
    attention = table.copy()
    index = ["# Сопоставление всех разных актов", "", "[К спорным случаям](details.md) · [К хронологии](history.md)",
             "", "Разметка указана в первом столбце. Часы в КАД относятся к связанному акту. "
             "Отсутствие снимка не означает отсутствия заседания.", "", *table]
    special = 0
    changes = Counter()
    for key, before in sorted(old.items()):
        after = new[key]
        expected = []
        if before["tag"] == "late":
            record(before, after, source)
        for i, mark in enumerate(before["marks"]):
            prior, later = [d["score"]["outcome"][i] for d in (before, after)]
            action = mark["action"]
            changes[("condition" if action == "conditional" else "direct") + "/" + prior + "/" + later] += 1
            when = display_slot(mark["day"] + " " + mark["at"])
            anchor = link(before, mark["page"]) + " " + NAMES[action].lower()
            expected.append(anchor + " " + when)
            if prior != "correct":
                special += 1
                report.append(f"| {anchor} | {when} | {GRADE[prior]} | {GRADE[later]} | {describe(before, mark)} |")
        ref = "<br>".join(expected) or link(before) + " без нового распоряжения"
        row = f"| {ref} | {show_pdf(before)} | {show_pdf(after)} | {describe(before)} |"
        index.append(row)
        if notice(before) or notice(after):
            attention.append(row)
    require(special == 15)
    stats["transitions"] = changes
    report.extend(["", "## Предупреждения, расхождения и пропуски реквизитов", "",
                   "В таблицу входят также даты на сверке и незачтённые сигналы. "
                   "При отсутствии распоряжения ссылка на документ ведёт на первую страницу.", "", *attention])
    written(OUT / "details.md", report)
    written(OUT / "register.md", index)
    history = ["# Независимые записи в сохранённых разделах", "", "[К разбору](details.md) · [Все акты](register.md)",
               "", "Показаны все сохранения. Время без ссылки на акт нельзя приписать соседнему документу. "
               "Повторение записи не означает повторного назначения. Рядом с названием раздела указано число "
               "полученных строк на странице и общее число строк, заявленное КАД.", ""]
    keys = {(s["case"], s["doc"]): s["key"] for s in source["source"]}
    for i, page in enumerate(source["history"], 1):
        history.extend([f"## {i}. {page['group']}, страница {page['page']} из {page['pages']}, "
                        f"{page['count']} из {page['total']} строк", "", stamp(page["saved_utc"]) +
                        ". Отпечаток раздела " + page["instance"] + ".", ""])
        for r in page["rows"]:
            if not r["time"] and not r["lines"]:
                continue
            key = keys.get((r["case"], r["doc"]))
            where = f"[{key}](kad/{key}.md)" if key else "без прямой связи с PDF из подборки"
            clock = printable(r)
            what = display_slot(clock) if clock else "время не установлено"
            issue = " (другое производство)" if r["instance"] != page["instance"] else ""
            history.append(f"- Строка {r['position']}{issue}. {safe(r['court'])}, {safe(r['form'])}. "
                           f"{what}, {safe(r['place']) or 'помещение не указано'}. {where}.")
        history.append("")
    written(OUT / "history.md", history)
    pdfs = {link(doc).split("](")[1].split("#")[0]: doc["pages"] for doc in old.values()}
    count = 0
    for path in OUT.rglob("*.md"):
        for ref in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
            if "#page=" in ref:
                target, number = ref.split("#page=")
                if path.parent.name == "kad":
                    require(target.startswith("../"))
                    target = target[3:]
                require(1 <= int(number) <= pdfs[target])
            else:
                target = (path.parent / ref).resolve()
                require(target.is_relative_to(OUT) and target.is_file())
            count += 1
    stats["links"] = count
    written(OUT / "metrics.json", [json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True)])
