"""TicketMEI Inventory — reservas atómicas e compensação idempotente."""
import os
import sqlite3
from contextlib import contextmanager, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator
from prometheus_client import Counter, Gauge, Histogram, generate_latest, CONTENT_TYPE_LATEST

DB_PATH = Path(os.getenv('INVENTORY_DB_PATH', '/data/inventory.db'))
requests = Counter('inventory_requests_total', 'Pedidos Inventory', ['method','endpoint','http_status'])
reservations = Counter('inventory_reservations_total', 'Resultados de reserva', ['outcome'])
releases = Counter('inventory_releases_total', 'Resultados de libertacao', ['outcome'])
available = Gauge('inventory_available_tickets', 'Stock disponivel', ['event_id'])
duration = Histogram('inventory_operation_duration_seconds', 'Duracao de operacoes', ['endpoint'])
for m in (reservations, releases):
    for result in ('success','rejected','replayed','failed'):
        m.labels(outcome=result)

class Identified(BaseModel):
    @field_validator('*', mode='before')
    @classmethod
    def clean_strings(cls, value):
        return value.strip() if isinstance(value, str) else value

class Stock(Identified):
    event_id: str = Field(min_length=1,max_length=128)
    total_tickets: int = Field(ge=0,le=1000000000,strict=True)

class Reserve(Identified):
    order_id: str = Field(min_length=1,max_length=128)
    event_id: str = Field(min_length=1,max_length=128)
    quantity: int = Field(ge=1,le=4,strict=True)

class Release(Identified):
    order_id: str = Field(min_length=1,max_length=128)

@contextmanager
def connect(write=False):
    DB_PATH.parent.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(str(DB_PATH),timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys=ON')
        if write: db.execute('BEGIN IMMEDIATE')
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()

def init_db():
    with connect() as db:
        mode = os.getenv('SQLITE_JOURNAL_MODE','WAL').upper()
        if mode not in ('WAL','DELETE'): raise ValueError('Invalid journal mode')
        db.execute('PRAGMA journal_mode='+mode)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS inventory (
            event_id TEXT PRIMARY KEY, total_tickets INTEGER NOT NULL CHECK(total_tickets>=0),
            available_tickets INTEGER NOT NULL CHECK(available_tickets>=0 AND available_tickets<=total_tickets));
        CREATE TABLE IF NOT EXISTS reservations (
            order_id TEXT PRIMARY KEY, event_id TEXT REFERENCES inventory(event_id),
            quantity INTEGER NOT NULL CHECK(quantity>=0),
            status TEXT NOT NULL CHECK(status IN ('RESERVED','RELEASED')),
            created_at TEXT NOT NULL);
        """)

@asynccontextmanager
async def lifespan(app):
    init_db()
    yield

app = FastAPI(title='TicketMEI Inventory', lifespan=lifespan)

def error(code, message):
    return JSONResponse(status_code=code,content={'error':message})

def stock_row(db,event):
    return db.execute('SELECT * FROM inventory WHERE event_id=?',(event,)).fetchone()

def reservation_row(db,oid):
    return db.execute('SELECT * FROM reservations WHERE order_id=?',(oid,)).fetchone()

def result(db,row):
    event=row['event_id']
    return {k:row[k] for k in ('order_id','event_id','quantity','status')} | {
        'available_tickets':stock_row(db,event)['available_tickets'] if event else None}

def now(): return datetime.now(timezone.utc).isoformat()

@app.exception_handler(sqlite3.OperationalError)
async def db_unavailable(request,exc):
    return error(503,'Inventory temporarily unavailable')

@app.middleware('http')
async def observe(request: Request,call_next):
    path=request.url.path
    if path in ('/health','/metrics'): return await call_next(request)
    endpoint='/inventory/{event_id}' if request.method=='GET' and path.startswith('/inventory/') else path if path in ('/inventory/reserve','/inventory/release','/inventory/stock') else 'other'
    start,status=perf_counter(),500
    try:
        response=await call_next(request);status=response.status_code
        return response
    finally:
        requests.labels(request.method,endpoint,str(status)).inc()
        duration.labels(endpoint).observe(perf_counter()-start)
        if status>=500:
            if endpoint=='/inventory/reserve': reservations.labels('failed').inc()
            if endpoint=='/inventory/release': releases.labels('failed').inc()

@app.post('/inventory/stock')
def configure(payload: Stock):
    with connect(write=True) as db:
        old=stock_row(db,payload.event_id)
        used=old['total_tickets']-old['available_tickets'] if old else 0
        if payload.total_tickets<used: return error(409,'Stock below existing reservations')
        db.execute('INSERT INTO inventory VALUES (?,?,?) ON CONFLICT(event_id) DO UPDATE SET total_tickets=excluded.total_tickets, available_tickets=excluded.available_tickets',
                   (payload.event_id,payload.total_tickets,payload.total_tickets-used))
        return dict(stock_row(db,payload.event_id))

@app.post('/inventory/reserve')
def reserve(payload: Reserve):
    with connect(write=True) as db:
        old=reservation_row(db,payload.order_id)
        if old:
            if old['status']=='RESERVED' and old['event_id']==payload.event_id and old['quantity']==payload.quantity:
                reservations.labels('replayed').inc();return result(db,old)
            reservations.labels('rejected').inc();return error(409,'Reservation already released or conflicting')
        if stock_row(db,payload.event_id) is None:
            reservations.labels('rejected').inc();return error(404,'Unknown event stock')
        changed=db.execute('UPDATE inventory SET available_tickets=available_tickets-? WHERE event_id=? AND available_tickets>=?',(payload.quantity,payload.event_id,payload.quantity)).rowcount
        if changed!=1:
            reservations.labels('rejected').inc();return error(409,'Insufficient stock')
        db.execute('INSERT INTO reservations VALUES (?,?,?,?,?)',(payload.order_id,payload.event_id,payload.quantity,'RESERVED',now()))
        response=result(db,reservation_row(db,payload.order_id))
    reservations.labels('success').inc();return response

@app.post('/inventory/release')
def release(payload: Release):
    with connect(write=True) as db:
        old=reservation_row(db,payload.order_id)
        if not old:
            # Cancellation tombstone: a delayed reserve for this order cannot recreate stock loss.
            db.execute('INSERT INTO reservations VALUES (?,?,?,?,?)',(payload.order_id,None,0,'RELEASED',now()))
            response=result(db,reservation_row(db,payload.order_id))
            releases.labels('replayed').inc();return response
        if old['status']=='RELEASED':
            releases.labels('replayed').inc();return result(db,old)
        db.execute('UPDATE inventory SET available_tickets=available_tickets+? WHERE event_id=?',(old['quantity'],old['event_id']))
        db.execute("UPDATE reservations SET status='RELEASED' WHERE order_id=?",(payload.order_id,))
        response=result(db,reservation_row(db,payload.order_id))
    releases.labels('success').inc();return response

@app.get('/inventory/{event_id}')
def get_stock(event_id: str):
    with connect() as db:
        row=stock_row(db,event_id)
        return dict(row) if row else error(404,'Unknown event stock')

@app.get('/health')
def health():
    with connect() as db: db.execute('SELECT 1 FROM inventory LIMIT 1')
    return {'status':'ok'}

@app.get('/metrics')
def metrics():
    with connect() as db:
        for row in db.execute('SELECT event_id,available_tickets FROM inventory'):
            available.labels(row['event_id']).set(row['available_tickets'])
    return Response(generate_latest(),media_type=CONTENT_TYPE_LATEST)
