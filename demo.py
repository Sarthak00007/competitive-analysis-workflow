"""Runs the full two-customer demonstration against a running stack.

Needs Python 3.12+ only. Set these first (see "Demo" in the README):
  CUSTOMER_A_KEY, CUSTOMER_B_KEY    API keys from app.create_customer
  RECIPIENT_A, RECIPIENT_B          inboxes you control
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

API = "http://localhost:8000"
ROOT = Path(__file__).parent
OUTPUT = ROOT / "demo_output"


def call(key: str, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    request = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, content = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, content = error.code, error.read()
    text = content.decode()
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def wait_for_analysis(key: str, analysis_id: str) -> dict[str, Any]:
    last = None
    while True:
        _, analysis = call(key, "GET", f"/analyses/{analysis_id}")
        if analysis["status"] != last:
            last = analysis["status"]
            print(f"  {analysis['request']['company']['name']}: {last}")
        if last in ("completed", "failed"):
            return analysis
        time.sleep(1)


def wait_for_delivery(key: str, analysis_id: str) -> dict[str, Any]:
    while True:
        delivery = call(key, "GET", f"/analyses/{analysis_id}/deliveries")[1][-1]
        if delivery["status"] in ("sent", "failed"):
            return delivery
        time.sleep(1)


def main() -> None:
    names = ("CUSTOMER_A_KEY", "CUSTOMER_B_KEY", "RECIPIENT_A", "RECIPIENT_B")
    if missing := [name for name in names if not os.environ.get(name)]:
        sys.exit(f"Set these environment variables first: {', '.join(missing)}")
    key_a, key_b, recipient_a, recipient_b = (os.environ[name] for name in names)
    customers = [("A", key_a, recipient_a), ("B", key_b, recipient_b)]
    OUTPUT.mkdir(exist_ok=True)

    print("1. Connected sender accounts")
    for name, key, _ in customers:
        status, connection = call(key, "GET", "/email-connection")
        if status != 200:
            sys.exit(f"  Customer {name}: {connection}")
        print(f"  Customer {name}: {connection['email']}")

    print("\n2. Both customers submit through the same API and workflow")
    ids = {}
    for name, key, recipient in customers:
        sample = json.loads((ROOT / f"samples/customer_{name.lower()}.json").read_text())
        _, analysis = call(key, "POST", "/analyses", sample | {"recipient_email": recipient})
        ids[name] = analysis["id"]
    results = {name: wait_for_analysis(key, ids[name]) for name, key, _ in customers}

    print("\n3. Reports")
    for name, key, _ in customers:
        if results[name]["status"] == "failed":
            sys.exit(f"  Customer {name}: {results[name]['error']}")
        page = call(key, "GET", f"/analyses/{ids[name]}/report")[1]
        (OUTPUT / f"report_{name.lower()}.html").write_text(page)
        (OUTPUT / f"report_{name.lower()}.json").write_text(
            json.dumps(results[name]["report"], indent=2, ensure_ascii=False)
        )
        print(f"  Customer {name}: demo_output/report_{name.lower()}.html and .json")

    print("\n4. Each report is sent from its own customer's account")
    for name, key, _ in customers:
        status, reply = call(key, "POST", f"/analyses/{ids[name]}/deliveries")
        if status != 202:
            print(f"  Customer {name}: HTTP {status} {reply}")
            continue
        sent = wait_for_delivery(key, ids[name])
        detail = sent["error"] or f"Gmail message ID {sent['gmail_message_id']}"
        print(
            f"  Customer {name}: {sent['status']} "
            f"FROM {sent['sender_email']} TO {sent['recipient_email']} ({detail})"
        )

    print("\n5. Customer A tries to use Customer B's data")
    b_path = f"/analyses/{ids['B']}"
    for label, method, path in [
        ("read B's analysis", "GET", b_path),
        ("open B's report", "GET", f"{b_path}/report"),
        ("email B's report", "POST", f"{b_path}/deliveries"),
    ]:
        status, reply = call(key_a, method, path)
        print(f"  {label}: HTTP {status} {reply['detail']}")

    print("\n6. A failure is reported clearly")
    unreachable = {
        "company": {"name": "Example Co", "website": "https://example-co.invalid"},
        "competitors": [
            {"name": "Missing One", "website": "https://missing-one.invalid"},
            {"name": "Missing Two", "website": "https://missing-two.invalid"},
        ],
        "recipient_email": recipient_a,
    }
    _, analysis = call(key_a, "POST", "/analyses", unreachable)
    print(f"  Error: {wait_for_analysis(key_a, analysis['id'])['error']}")


if __name__ == "__main__":
    main()
