## Transaction Service Microservice

FastAPI service that owns a transactions database and implements basic banking operations: deposit, withdraw, transfer (idempotent), and statement retrieval.

## Project Structure

```
transaction-service
├── main.py              # FastAPI application and endpoints (single-file prototype)
├── transactions.csv     # Sample transaction data used to seed the DB
├── test_api.py          # Simple script to exercise the running API
├── requirements.txt     # Python dependencies
├── Dockerfile           # Build instructions for a container image
└── README.md            # This file
```

## Quickstart (Docker)

1. Build the image and start the service:

```bash
docker build -t tx-service:local .
docker run --rm -p 8000:8000 tx-service:local
```

2. Open the API docs: http://localhost:8000/docs

The service uses a local SQLite file `transactions.db` inside the container (or in your working directory when running locally). On first startup it will seed the DB from `transactions.csv` if present.

3. Test Endpoints

```bash
# from repo root, after the service is running
python test_api.py
```

## Endpoints

- **Health:** `GET /health` (also root `/`)
- **Deposit:** `POST /deposit`  (payload: `{ "account_id": "acct-1", "amount": 100.0 }`)
- **Withdraw:** `POST /withdraw`  (no overdraft; payload similar to deposit)
- **Transfer:** `POST /transfer`  (supports `Idempotency-Key` header; payload `{ "account_id": "from", "to_account_id": "to", "amount": 10.0 }`)
- **Statements:** `GET /statements/{account_id}`

## Sample Data

`transactions.csv` contains example transaction rows to seed the DB for local testing. Typical columns:

- txn_id
- account_id
- amount
- txn_type (deposit|withdrawal|transfer_debit|transfer_credit)
- counterparty
- reference
- created_at

## Requirements

Install dependencies listed in `requirements.txt` before running the application.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run locally:

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

## Notes

- Idempotency: `POST /transfer` supports an `Idempotency-Key` header to avoid duplicate transfers; the service stores a mapping in a small `idempotency` table.