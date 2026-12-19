"""Только для одноразового расчёта на стандартном сервере GitHub Actions."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from compare import answer, unlinked
from corpus import Copy, EXPECTED, fingerprint, groups, load, require, rows, split
from extract import recognize
from measure import assess, compact, summarize
from reader import read_pdf


PACK = Path("/input")
OLD = Path("/old")
LABELS = {
    "early": "0846793679b15d042fd2ab7c9a0cef068060dc5b183f758277f3c120dc5b4f73",
    "late": "868749183b7184988893a1cba9acb0254a97be23a34a70fe85680a6a6baaf231",
}


def read(name):
    return json.loads((PACK / name).read_bytes())


def guarded(operation):
    """Даже при повреждённом источнике не выводим его в журнал."""
    try:
        with redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            output = operation()
        print(json.dumps(output, sort_keys=True, ensure_ascii=False))
    except Exception as error:
        trace = error.__traceback__
        while trace:
            path = Path(trace.tb_frame.f_code.co_filename)
            if path.parent in (Path("/study"), Path("/work")):
                print("Остановка", path.name, trace.tb_lineno, file=sys.stderr)
            trace = trace.tb_next
        sys.exit(1)


def dataset(tag):
    with ZipFile(PACK / (tag + ".zip")) as archive:
        raw = archive.read("labels.json")
        require(sha256(raw).hexdigest() == LABELS[tag])
        meta = json.loads(raw)
        if tag == "early":
            require(archive.namelist() == ["labels.json"])
            source = load(OLD)
            for part, docs in split(source).items():
                require(fingerprint(docs) == EXPECTED[part])
            require(sorted(r["source"] for r in meta) == list(range(151)))
            docs = [source[r["source"]] for r in meta]
            cases = sorted({doc.case for doc in docs})
            indices = {doc.key: i for i, doc in enumerate(docs)}
            families = groups(docs)
            require(len(families) == 146)
            for group in families:
                main = indices[min(doc.key for doc in group)]
                for doc in group:
                    i = indices[doc.key]
                    require(meta[i]["primary"] == main)
                    for a, b in zip(meta[i]["labels"], meta[main]["labels"], strict=True):
                        require(dict(a, anchor=compact(a["anchor"])) == dict(b, anchor=compact(b["anchor"])))
            require(all(r["case"] == cases.index(d.case) for d, r in zip(docs, meta, strict=True)))
        else:
            require(len(meta) == 150 and len(archive.infolist()) == 151)
            order = read("order.json")
            require(sorted(order) == [f"K{i:03}" for i in range(1, 151)])
            docs = []
            for i, (key, record) in enumerate(zip(order, meta, strict=True)):
                info = archive.getinfo(f"{i}.pdf")
                require(0 < info.file_size <= 32 * 1024**2)
                raw = archive.read(info)
                pages = read_pdf(raw)
                docs.append(Copy(key, record["case"], sha256(raw).hexdigest(), len(pages), pages, ()))
            require(len(groups(docs)) == 150)
        for doc, rec in zip(docs, meta, strict=True):
            require(doc.pages and (doc.count, len(doc.pages), doc.digest) ==
                    (rec["pages"], rec["pages"], rec["sha"]))
        return docs, meta


def clean(f):
    return dict(kind=f.kind, day=str(f.day) if f.day else "",
                at=f.at.strftime("%H:%M") if f.at else "", page=f.page,
                zone=f.zone or "", room=f.room or "", reason=f.reason or "")


def recognize_both_parts():
    """Две части исходного корпуса. Отдельный процесс для каждой версии правил."""
    prior = sys.argv[1] == "c571796"
    inventory = rows(PACK / "inventory.csv")
    require(len(inventory) == 301 and len({r["case"] for r in inventory}) == 77)
    require(sum(int(r["pages"]) for r in inventory) == 940)
    files = {r["id"]: r for r in inventory}
    manifest = {r["key"]: r for r in read("projection.json")["source"]}
    result = {}
    seen = set()
    for tag in ("early", "late"):
        docs, meta = dataset(tag)
        saved = read(tag + ".json")
        answers = []
        scores = []
        for i, (doc, record) in enumerate(zip(docs, meta, strict=True)):
            row = files[doc.key]
            require(doc.key not in seen and int(row["pages"]) == doc.count)
            seen.add(doc.key)
            if tag == "early":
                require(row["sha256"] == doc.digest and row["case"] == doc.case)
            else:
                link = manifest[doc.key]
                require((link["sha"], link["copy"], link["group"], link["pages"]) ==
                        (doc.digest, row["sha256"], row["case"], doc.count))
            # Ни имён файлов, ни реестра, ни разметки у распознавателя нет.
            found = answer(doc.pages, recognize)
            actual = [clean(f) for f in found]
            labels = record["labels"]
            score = assess(labels, found, doc.pages)
            if missing := unlinked(labels, found, score):
                score["unlinked"] = missing
            if prior:
                require(score == saved["records"]["after"][i])
            scores.append(score)
            answers.append(dict(key=doc.key, group=row["case"], pages=doc.count, i=i,
                                primary=record.get("primary", i), findings=actual, score=score))
        keep = [r["primary"] for r in answers if r["i"] == r["primary"]]
        for a in answers:
            primary = answers[a["primary"]]
            require((a["score"], a["findings"]) == (primary["score"], primary["findings"]))
        totals = summarize([meta[i] for i in keep], [scores[i] for i in keep])
        if prior:
            require(totals == saved["unique" if tag == "early" else "totals"]["after"])
        result[tag] = dict(records=answers, metrics=totals, all_files=summarize(meta, scores))
    require(seen == set(files))
    return result


if __name__ == "__main__":
    guarded(recognize_both_parts)
