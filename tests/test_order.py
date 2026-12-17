import importlib.util
import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

path = Path(__file__).resolve().parents[1] / 'order' / 'main.py'
spec = importlib.util.spec_from_file_location('order_main_test', path)

mod = importlib.util.module_from_spec(spec)
with patch.dict(os.environ, {'DISABLE_OUTBOX_PUBLISHER': '1'}):
    spec.loader.exec_module(mod)


@pytest.fixture(autouse=True)
def inventory_mock(monkeypatch):
    monkeypatch.setattr(mod.saga,'reserve',AsyncMock(return_value=200))
    monkeypatch.setattr(mod.saga,'release',AsyncMock())
    monkeypatch.setattr(mod.saga,'cancel_payment',AsyncMock(return_value='CANCELLED'))


def test_order_confirmed_and_get(tmp_path):
    mod.DB_PATH = tmp_path / 'orders.db'
    with patch.dict(os.environ, {'DISABLE_OUTBOX_PUBLISHER': '1'}):
        with TestClient(mod.app) as client:
            def fake_catalog(request):
                return httpx.Response(200, json={'id': 'evt-101', 'price_eur': 85})

            mock = httpx.AsyncClient(
                base_url='http://catalog:8001',
                transport=httpx.MockTransport(fake_catalog),
            )
            mod.app.state.catalog_client = mock

            with patch.object(
                mod.cb,
                'call_payment',
                new=AsyncMock(return_value={'status': 'SUCCESS'}),
            ):
                payload = {
                    'customer_id': 'customer-1',
                    'event_id': 'evt-101',
                    'email': 'abc@example.com',
                    'quantity': 2,
                }
                resp = client.post('/orders', json=payload)
                assert resp.status_code == 201, resp.text
                oid = resp.json()['id']
                assert resp.json()['status'] == 'CONFIRMED'
                assert resp.json()['total_amount'] == '170.00'
                assert client.get(f'/orders/{oid}').json()['customer_id'] == 'customer-1'
                assert client.get(f'/orders/{oid}').json()['status'] == 'CONFIRMED'
                assert mod.count_pending() == 1

                metrics_text = client.get('/metrics').text
                assert 'orders_initiated_total' in metrics_text
                assert 'orders_outbox_pending' in metrics_text
                assert 'circuit_breaker_state' in metrics_text
                assert 'circuit_breaker_fallbacks_total' in metrics_text
                assert 'payment_client_requests_total' in metrics_text


def test_order_payment_unavailable_fallback(tmp_path):
    mod.DB_PATH = tmp_path / 'orders.db'
    with patch.dict(os.environ, {'DISABLE_OUTBOX_PUBLISHER': '1'}):
        with TestClient(mod.app) as client:
            def fake_catalog(request):
                return httpx.Response(200, json={'id': 'evt-101', 'price_eur': 85})

            mock = httpx.AsyncClient(
                base_url='http://catalog:8001',
                transport=httpx.MockTransport(fake_catalog),
            )
            mod.app.state.catalog_client = mock

            with patch.object(
                mod.cb,
                'call_payment',
                new=AsyncMock(side_effect=mod.CircuitBreakerOpenError('Circuit breaker is OPEN')),
            ):
                payload = {
                    'customer_id': 'customer-2',
                    'event_id': 'evt-101',
                    'email': 'abc@example.com',
                    'quantity': 1,
                }
                resp = client.post('/orders', json=payload)
                assert resp.status_code == 503, resp.text
                assert resp.json() == {'error': 'Payment system unavailable, try again later'}
                assert mod.count_pending() == 0


def test_quantity_and_missing_order(tmp_path):
    mod.DB_PATH = tmp_path / 'orders.db'
    with patch.dict(os.environ, {'DISABLE_OUTBOX_PUBLISHER': '1'}):
        with TestClient(mod.app) as client:
            base = {'customer_id': 'a', 'event_id': 'evt-101', 'email': 'abc@example.com'}
            assert client.post('/orders', json={**base, 'quantity': 0}).status_code == 422
            assert client.post('/orders', json={**base, 'quantity': 5}).status_code == 422
            assert client.get('/orders/inexistente').status_code == 404


def test_unknown_event(tmp_path):
    mod.DB_PATH = tmp_path / 'orders.db'
    with patch.dict(os.environ, {'DISABLE_OUTBOX_PUBLISHER': '1'}):
        with TestClient(mod.app) as client:
            mod.app.state.catalog_client = httpx.AsyncClient(
                base_url='http://catalog:8001',
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(404, json={'detail': 'not found'})
                ),
            )
            resp = client.post(
                '/orders',
                json={'customer_id': 'a', 'event_id': 'bad', 'quantity': 1, 'email': 'a@b.pt'},
            )
            assert resp.status_code == 404


def test_saga_no_stock_does_not_pay(tmp_path,monkeypatch):
    mod.DB_PATH=tmp_path/'orders.db'
    monkeypatch.setattr(mod.saga,'reserve',AsyncMock(return_value=409))
    pay=AsyncMock();monkeypatch.setattr(mod.cb,'call_payment',pay)
    with patch.dict(os.environ,{'DISABLE_OUTBOX_PUBLISHER':'1'}), TestClient(mod.app) as client:
        mod.app.state.catalog_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'price_eur':85})),base_url='http://catalog:8001')
        r=client.post('/orders',json={'customer_id':'a','event_id':'evt-101','quantity':1,'email':'a@b.pt'})
        assert r.status_code==409
        pay.assert_not_awaited();mod.saga.release.assert_not_awaited()
        assert client.get('/orders/'+r.json()['order_id']).json()['status']=='FAILED'


def test_saga_compensation_after_payment_failure(tmp_path,monkeypatch):
    mod.DB_PATH=tmp_path/'orders.db'
    monkeypatch.setattr(mod.cb,'call_payment',AsyncMock(side_effect=mod.CircuitBreakerOpenError('failure')))
    with patch.dict(os.environ,{'DISABLE_OUTBOX_PUBLISHER':'1'}), TestClient(mod.app) as client:
        mod.app.state.catalog_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'price_eur':85})),base_url='http://catalog:8001')
        r=client.post('/orders',json={'customer_id':'a','event_id':'evt-101','quantity':1,'email':'a@b.pt'})
        assert r.status_code==503
        mod.saga.release.assert_awaited_once()
        assert mod.count_pending()==0
        assert 'saga_compensations_executed_total' in client.get('/metrics').text


def test_saga_late_success_not_released(tmp_path,monkeypatch):
    mod.DB_PATH=tmp_path/'orders.db'
    monkeypatch.setattr(mod.cb,'call_payment',AsyncMock(side_effect=mod.CircuitBreakerOpenError('timeout')))
    monkeypatch.setattr(mod.saga,'cancel_payment',AsyncMock(return_value='PAID'))
    with patch.dict(os.environ,{'DISABLE_OUTBOX_PUBLISHER':'1'}), TestClient(mod.app) as client:
        mod.app.state.catalog_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'price_eur':85})),base_url='http://catalog:8001')
        r=client.post('/orders',json={'customer_id':'a','event_id':'evt-101','quantity':1,'email':'a@b.pt'})
        assert r.status_code==201
        mod.saga.release.assert_not_awaited()
        assert mod.count_pending()==1
