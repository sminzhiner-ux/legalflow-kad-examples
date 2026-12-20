"""Сопоставление после закрытия ответов. Возвращаем только счётчики."""

from collections import Counter, defaultdict
from datetime import date, time
import json
from pathlib import Path

from corpus import require, rows
from extract import Finding
from frozen import PACK, clean, dataset, guarded, read
import measure
from pairing import classify
from snapshot import view


VIDEO = "Сверьте время суда и место участия по видеосвязи"


def convert(row):
    r = dict(row)
    del r["video"]
    require(r.pop("conditional") == (r["reason"] == measure.CONDITION))
    for name, cls in (("day", date), ("previous", date), ("at", time)):
        if r[name]:
            r[name] = cls.fromisoformat(r[name])
    return Finding(**r)


def load_answers():
    index = defaultdict(list)
    outputs = list(Path("/answers").glob("*-*"))
    require(len(outputs) == 301)
    for path in outputs:
        record = json.loads(path.read_bytes())
        index[path.name.partition("-")[0]].append(record)
    return index


def main():
    # Для нового повода проверки добавлено только имя. Условия зачёта № 25
    # (вид, страница, якорь, дата и минута) не меняются.
    measure.REASONS += (VIDEO,)
    baseline = json.loads(Path("/answers/a952c80.json").read_bytes())
    counts = Counter()
    groups = defaultdict(Counter)
    alerts = Counter()
    access = Counter()
    openings = Counter()
    flags = Counter()
    videos = Counter()
    annotated, scores, former = [], [], []
    # Номера групп локальны для каждой части. Для сводки берём проверенный
    # ключ дела из прежнего общего реестра. Метки и порядок не меняем.
    cases = {r["id"]: r["case"] for r in rows(PACK / "inventory.csv")}
    require(len(cases) == 301 and len(set(cases.values())) == 77)
    parts = {}
    answers = load_answers()
    kad, _ = view(read("projection.json"), read("receipt.json"))
    for tag in ("early", "late"):
        docs, meta = dataset(tag)
        start = len(scores)
        old = baseline[tag]["records"]
        require(len(old) == len(docs) == len(meta))
        for i, (doc, record, prior) in enumerate(zip(docs, meta, old, strict=True)):
            answer = answers[doc.digest].pop()
            require(doc.key == prior["key"] and i == prior["i"])
            findings = [convert(r) for r in answer["findings"]]
            before = prior["score"]
            after = measure.assess(record["labels"], findings, doc.pages if not answer["warning"] else ())
            if i != prior["primary"]:
                counts["copies"] += 1
                continue
            annotated.append(dict(record, case=cases[doc.key]))
            former.append(before)
            scores.append(after)
            counts["unique"] += 1
            counts["validated_bytes"] += 1
            source = kad[doc.key] if tag == "late" else dict(status="no_snapshot", rows=[], slot=None)
            pair = classify([clean(f) for f in findings], source)
            access[source["status"] + "_documents"] += 1
            openings["with_card"] += bool(pair["joint_open"])
            openings["rooms"] += pair["rooms"] == "different"
            openings["link"] += pair["bucket"] == "uncertain"
            openings["video"] += any(f.reason == VIDEO for f in findings)
            openings["additional"] += bool(pair["joint_open"] and not pair["pdf_open"])
            conditions = sum(r["conditional"] for r in answer["findings"])
            counts["conditional_flags"] += conditions
            counts["more_than_one_direct"] += sum(not r["reason"] for r in answer["findings"]) > 1
            counted = {c["label"]: j for j, c in enumerate(after["claims"]) if "label" in c}
            direct = 0
            for j, (label, a, b) in enumerate(zip(record["labels"], before["outcome"], after["outcome"], strict=True)):
                groups[a][b] += 1
                if label["action"] == "conditional":
                    continue
                direct += 1
                access[source["status"] + "_orders"] += 1
                if a != "correct":
                    counts["difficult"] += 1
                    # Два прежних исключения фиксируем до чтения нового результата.
                    need = "video" if a == "missed" else "two_times"
                    alerts[need + "_" + b] += 1
                    if b == "referred":
                        result = findings[counted[j]]
                        alerts[need + "_page_and_anchor"] += 1
                        alerts[need + "_reason_verified"] += (
                            result.reason == VIDEO if need == "video" else
                            result.reason in ("Несколько указаний времени", "Несколько указаний часового пояса"))
                if b != "correct":
                    continue
                raw = answer["findings"][counted[j]]
                z = raw["zone"]
                explicit = z and "без уточнения" not in z
                flags["explicit_zone" if explicit else "no_definite_zone"] += 1
                if not pair["paired"]:
                    flags["no_link"] += 1
                elif not explicit:
                    flags["link_but_no_definite_zone"] += 1
                else:
                    flags["link_and_explicit_zone"] += 1
                flags["multiple_numbers_or_subjects"] += bool(answer["separate"])
                flags["no_number"] += not answer["numbers"]
                eligible_number = len(answer["numbers"]) == 1 and not answer["separate"]
                unique = sum(not r["conditional"] for r in answer["findings"]) == 1
                if pair["paired"] and explicit and eligible_number and unique:
                    flags["link_zone_number_single"] += 1
                else:
                    flags["missing_minimum"] += 1
                if raw["video"]:
                    videos["direct"] += 1
                    videos["room_withheld"] += bool(raw["room"])
            counts["multiple_direct_acts"] += direct > 1
            counts["conditions_and_direct"] += bool(direct and direct < len(record["labels"]))
        parts[tag] = measure.summarize(annotated[start:], scores[start:])["totals"]
    require(all(not values for values in answers.values()))
    require(counts["unique"] == 296 and counts["copies"] == 5 and counts["difficult"] == 2)
    require(sum(groups["correct"].values()) == 174 and sum(groups["conditional"].values()) == 9)
    metrics = measure.summarize(annotated, scores)
    require(metrics["totals"]["cases"] == 77 and metrics["totals"]["pages"] == 920)
    previous = measure.summarize(annotated, former)
    require(previous["totals"]["correct"] == 174 and previous["totals"]["missed"] == 1)
    require(metrics["totals"]["expected"] == 176 and metrics["kinds"]["conditional"]["expected"] == 9)
    return dict(parts=parts, previous=previous, before_after=groups, counts=counts, difficulties=alerts,
                alignment=access, time_basis=flags, openings=openings, video=videos, **metrics)


if __name__ == "__main__":
    guarded(main)
