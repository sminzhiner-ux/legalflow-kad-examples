"""Раздельные прогнозы и оценка. Ни одна метка не участвует в связывании."""

from collections import Counter
import json
from pathlib import Path
import re
from zipfile import ZipFile

from corpus import require
from measure import CONDITION
from snapshot import kind, room, span, view
from frozen import guarded, PACK, read


def choice(hours, other, same_basis, unresolved):
    if not other:
        return "pdf_only" if hours else "neither"
    if not same_basis:
        return "unclear"
    if not hours:
        return "kad_review" if unresolved else "kad_only"
    if unresolved:
        return "unclear"
    if len(hours) > 1:
        # Второе прямое назначение в этом же акте сохраняется самостоятельно.
        return "partial" if hours.count(other) == 1 else "unclear"
    return "agree" if hours[0] == other else "prefer_pdf"


def classify(found, evidence):
    clear = [f for f in found if f["day"] and f["at"] and not f["reason"]]
    signals = [f for f in found if f["reason"]]
    times = [f["day"] + " " + f["at"] for f in clear]
    status, slot = evidence["status"], evidence["slot"]
    row = evidence["rows"][-1] if evidence["rows"] else {}
    risk = any(x["reason"] != CONDITION for x in signals)
    conditional = any(x["reason"] == CONDITION for x in signals)
    paired = status in ("timed", "empty")
    result = choice(times, slot, paired, risk or (conditional and times != [slot]))
    if not paired:
        result = status
    field = "not_paired"
    zone = "not_paired"
    if result in ("agree", "prefer_pdf", "partial"):
        matching = clear[times.index(slot)] if result == "partial" else clear[0]
        left, right = room(matching["room"]), room(row["place"])
        field = ("equal" if left == right else "different") if left and right else (
            "pdf_only" if left else "kad_only" if right else "neither")
        pdf_zone = matching["zone"]
        kad_zone = "МСК" in row["lines"][0].upper()
        zone = ("explicit_both" if kad_zone else "pdf_only") if pdf_zone and "без уточнения" not in pdf_zone else (
            "kad_only" if kad_zone else "neither")
    hint = kind(row.get("kind", ""))
    missing_time = status == "empty" and bool(hint)
    # Вариант для измерения нагрузки. Новая дата без однозначного текста идёт на сверку.
    kad_signal = missing_time or status == "uncertain"
    ask = (result in ("unclear", "uncertain", "kad_review", "kad_only") or
           (missing_time and not clear) or field == "different")
    return dict(times=times, type=hint, paired=paired, bucket=result, rooms=field, zones=zone,
                pdf_open=bool(signals), kad_open=kad_signal, joint_open=bool(signals) or ask,
                # В протоколе нет автоматической подстановки из КАД в спорное место.
                picked=times if result != "unclear" else [])


def judge(doc, marks):
    """Расходуем один ответ только один раз. Общее мерило - день и минута в том же акте."""
    evidence, pair = doc["evidence"], doc["pair"]
    direct = [i for i, row in enumerate(marks) if row["action"] != "conditional"]
    conditions = [i for i in range(len(marks)) if i not in direct]
    local = [r["day"] + " " + r["at"] for r in marks]
    check = doc["score"]["outcome"]
    require(len(check) == len(marks))
    stats = Counter(acts=1, expected=len(direct), conditional=len(conditions))
    stats["conditional_marked"] = sum(check[i] == "conditional" for i in conditions)
    stats["conditional_with_first"] = sum(evidence["slot"] != local[i] and
        evidence["slot"] in pair["times"] and evidence["slot"] in {local[j] for j in direct} for i in conditions)
    stats["both_times"] = sum(local[i] == evidence["slot"] and local[i] in pair["times"] for i in direct)
    stats["only_kad"] = sum(local[i] == evidence["slot"] and local[i] not in pair["times"] for i in direct)
    stats["only_pdf"] = sum(local[i] != evidence["slot"] and local[i] in pair["times"] for i in direct)
    stats["no_time"] = sum(local[i] != evidence["slot"] and local[i] not in pair["times"] for i in direct)
    if pair["rooms"] == "different":
        stats["room_dispute_with_reference"] = sum(
            bool(marks[i]["room"]) and room(marks[i]["room"]) != room(evidence["rows"][-1]["place"])
            and local[i] == evidence["slot"] and check[i] == "correct" for i in direct)
    if pair["rooms"] == "kad_only":
        stats["room_filled_from_reference"] = sum(
            bool(marks[i]["room"]) and room(marks[i]["room"]) == room(evidence["rows"][-1]["place"])
            and local[i] == evidence["slot"] for i in direct)
    slot = evidence["slot"]
    for source, times in (("pdf", pair["times"]), ("kad", [slot] if slot else []), ("joint", pair["picked"])):
        remaining = list(times)
        failures = []
        for i in direct:
            if local[i] in remaining:
                remaining.remove(local[i])
                stats[source + "_right"] += 1
            else:
                failures.append(i)
        if source == "pdf":
            pdf_failures = failures
        stats[source + "_extra"] += len(remaining)
        stats[source + "_conditional_as_fact"] += sum(t in {local[i] for i in conditions} for t in remaining)
        stats[source + "_duplicates"] += sum(t in {local[i] for i in direct} for t in remaining)
        stats[source + "_open"] += pair[source + "_open"]
        if source == "kad":
            useful = bool(failures or conditions)
            addressed = failures[:1] if pair["kad_open"] and len(direct) == 1 else []
        else:
            useful = any(x in ("referred", "conditional") for x in check)
            addressed = [i for i in failures if check[i] == "referred"]
            if source == "joint":
                added = pair["joint_open"] and not pair["pdf_open"]
                captured = [i for i in failures if i not in addressed and
                            (local[i] == slot or (len(direct) == 1 and pair["kad_open"]))]
                if pair["joint_open"]:
                    addressed += captured
                    useful |= bool(captured or remaining or stats["room_dispute_with_reference"] or
                                   pair["bucket"] == "uncertain")
                stats["added_open"] += added
                stats["recovered_by_alert"] += len(set(addressed) & set(pdf_failures) -
                                                  {i for i in direct if check[i] == "referred"})
                stats["recovered_automatically"] += len(set(pdf_failures) - set(failures))
                stats["lost"] += len(set(failures) - set(pdf_failures))
                stats["added_needless"] += added and not useful
        stats[source + "_alerted"] += len(addressed)
        stats[source + "_silent"] += len(failures) - len(addressed)
        stats[source + "_needless"] += pair[source + "_open"] and not useful
    if slot:
        stats["time_not_in_reference"] += slot not in local
        stats["matches_explicit_condition"] += any(slot == local[i] for i in conditions)
        for i in direct:
            if local[i] == slot:
                stats["kad_type_" + ("same" if pair["type"] == marks[i]["action"] else
                                     "different" if pair["type"] else "unknown")] += 1
                place = room(evidence["rows"][-1]["place"])
                expected = room(marks[i]["room"])
                key = ("right" if place == expected else "different") if expected and place else (
                    "missing" if expected else "not_labelled")
                stats["kad_room_" + key] += 1
                break
    return dict(stats)


def aggregate(docs):
    total = Counter()
    for d in docs:
        total.update(d["stats"])
    if any(not d["pair"]["paired"] for d in docs):
        # У неподтверждённых пар нет знаменателя для КАД или результата сверки.
        return dict(acts=len(docs), cases=len({d["group"] for d in docs}), expected=total["expected"],
                    conditional=total["conditional"], pdf_right=total["pdf_right"],
                    pdf_alerted=total["pdf_alerted"], pdf_silent=total["pdf_silent"])
    require(sum(total[k] for k in ("both_times", "only_kad", "only_pdf", "no_time")) == total["expected"])
    for mode in ("pdf", "kad", "joint"):
        require(sum(total[mode + suffix] for suffix in ("_right", "_alerted", "_silent")) == total["expected"])
    days = [r["day"] for d in docs for r in d["marks"] if r["action"] != "conditional"]
    return dict(total, cases=len({d["group"] for d in docs}),
                positive_cases=len({d["group"] for d in docs if d["stats"]["expected"]}),
                range=span(days), buckets=Counter(d["pair"]["bucket"] for d in docs),
                rooms=Counter(d["pair"]["rooms"] for d in docs),
                zones=Counter(d["pair"]["zones"] for d in docs))


def compare(version, kad):
    answers = json.loads(Path("/answers", version + ".json").read_bytes())
    docs = []
    for tag in ("early", "late"):
        for row in answers[tag]["records"]:
            if row["primary"] != row["i"]:
                continue
            key = row["key"]
            evidence = kad[key] if tag == "late" else dict(status="no_snapshot", slot=None, rows=[])
            pair = classify(row["findings"], evidence)
            docs.append(dict(row, tag=tag, evidence=evidence, pair=pair))
    require(len(docs) == 296)
    # Сопоставление завершено для всех документов. Только теперь открываем эталон.
    labels = {}
    for tag in ("early", "late"):
        with ZipFile(PACK / (tag + ".zip")) as f:
            labels[tag] = json.loads(f.read("labels.json"))
    for doc in docs:
        marks = labels[doc["tag"]][doc["i"]]["labels"]
        doc["marks"] = marks
        doc["stats"] = judge(doc, marks)
    paired = [d for d in docs if d["pair"]["paired"]]
    metrics = dict(paired=aggregate(paired), timed=aggregate([d for d in paired if d["evidence"]["slot"]]),
                   all_pdf=dict(early=answers["early"]["metrics"], late=answers["late"]["metrics"]),
                   early_copies=answers["early"]["all_files"]["totals"],
                   outside=aggregate([d for d in docs if not d["pair"]["paired"]]),
                   by_status={s: aggregate([d for d in docs if d["evidence"]["status"] == s])
                              for s in sorted({d["evidence"]["status"] for d in docs})})
    # Рабочая нагрузка на всём корпусе. У дел без снимка нет оценки пользы КАД.
    metrics["workload"] = dict(
        pdf=sum(d["pair"]["pdf_open"] for d in docs),
        joint=sum(d["pair"]["joint_open"] for d in docs),
        joint_needless=sum(d["stats"]["joint_needless"] for d in docs),
        added_by_link=sum(d["pair"]["bucket"] == "uncertain" and not d["pair"]["pdf_open"] for d in docs),
        added_by_room=sum(d["pair"]["rooms"] == "different" and not d["pair"]["pdf_open"] for d in docs),
        unpaired_direct=sum(d["stats"]["expected"] for d in docs if not d["pair"]["paired"]),
        extracted_minutes=sum(len(d["pair"]["picked"]) for d in docs),
    )
    return docs, metrics


def main():
    from handout import deliver
    text = Path("/charter").read_text()
    line = next(x for x in text.splitlines() if "в КАД указано 10:00" in x and "из письма 11:00" in x)
    kad_time, pdf_time = re.findall(r"\d\d:\d\d", line)[:2]
    require(choice([pdf_time], kad_time, True, False) == "prefer_pdf")
    require(choice([pdf_time], kad_time, False, False) == "unclear")
    require(choice([pdf_time], kad_time, True, True) == "unclear")
    source = read("projection.json")
    receipts = read("receipt.json")
    kad, overview = view(source, receipts)
    # Порядок получения и повторение целой истории не должны менять результат.
    reversed_view, _ = view(dict(source, history=list(reversed(source["history"]))), receipts)
    repeated_view, _ = view(dict(source, history=source["history"] * 2), receipts)
    versions, details = {}, {}
    for version in ("c571796", "a952c80"):
        docs, versions[version] = compare(version, kad)
        details[version] = {d["key"]: d for d in docs}
        for d in docs:
            if d["tag"] == "late":
                for other in (reversed_view, repeated_view):
                    require(d["pair"] == classify(d["findings"], other[d["key"]]))
    require(details["c571796"].keys() == details["a952c80"].keys())
    for v in versions.values():
        require(v["paired"]["lost"] == v["paired"]["joint_extra"] == v["paired"]["joint_duplicates"] == 0)
        require(v["paired"]["conditional_marked"] == v["paired"]["conditional"])
        require(v["paired"]["joint_conditional_as_fact"] == 0)
        require(v["paired"]["only_pdf"] >= 1 and v["paired"]["only_kad"] >= 1)
        require(v["paired"]["buckets"]["partial"] and v["paired"]["room_dispute_with_reference"])
        require(v["workload"]["pdf"] == sum(p["totals"]["open"] for p in v["all_pdf"].values()))
    stats = dict(inventory=overview, versions=versions, charter="10:00 / 11:00", repeat=True)
    deliver(details, source, stats)
    return stats


if __name__ == "__main__":
    guarded(main)
