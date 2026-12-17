import asyncio
import sqlite3
from contextlib import contextmanager, closing
from unittest.mock import AsyncMock, MagicMock
from order import saga
from order.circuit_breaker import CircuitBreakerOpenError


def fixture(tmp_path):
    path=tmp_path/'saga.db'
    @contextmanager
    def db():
        with closing(sqlite3.connect(path)) as c,c:
            c.row_factory=sqlite3.Row
            yield c
    order={'id':'one','event_id':'evt-101','quantity':1,'total_amount':'85.00','email':'a@b.pt','created_at':'now','status':'PENDING'}
    with db() as c:
        c.execute('CREATE TABLE orders (id TEXT PRIMARY KEY, event_id TEXT, quantity INTEGER,total_amount TEXT,email TEXT,created_at TEXT,status TEXT)')
        c.execute('CREATE TABLE outbox (id TEXT PRIMARY KEY,payload TEXT)')
        saga.init(c)
        c.execute('INSERT INTO orders VALUES (:id,:event_id,:quantity,:total_amount,:email,:created_at,:status)',order)
        saga.create(c,order['id'])
    cb=MagicMock();cb.call_payment=AsyncMock(return_value={'status':'SUCCESS'})
    return saga.Saga(db,cb,MagicMock(),'http://payment:8004',MagicMock()),order,db


def test_success(tmp_path,monkeypatch):
    service,order,db=fixture(tmp_path)
    monkeypatch.setattr(saga,'reserve',AsyncMock(return_value=200))
    rel=AsyncMock();monkeypatch.setattr(saga,'release',rel)
    assert asyncio.run(service.checkout(order))[0]==201
    rel.assert_not_awaited()
    with db() as c:
        assert c.execute('SELECT status FROM orders').fetchone()[0]=='CONFIRMED'
        assert c.execute('SELECT count(*) FROM outbox').fetchone()[0]==1


def test_stock_rejected(tmp_path,monkeypatch):
    service,order,db=fixture(tmp_path)
    monkeypatch.setattr(saga,'reserve',AsyncMock(return_value=409))
    assert asyncio.run(service.checkout(order))[0]==409
    service.cb.call_payment.assert_not_awaited()
    with db() as c: assert c.execute('SELECT status FROM orders').fetchone()[0]=='FAILED'


def test_open_compensates_without_payment_cancel(tmp_path,monkeypatch):
    service,order,db=fixture(tmp_path)
    monkeypatch.setattr(saga,'reserve',AsyncMock(return_value=200))
    rel=AsyncMock();cancel=AsyncMock()
    monkeypatch.setattr(saga,'release',rel);monkeypatch.setattr(saga,'cancel_payment',cancel)
    service.cb.call_payment.side_effect=CircuitBreakerOpenError('OPEN',attempted=False)
    assert asyncio.run(service.checkout(order))[0]==503
    rel.assert_awaited_once();cancel.assert_not_awaited()
    with db() as c: assert c.execute('SELECT status FROM orders').fetchone()[0]=='FAILED'


def test_payment_success_after_timeout(tmp_path,monkeypatch):
    service,order,db=fixture(tmp_path)
    monkeypatch.setattr(saga,'reserve',AsyncMock(return_value=200))
    monkeypatch.setattr(saga,'cancel_payment',AsyncMock(return_value='PAID'))
    rel=AsyncMock();monkeypatch.setattr(saga,'release',rel)
    service.cb.call_payment.side_effect=CircuitBreakerOpenError('timeout')
    assert asyncio.run(service.checkout(order))[0]==201
    rel.assert_not_awaited()


def test_pending_compensation_recovers(tmp_path,monkeypatch):
    service,order,db=fixture(tmp_path)
    monkeypatch.setattr(saga,'reserve',AsyncMock(return_value=200))
    monkeypatch.setattr(saga,'cancel_payment',AsyncMock(return_value='CANCELLED'))
    rel=AsyncMock(side_effect=RuntimeError('inventory offline'));monkeypatch.setattr(saga,'release',rel)
    service.cb.call_payment.side_effect=CircuitBreakerOpenError('timeout')
    status,payload=asyncio.run(service.checkout(order))
    assert status==503 and payload['status']=='PENDING'
    with db() as c: assert c.execute('SELECT phase FROM saga_steps').fetchone()[0]=='RELEASING'
    rel.side_effect=None
    asyncio.run(service.recover_once())
    with db() as c:
        assert c.execute('SELECT status FROM orders').fetchone()[0]=='FAILED'
        assert c.execute('SELECT phase FROM saga_steps').fetchone()[0]=='DONE'
