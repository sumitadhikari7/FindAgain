"""Exercise the deployed demo through HTTPS and sample its running containers."""
import argparse
import concurrent.futures
import json
import math
import re
import ssl
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def compose(*args):
    return subprocess.check_output(["docker", "compose", *args], text=True).strip()


def sample_containers(stop, samples):
    while not stop.is_set():
        ids = compose("ps", "--quiet", "app", "gateway", "ollama").splitlines()
        if ids:
            stats = subprocess.check_output(
                ["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids], text=True,
            )
            cpu, memory, count = 0.0, 0.0, 0
            for row in map(json.loads, stats.splitlines()):
                usage = row["MemUsage"].split(" / ")[0]
                match = re.fullmatch(r"([0-9.]+)(B|KiB|MiB|GiB)", usage)
                if not match or row["CPUPerc"] == "--":
                    continue
                value, unit = match.groups()
                memory += float(value) * {"B": 2**-20, "KiB": 2**-10, "MiB": 1, "GiB": 1024}[unit]
                cpu += float(row["CPUPerc"].removesuffix("%"))
                count += 1
            if count:
                samples.append({"containers": count, "working_set_mib": round(memory, 1),
                                "cpu_one_core_percent": round(cpu, 2)})
        stop.wait(0.5)


def run(options):
    context = ssl.create_default_context(cafile=options.ca)

    def request(path, data=None):
        body = None if data is None else json.dumps(data).encode()
        start = time.perf_counter()
        req = Request(options.url.rstrip("/") + path, body, {"Content-Type": "application/json"})
        try:
            with urlopen(req, context=context, timeout=145) as response:
                return response.status, (time.perf_counter() - start) * 1000, response.read(), response.headers
        except HTTPError as error:
            return error.code, (time.perf_counter() - start) * 1000, error.read(), error.headers

    def json_ok(path, data=None):
        code, ms, body, _ = request(path, data)
        if code != 200:
            raise RuntimeError(f"{path} returned HTTP {code}: {body.decode(errors='replace')}")
        return json.loads(body), round(ms, 2)

    def verify_ports():
        for service in ("app", "ollama"):
            container = compose("ps", "--quiet", service)
            bindings = json.loads(subprocess.check_output(
                ["docker", "inspect", "--format", "{{json .HostConfig.PortBindings}}", container],
            ))
            if bindings:
                raise RuntimeError(f"{service} has host port bindings")

    samples = []
    stop = threading.Event()
    cold_start = None
    with concurrent.futures.ThreadPoolExecutor() as executor:
        sampler = executor.submit(sample_containers, stop, samples)
        try:
            if options.restart:
                start = time.perf_counter()
                compose("restart", "app", "ollama")
                deadline = start + 300
                while True:
                    try:
                        if request("/healthz")[0] == 200:
                            break
                    except URLError:
                        pass
                    if time.perf_counter() >= deadline:
                        raise RuntimeError("Demo failed to become ready")
                    time.sleep(0.25)
                cold_start = round(time.perf_counter() - start, 3)

            verify_ports()
            assert json_ok("/healthz")[0] == {"status": "ok"}
            assert b"<title>FindAgain</title>" in request("/")[2]
            assert json_ok("/api/config")[0]["read_only"]
            files, _ = json_ok("/api/files")
            assert len(files) == 6 and all(not file["uploaded"] for file in files)
            assert request("/api/files", {"example": True})[0] == 403
            assert request("/api/files/99999")[0] == 404

            query = "/api/search?" + urlencode({"q": "Where do I return borrowed gear?"})
            hits, first_semantic_ms = json_ok(query)
            assert hits[0]["name"] == "inventory-poster.png" and hits[0]["similarity"] is not None
            for mode in ("keyword", "hybrid"):
                hits, _ = json_ok("/api/search?" + urlencode({"q": "maintenance hall", "mode": mode}))
                assert hits[0]["name"] == "harbor-handbook.pdf"

            answer, first_answer_ms = json_ok("/api/answer", {"q": "When does the maintenance hall close on Saturdays?"})
            assert "13:15" in answer["text"]
            source = answer["sources"][0]
            page = f"/api/files/{source['file_id']}/pages/{source['page_number']}"
            code, _, body, headers = request(page + "?" + urlencode({"passage": source["quote"]}))
            assert code == 200 and body.startswith(b"\x89PNG") and "X-PDF-Match-Top" in headers

            gate = threading.Barrier(options.concurrency)

            def burst():
                gate.wait()
                code, ms, _, _ = request(query)
                return code, round(ms, 2)

            results = list(executor.map(lambda _: burst(), range(options.concurrency)))
            counts = Counter(code for code, _ in results)
            assert 200 in counts and counts.keys() <= {200, 429}, counts
        finally:
            stop.set()
            sampler.result()

    durations = sorted(ms for code, ms in results if code == 200)
    steady = [row for row in samples if row["containers"] == 3]
    return {
        "platform": subprocess.check_output(["docker", "info", "--format", "{{.Architecture}} / {{.NCPU}} CPUs"], text=True).strip(),
        "restart_to_https_ready_s": cold_start,
        "first_semantic_ms": first_semantic_ms,
        "first_answer_ms": first_answer_ms,
        "concurrent_requests": options.concurrency,
        "status_counts": dict(counts),
        "successful_p50_ms": durations[math.ceil(len(durations) * 0.50) - 1],
        "successful_p95_ms": durations[math.ceil(len(durations) * 0.95) - 1],
        "peak_working_set_mib": max((row["working_set_mib"] for row in steady), default=None),
        "peak_cpu_one_core_percent": max((row["cpu_one_core_percent"] for row in steady), default=None),
        "resource_samples": samples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="HTTPS base URL for the running demo")
    parser.add_argument("--ca", type=Path, help="CA certificate for a local HTTPS test")
    parser.add_argument("--restart", action="store_true", help="Restart the app and Ollama with existing volumes")
    parser.add_argument("--concurrency", type=int, choices=range(2, 21), default=10)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = json.dumps(run(args), indent=2) + "\n"
    args.output.write_text(report)
    print(report, end="")
