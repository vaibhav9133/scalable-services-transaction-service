from fastapi import FastAPI, HTTPException, Header, Request
from pydantic import BaseModel, Field
import sqlite3
import os
import csv
import uuid
from datetime import datetime
from typing import Optional, List
import logging
import time

# simple logger
logger = logging.getLogger("tx-service")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DB_PATH = os.path.join(os.path.dirname(__file__), "transactions.db")
CSV_PATH = os.path.join(os.path.dirname(__file__), "transactions.csv")

app = FastAPI(title="Transaction Service", version="0.1")


class TxRequest(BaseModel):
    account_id: str
    amount: float = Field(..., gt=0)
    reference: Optional[str] = None


class TransferRequest(TxRequest):
    to_account_id: str


def get_conn():
    conn = sqlite3.connect(DB_PATH, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    if not os.path.exists(DB_PATH):
        conn = get_conn()
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE transactions (
                txn_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                amount REAL NOT NULL,
                txn_type TEXT NOT NULL,
                counterparty TEXT,
                reference TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE idempotency (
                id_key TEXT PRIMARY KEY,
                result_txn_id TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
        conn.close()
        # load sample CSV if available
        if os.path.exists(CSV_PATH):
            load_csv_into_db()
    else:
        logger.info("DB already exists: %s", DB_PATH)


def load_csv_into_db():
    conn = get_conn()
    cur = conn.cursor()
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            # expect columns: txn_id,account_id,amount,txn_type,counterparty,reference,created_at
            try:
                cur.execute(
                    "INSERT OR IGNORE INTO transactions (txn_id,account_id,amount,txn_type,counterparty,reference,created_at) VALUES (?,?,?,?,?,?,?)",
                    (
                        r.get("txn_id") or str(uuid.uuid4()),
                        r.get("account_id"),
                        float(r.get("amount") or 0),
                        r.get("txn_type") or "",
                        r.get("counterparty"),
                        r.get("reference"),
                        r.get("created_at") or datetime.utcnow().isoformat(),
                    ),
                )
            except Exception:
                # ignore malformed rows but log
                logger.warning("skipping malformed CSV row: %s", r)
                continue
    conn.commit()
    conn.close()


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = time.time()
    method = request.method
    url = request.url.path
    logger.info("-> %s %s", method, url)
    try:
        response = await call_next(request)
    except Exception as e:
        elapsed = (time.time() - start_time) * 1000
        logger.exception("!! error handling request %s %s after %.2fms: %s", method, url, elapsed, e)
        raise
    elapsed = (time.time() - start_time) * 1000
    logger.info("<- %s %s %s in %.2fms", method, url, response.status_code, elapsed)
    # expose timing to clients
    response.headers["X-Process-Time-ms"] = f"{elapsed:.2f}"
    return response


def compute_balance(account_id: str) -> float:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT txn_type, amount FROM transactions WHERE account_id = ?", (account_id,))
    rows = cur.fetchall()
    balance = 0.0
    for r in rows:
        t = r["txn_type"]
        amt = float(r["amount"])
        if t in ("deposit", "transfer_credit"):
            balance += amt
        elif t in ("withdrawal", "transfer_debit"):
            balance -= amt
        else:
            # unknown type - treat positive for safety
            balance += 0
    conn.close()
    return balance


def insert_transaction(account_id, amount, txn_type, counterparty=None, reference=None):
    conn = get_conn()
    cur = conn.cursor()
    txn_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    cur.execute(
        "INSERT INTO transactions (txn_id,account_id,amount,txn_type,counterparty,reference,created_at) VALUES (?,?,?,?,?,?,?)",
        (txn_id, account_id, amount, txn_type, counterparty, reference, now),
    )
    conn.commit()
    conn.close()
    return txn_id


@app.on_event("startup")
def startup_event():
    init_db()


@app.get("/", tags=["health"])
def root():
    return {"status": "ok"}


@app.get("/health", tags=["health"])
def health():
    db_exists = os.path.exists(DB_PATH)
    return {"status": "ok", "db_exists": db_exists}


@app.post("/deposit", tags=["transactions"])
def deposit(req: TxRequest):
    logger.info("deposit requested: account=%s amount=%s reference=%s", req.account_id, req.amount, req.reference)
    if req.amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be > 0")
    txn_id = insert_transaction(req.account_id, req.amount, "deposit", None, req.reference)
    logger.info("deposit done: txn_id=%s", txn_id)
    return {"txn_id": txn_id, "account_id": req.account_id, "amount": req.amount, "txn_type": "deposit"}


@app.post("/withdraw", tags=["transactions"])
def withdraw(req: TxRequest):
    logger.info("withdraw requested: account=%s amount=%s reference=%s", req.account_id, req.amount, req.reference)
    if req.amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be > 0")
    bal = compute_balance(req.account_id)
    logger.info("current balance for %s is %s", req.account_id, bal)
    if bal < req.amount:
        logger.warning("insufficient funds for %s: need=%s have=%s", req.account_id, req.amount, bal)
        raise HTTPException(status_code=400, detail="Insufficient funds (no overdraft allowed)")
    txn_id = insert_transaction(req.account_id, req.amount, "withdrawal", None, req.reference)
    logger.info("withdraw done: txn_id=%s", txn_id)
    return {"txn_id": txn_id, "account_id": req.account_id, "amount": req.amount, "txn_type": "withdrawal"}


@app.post("/transfer", tags=["transactions"])
def transfer(req: TransferRequest, idempotency_key: Optional[str] = Header(None)):
    logger.info("transfer requested: from=%s to=%s amount=%s idempotency=%s reference=%s", req.account_id, req.to_account_id, req.amount, idempotency_key, req.reference)
    if req.amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be > 0")
    conn = get_conn()
    cur = conn.cursor()
    now = datetime.utcnow().isoformat()

    # idempotency handling
    if idempotency_key:
        cur.execute("SELECT result_txn_id FROM idempotency WHERE id_key = ?", (idempotency_key,))
        row = cur.fetchone()
        if row:
            conn.close()
            logger.info("idempotency hit: %s -> %s", idempotency_key, row["result_txn_id"])
            # return stored mapping (we store the debit txn id)
            return {"idempotency_key": idempotency_key, "result_txn_id": row["result_txn_id"], "note": "retrieved"}

    # business rule: no overdraft for basic accounts
    bal = compute_balance(req.account_id)
    logger.info("balance before transfer for %s is %s", req.account_id, bal)
    if bal < req.amount:
        conn.close()
        logger.warning("insufficient funds for transfer from %s: need=%s have=%s", req.account_id, req.amount, bal)
        raise HTTPException(status_code=400, detail="Insufficient funds (no overdraft allowed)")

    try:
        # begin transaction
        cur.execute("BEGIN")
        debit_id = str(uuid.uuid4())
        credit_id = str(uuid.uuid4())
        cur.execute(
            "INSERT INTO transactions (txn_id,account_id,amount,txn_type,counterparty,reference,created_at) VALUES (?,?,?,?,?,?,?)",
            (debit_id, req.account_id, req.amount, "transfer_debit", req.to_account_id, req.reference, now),
        )
        cur.execute(
            "INSERT INTO transactions (txn_id,account_id,amount,txn_type,counterparty,reference,created_at) VALUES (?,?,?,?,?,?,?)",
            (credit_id, req.to_account_id, req.amount, "transfer_credit", req.account_id, req.reference, now),
        )
        if idempotency_key:
            cur.execute(
                "INSERT INTO idempotency (id_key,result_txn_id,created_at) VALUES (?,?,?)",
                (idempotency_key, debit_id, now),
            )
        cur.execute("COMMIT")
        logger.info("transfer committed: debit=%s credit=%s", debit_id, credit_id)
    except Exception as e:
        cur.execute("ROLLBACK")
        conn.close()
        logger.exception("transfer failed: %s", e)
        raise HTTPException(status_code=500, detail=f"transfer failed: {e}")
    conn.close()
    return {
        "debit_txn_id": debit_id,
        "credit_txn_id": credit_id,
        "from": req.account_id,
        "to": req.to_account_id,
        "amount": req.amount,
    }


@app.get("/statements/{account_id}", tags=["statements"])
def statements(account_id: str, start: Optional[str] = None, end: Optional[str] = None, limit: int = 100):
    logger.info("statements request: account=%s start=%s end=%s limit=%s", account_id, start, end, limit)
    conn = get_conn()
    cur = conn.cursor()
    sql = "SELECT txn_id,account_id,amount,txn_type,counterparty,reference,created_at FROM transactions WHERE account_id = ?"
    params: List = [account_id]
    if start:
        sql += " AND created_at >= ?"
        params.append(start)
    if end:
        sql += " AND created_at <= ?"
        params.append(end)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    cur.execute(sql, tuple(params))
    rows = cur.fetchall()
    items = []
    for r in rows:
        items.append({
            "txn_id": r["txn_id"],
            "account_id": r["account_id"],
            "amount": r["amount"],
            "txn_type": r["txn_type"],
            "counterparty": r["counterparty"],
            "reference": r["reference"],
            "created_at": r["created_at"],
        })
    conn.close()
    return {"account_id": account_id, "balance": compute_balance(account_id), "transactions": items}
