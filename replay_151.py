"""Аудит сохранённых 151 файлов из № 23. Отдельное измерение с известными копиями."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from compare import answer, reference_status, unlinked
from corpus import EXPECTED, fingerprint, groups, load, require, split
from extract import recognize
from measure import assess, compact, summarize
from original import recognize as baseline
from reference import read_again


def score():
    root = Path("/old")
    docs = load(root)
    for part, items in split(docs).items():
        require(fingerprint(items) == EXPECTED[part])
    with ZipFile("/input.zip") as archive:
        require(archive.namelist() == ["labels.json"])
        raw = archive.read("labels.json")
        require(sha256(raw).hexdigest() == "0846793679b15d042fd2ab7c9a0cef068060dc5b183f758277f3c120dc5b4f73")
        data = json.loads(raw)
    require(sorted(row["source"] for row in data) == list(range(151)))
    ordered = [docs[row["source"]] for row in data]
    indices = {doc.key: i for i, doc in enumerate(ordered)}
    cases = sorted({doc.case for doc in ordered})
    records = {"before": [], "after": []}
    status = []
    for doc, meta in zip(ordered, data, strict=True):
        require((doc.digest, doc.count, cases.index(doc.case)) ==
                (meta["sha"], meta["pages"], meta["case"]))
        labels = meta["labels"]
        for tag, rule in (("before", baseline), ("after", recognize)):
            found = answer(doc.pages, rule)
            result = assess(labels, found, doc.pages)
            if tag == "after" and (missing := unlinked(labels, found, result)):
                result["unlinked"] = missing
            records[tag].append(result)
        pdf = (root / "pdf" / (doc.key + ".pdf")).read_bytes()
        status.append(reference_status(doc.pages, read_again(pdf), labels))

    primary = []
    for group in groups(docs):
        # Представитель каждой группы задан до подсчёта, независимо от ответов.
        first = indices[min(d.key for d in group)]
        primary.append(first)
        for doc in group:
            i = indices[doc.key]
            require(data[i]["primary"] == first)
            for row, original in zip(data[i]["labels"], data[first]["labels"], strict=True):
                require(dict(row, anchor=compact(row["anchor"])) ==
                        dict(original, anchor=compact(original["anchor"])))
            for rows in records.values():
                require(rows[i] == rows[first])
    require(len(primary) == 146)

    def totals(keep):
        subset = [data[i] for i in keep]
        scores = {k: summarize(subset, [v[i] for i in keep]) for k, v in records.items()}
        scores["reference_filter"] = dict(Counter(status[i] for i in keep))
        return scores

    return {"totals": totals(range(151)), "unique": totals(primary), "records": records}


if __name__ == "__main__":
    try:
        with redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            output = json.dumps(score(), ensure_ascii=False, sort_keys=True)
        print(output)
    except Exception as err:
        trace = err.__traceback__
        while trace:
            path = Path(trace.tb_frame.f_code.co_filename)
            if path.parent == Path("/study"):
                print("Ошибка сравнения", path.name, trace.tb_lineno, file=sys.stderr)
            trace = trace.tb_next
        sys.exit(1)
