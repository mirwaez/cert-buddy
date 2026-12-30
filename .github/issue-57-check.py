"""Standalone browser validation for the test-only branch. No new dependencies."""
import base64
import csv
import io
import json
import pathlib
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path.cwd()
EVIDENCE = ROOT / "issue-57-evidence"
EVIDENCE.mkdir(exist_ok=True)
DOWNLOADS = pathlib.Path(tempfile.mkdtemp(prefix="issue-57-download-"))
BASE = "http://127.0.0.1:8642"
DRIVER = "http://127.0.0.1:9515"
report = {}
session = None


def request(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(DRIVER + path, method=method, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)["value"]


def wait(fn, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            value = fn()
            if value:
                return value
        except (OSError, ValueError):
            pass
        time.sleep(0.25)
    raise TimeoutError("Condition did not complete")


def wd(method, path, body=None):
    return request(method, "/session/" + session + path, body)


def js(script):
    return wd("POST", "/execute/sync", {"script": script, "args": []})


def open_page(path):
    wd("POST", "/url", {"url": BASE + "/" + path})


def click(selector):
    e = wd("POST", "/element", {"using": "css selector", "value": selector})
    ident = e["element-6066-11e4-a52e-4f735466cecf"]
    wd("POST", "/element/" + ident + "/click", {})


def summary(name, path, variable, button=None):
    open_page(path)
    if button:
        click(button)
    result = wait(lambda: js(f"return window.{variable} || null"), 150)
    report[name] = result
    failures = js("return Array.from(document.querySelectorAll('.fail, .line.fail')).map(e => e.textContent)")
    if failures:
        report[name]["failures"] = failures
    print(name, json.dumps(result), flush=True)


def udemy(name, path):
    open_page(path)
    click("#btnAssertions")
    result = wait(lambda: js("return document.querySelector('#assertionResults').textContent.trim()"), 20)
    counts = re.search(r"(\d+) pass / (\d+) fail", result)
    report[name] = {"pass": int(counts[1]), "fail": int(counts[2]), "details": result} if counts else {"fail": 1, "details": result}
    print(name, result, flush=True)


def screenshot():
    png = base64.b64decode(wd("GET", "/screenshot"))
    (EVIDENCE / "study-summary.png").write_bytes(png)


def download():
    now = int(time.time() * 1000)
    records = [
        {"id": "fictional-a", "ts": now-1000, "attempts": [now-2000, now-1000],
         "question": "Invented widget question A", "yourAnswer": "blue", "correctAnswer": "green", "topics": ["ec2"], "exam": "INV-C01", "host": "example.test", "notes": "FICTIONAL PRIVATE NOTE"},
        {"id": "fictional-b", "ts": now-3000, "attempts": [now-3000],
         "question": "Invented widget question B", "yourAnswer": "circle", "correctAnswer": "square", "topics": ["s3"], "exam": "INV-C01", "host": "example.test"},
    ]
    query = urllib.parse.urlencode({"seed": json.dumps({"version": 2, "misses": records, "settings": {"lastExportAt": now}})})
    wd("POST", "/window/rect", {"width": 520, "height": 850})
    open_page("tests/harness/popup-harness.html?" + query)
    wait(lambda: js("return window.__popupHarnessReady && document.querySelector('#statTotal').textContent === '2'"), 30)
    click("#tab-button-data")
    click("#exportSummary")
    wait(lambda: js("return document.querySelector('#dataMsg').textContent.includes('Study summary exported')"), 20)
    csv_file = wait(lambda: next(DOWNLOADS.glob("cert-buddy-topic-summary-*.csv"), None), 25)
    actual = list(csv.reader(io.StringIO(csv_file.read_text(encoding="utf-8"))))
    expected = [["Topic", "Unique missed questions", "Missed attempts"], ["EC2", "1", "2"], ["S3", "1", "1"]]
    assert actual == expected, repr(actual)
    (EVIDENCE / "example-summary.csv").write_bytes(csv_file.read_bytes())
    screenshot()
    report["actual_csv_download"] = {"pass": 1, "fail": 0, "rows": actual}
    print("actual_csv_download", json.dumps(actual), flush=True)


server = subprocess.Popen(["python3", "-m", "http.server", "8642", "--bind", "127.0.0.1"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
driver = subprocess.Popen(["chromedriver", "--port=9515"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    wait(lambda: request("GET", "/status").get("ready"), 30)
    capabilities = {"browserName": "chrome", "goog:chromeOptions": {
        "args": ["--headless", "--window-size=1280,1000", "--disable-dev-shm-usage"],
        "prefs": {"download.default_directory": str(DOWNLOADS), "download.prompt_for_download": False},
    }}
    created = request("POST", "/session", {"capabilities": {"alwaysMatch": capabilities}})
    session = created["sessionId"]
    report["browser"] = created["capabilities"]["browserVersion"]
    print("Browser:", report["browser"], flush=True)
    checks = [
        ("pure", lambda: summary("pure", "tests/test.html", "__testSummary")),
        ("popup", lambda: summary("popup", "tests/harness/popup-tests.html", "__testSummary")),
        ("td", lambda: summary("td", "tests/harness/td.html", "__tdSummary", "#btnRunAdapterTests")),
        ("udemy_review", lambda: udemy("udemy_review", "tests/harness/exam.html")),
        ("udemy_live", lambda: udemy("udemy_live", "tests/harness/practice-live.html")),
        ("actual_csv_download", download),
    ]
    for name, check in checks:
        try:
            check()
        except Exception as error:
            report[name] = {"pass": 0, "fail": 1, "error": str(error)}
            print(name, str(error), flush=True)
finally:
    (EVIDENCE / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    if session:
        try:
            wd("DELETE", "")
        except Exception:
            pass
    driver.terminate()
    server.terminate()
print(json.dumps(report, indent=2), flush=True)
assert all(report.get(name, {}).get("pass", 0) > 0 and report[name].get("fail") == 0
           for name in ("pure", "popup", "td", "udemy_review", "udemy_live", "actual_csv_download")), "One or more browser checks failed"
