from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from inventory import main as mod
import pytest

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(mod,'DB_PATH',tmp_path/'inventory.db')
    with TestClient(mod.app) as c: yield c

def stock(c,n=20):
    return c.post('/inventory/stock',json={'event_id':'evt-101','total_tickets':n})

def reserve(c,oid='o1',n=1):
    return c.post('/inventory/reserve',json={'order_id':oid,'event_id':'evt-101','quantity':n})

def release(c,oid='o1'):
    return c.post('/inventory/release',json={'order_id':oid})

def test_stock_reserve_release(client):
    assert stock(client).json()['available_tickets']==20
    assert reserve(client,n=2).json()['available_tickets']==18
    assert release(client).json()['available_tickets']==20

def test_idempotency(client):
    stock(client)
    assert reserve(client).status_code==200
    assert reserve(client).json()['available_tickets']==19
    assert reserve(client,n=2).status_code==409
    assert release(client).json()['available_tickets']==20
    assert release(client).json()['available_tickets']==20
    assert reserve(client).status_code==409

def test_validation(client):
    assert reserve(client).status_code==404
    assert client.get('/inventory/missing').status_code==404
    stock(client,1)
    assert reserve(client,n=2).status_code==409
    assert reserve(client,n=0).status_code==422
    assert reserve(client,n=5).status_code==422

def test_preserve_reservations_when_stock_changes(client):
    stock(client,20);reserve(client,n=2)
    assert stock(client,1).status_code==409
    assert stock(client,25).json()['available_tickets']==23

def test_concurrent_reservations(client):
    stock(client)
    with ThreadPoolExecutor(max_workers=24) as pool:
        codes=list(pool.map(lambda i:reserve(client,str(i)).status_code,range(100)))
    assert codes.count(200)==20
    assert codes.count(409)==80
    assert client.get('/inventory/evt-101').json()['available_tickets']==0

def test_release_before_reserve(client):
    stock(client)
    assert release(client).json()['quantity']==0
    assert reserve(client).status_code==409
    assert client.get('/inventory/evt-101').json()['available_tickets']==20

def test_persistence_metrics(client):
    stock(client);reserve(client)
    mod.init_db()
    assert client.get('/inventory/evt-101').json()['available_tickets']==19
    assert 'inventory_available_tickets{event_id="evt-101"} 19.0' in client.get('/metrics').text
    assert client.get('/health').status_code==200
