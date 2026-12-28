import argparse
import json
import os
import resource
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from threading import Event, Thread
from time import perf_counter
from unittest.mock import patch

from demo.build_catalog import build
from findagain import answer
from findagain.answer_evidence import retrieve_evidence
from findagain.search import resolve_identifiers

from .retrieval import load_queries
from .verifier import run as run_verifier


SAMPLE = {"q01-2", "q03-2", "q07-2", "q14-2", "q19-2", "x01", "x03", "x07", "x08", "x11"}


def ollama_rss(stop, peaks):
    while not stop.is_set():
        rows = subprocess.check_output(["ps", "-eo", "comm=,rss="], text=True)
        processes = [int(rss) for name, rss in (row.rsplit(maxsplit=1) for row in rows.splitlines())
                     if name in {"ollama", "ollama_llama_server"}]
        if processes:
            peaks.append(sum(processes) / 1024)
        stop.wait(0.25)


def run(report_file, models, *, resume=False):
    if resume and report_file.exists():
        report = json.loads(report_file.read_text())
    else:
        report = {"verifier": run_verifier(), "models": {}}
    report_file.write_text(json.dumps(report, indent=2) + "\n")
    with tempfile.TemporaryDirectory(prefix="findagain-rag-") as directory:
        catalog = build(Path(directory))
        cases = []
        with closing(sqlite3.connect(catalog)) as db:
            for item in load_queries("test"):
                if item["id"] in SAMPLE:
                    q, subjects = resolve_identifiers(db, item["query"])
                    cases.append((item, q, subjects, retrieve_evidence(db, q)))

        local_call = answer.ask_ollama
        for model in models:
            rows = report["models"].setdefault(model, [])
            completed = {row["id"] for row in rows}
            with patch.dict(os.environ, {"FINDAGAIN_ANSWER_MODEL": model}):
                for item, q, subjects, hits in cases:
                    if item["id"] in completed:
                        continue
                    stop, peaks, generation = Event(), [], []
                    sampler = Thread(target=ollama_rss, args=(stop, peaks), daemon=True)
                    sampler.start()
                    draft = None

                    def timed_call(question, passages):
                        nonlocal draft
                        start = perf_counter()
                        try:
                            draft = local_call(question, passages)
                            return draft
                        finally:
                            generation.append(round((perf_counter() - start) * 1000, 1))

                    start = perf_counter()
                    row = {"id": item["id"]}
                    try:
                        with patch.object(answer, "ask_ollama", side_effect=timed_call):
                            result = answer.generate_answer(q, hits, subjects)
                        row["output"] = asdict(result)
                    except answer.AnswerUnavailable as error:
                        row["error"] = str(error)
                    finally:
                        stop.set()
                        sampler.join()
                    row.update(
                        draft=draft.model_dump() if draft else None,
                        generation_ms=generation[0] if generation else None,
                        answer_ms=round((perf_counter() - start) * 1000, 1),
                        ollama_sampled_rss_mib=round(max(peaks), 1) if peaks else None,
                        python_process_peak_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
                    )
                    rows.append(row)
                    report_file.write_text(json.dumps(report, indent=2) + "\n")
                    print(model, item["id"], row.get("error", row.get("generation_ms")), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", action="append", choices=sorted(answer.LOCAL_ANSWER_MODELS))
    parser.add_argument("--resume", action="store_true", help="Keep case results already written to the output file.")
    options = parser.parse_args()
    run(options.output, options.model or sorted(answer.LOCAL_ANSWER_MODELS), resume=options.resume)
