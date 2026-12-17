"""Read-only cross-service audit of a completed test run. Requires kubectl access."""
import argparse
import json
import subprocess

p=argparse.ArgumentParser()
p.add_argument('--namespace',default='ticketmei')
p.add_argument('--context',help='Optional kubectl context')
p.add_argument('--event',required=True)
p.add_argument('--run',required=True,help='RUN_ID printed by k6 or explicitly configured')
p.add_argument('--mode',choices=['burst','compensation'],default='burst')
a=p.parse_args()


def query(service,db,sql,params=()):
    # Python literals use repr, SQL uses bound parameters.
    code=(f"import sqlite3,json; c=sqlite3.connect({db!r}); c.row_factory=sqlite3.Row; "
          f"print(json.dumps([dict(x) for x in c.execute({sql!r},{tuple(params)!r})])); c.close()")
    cmd=['kubectl']+(['--context',a.context] if a.context else [])+['exec','-n',a.namespace,'deployment/'+service,'--','python','-c',code]
    return json.loads(subprocess.check_output(cmd,text=True))

prefix=('saga-' if a.mode=='burst' else 'comp-')+a.run+'-'
orders=query('order','/data/orders.db','SELECT id,status,quantity,customer_id FROM orders WHERE event_id=? AND substr(customer_id,1,?)=?',(a.event,len(prefix),prefix))
ids={r['id'] for r in orders}
confirmed={r['id'] for r in orders if r['status']=='CONFIRMED'}
failed={r['id'] for r in orders if r['status']=='FAILED'}
pending=ids-confirmed-failed
inventory=query('inventory','/data/inventory.db','SELECT * FROM inventory WHERE event_id=?',(a.event,))
assert len(inventory)==1,'Evento sem stock'
reservations=query('inventory','/data/inventory.db','SELECT order_id,status,quantity FROM reservations WHERE event_id=?',(a.event,))
active={r['order_id'] for r in reservations if r['status']=='RESERVED' and r['order_id'] in ids}
released={r['order_id'] for r in reservations if r['status']=='RELEASED' and r['order_id'] in ids}
# Query all successful records then filter to the current run. No cross-service writes.
paid={r['order_id'] for r in query('payment','/data/payment.db',"SELECT order_id FROM Payment WHERE status='SUCCESS'") if r['order_id'] in ids}
print(json.dumps({'orders':len(ids),'confirmed':len(confirmed),'failed':len(failed),'pending':len(pending),'paid':len(paid),'active_reservations':len(active),'released':len(released),'stock':inventory[0]},indent=2))
assert not pending,'Sagas pendentes; aguarda recuperação e volta a verificar'
assert paid==confirmed==active,'Divergência Order/Payment/Inventory'
assert inventory[0]['available_tickets']==inventory[0]['total_tickets']-sum(r['quantity'] for r in reservations if r['status']=='RESERVED'),'Stock inconsistente'
if a.mode=='burst':
    assert len(orders)==1000 and len(confirmed)==20 and len(failed)==980
    assert inventory[0]['available_tickets']==0
else:
    assert len(orders)==5 and len(failed)==5 and len(released)==5 and not confirmed
    assert inventory[0]['available_tickets']==20
print('PASS: consistencia entre as tres bases de dados')
