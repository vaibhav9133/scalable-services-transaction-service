"""Simple integration smoke test for the Transaction Service.
Run this with the service already running (default http://localhost:8000) or set BASE_URL env var.
"""
import os
import requests
import time

BASE = os.environ.get("BASE_URL", "http://localhost:8000")


def wait_for_health(timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        try:
            r = requests.get(f"{BASE}/health", timeout=1)
            if r.status_code == 200:
                print("service healthy:", r.json())
                return True
        except Exception:
            pass
        time.sleep(0.5)
    raise SystemExit("service did not become healthy")


def pretty(r):
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text


def main():
    wait_for_health()

    # deposit
    print("\n-- deposit 100 to acct-A --")
    r = requests.post(f"{BASE}/deposit", json={"account_id": "acct-A", "amount": 100.0, "reference": "test deposit"})
    print(pretty(r))

    # withdraw 30
    print("\n-- withdraw 30 from acct-A --")
    r = requests.post(f"{BASE}/withdraw", json={"account_id": "acct-A", "amount": 30.0, "reference": "test withdraw"})
    print(pretty(r))

    # withdraw too much
    print("\n-- withdraw 1000 (expect fail) --")
    r = requests.post(f"{BASE}/withdraw", json={"account_id": "acct-A", "amount": 1000.0})
    print(pretty(r))

    # transfer 50 from A -> B with idempotency
    print("\n-- transfer 50 A->B with idempotency --")
    headers = {"Idempotency-Key": "test-key-1"}
    r = requests.post(f"{BASE}/transfer", json={"account_id": "acct-A", "to_account_id": "acct-B", "amount": 50.0, "reference": "rent"}, headers=headers)
    print(pretty(r))

    # repeat same transfer (should be idempotent)
    print("\n-- repeat transfer with same idempotency key (should be idempotent) --")
    r2 = requests.post(f"{BASE}/transfer", json={"account_id": "acct-A", "to_account_id": "acct-B", "amount": 50.0, "reference": "rent"}, headers=headers)
    print(pretty(r2))

    # statements
    print("\n-- statements acct-A --")
    r = requests.get(f"{BASE}/statements/acct-A")
    print(pretty(r))

    print("\n-- statements acct-B --")
    r = requests.get(f"{BASE}/statements/acct-B")
    print(pretty(r))


if __name__ == "__main__":
    main()
