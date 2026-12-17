import os
import httpx

INVENTORY_URL = os.getenv('INVENTORY_URL','http://inventory:8005').rstrip('/')
TIMEOUT = float(os.getenv('INVENTORY_REQUEST_TIMEOUT','3.0'))

async def reserve(client, order):
    response = await client.post(INVENTORY_URL+'/inventory/reserve',json={
        'order_id':order['id'],'event_id':order['event_id'],'quantity':order['quantity']},timeout=TIMEOUT)
    if response.status_code in (404,409): return response.status_code
    response.raise_for_status()
    data=response.json()
    if data.get('status')!='RESERVED' or data.get('order_id')!=order['id']:
        raise ValueError('Invalid reservation response')
    return 200

async def release(client,oid):
    response=await client.post(INVENTORY_URL+'/inventory/release',json={'order_id':oid},timeout=TIMEOUT)
    response.raise_for_status()
    data=response.json()
    if data.get('status')!='RELEASED' or data.get('order_id')!=oid:
        raise ValueError('Invalid release response')

async def cancel_payment(client,payment_url,oid):
    response=await client.post(payment_url.rstrip('/')+'/payments/cancel',json={'order_id':oid},timeout=TIMEOUT)
    response.raise_for_status()
    status=response.json().get('status')
    if status not in ('PAID','CANCELLED'): raise ValueError('Invalid cancellation response')
    return status
