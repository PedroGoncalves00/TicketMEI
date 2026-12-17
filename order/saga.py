"""Saga durável. Apenas um processo Order por DB; recuperação por passos persistidos."""
import asyncio
import json
import logging
from datetime import datetime, timezone
from time import perf_counter
from prometheus_client import Counter, Histogram
try:
    from inventory_client import reserve, release, cancel_payment
    from circuit_breaker import CircuitBreakerOpenError
except ImportError:
    from order.inventory_client import reserve, release, cancel_payment
    from order.circuit_breaker import CircuitBreakerOpenError

log=logging.getLogger('ticketmei.saga')
initiated=Counter('saga_transactions_initiated_total','Checkout flows started')
success=Counter('saga_transactions_success_total','Completed Sagas')
aborted=Counter('saga_transactions_aborted_total','Aborted Sagas')
compensations=Counter('saga_compensations_executed_total','Compensation attempts',['outcome'])
duration=Histogram('saga_duration_seconds','Duration of completed Saga attempts',['outcome'])
for outcome in ('success','failed'): compensations.labels(outcome)
for outcome in ('success','rejected','compensated','pending'): duration.labels(outcome)


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS saga_steps (order_id TEXT PRIMARY KEY, phase TEXT NOT NULL, reason TEXT)')


def create(db,oid):
    db.execute("INSERT INTO saga_steps(order_id,phase) VALUES (?,'RESERVING')",(oid,))


class Saga:
    def __init__(self,db,cb,client,payment_url,orders_counter):
        self.db=db;self.cb=cb;self.client=client;self.payment_url=payment_url;self.orders_counter=orders_counter
        self.active=set()

    def phase(self,oid,phase,reason=None):
        with self.db() as db:
            db.execute('UPDATE saga_steps SET phase=?,reason=? WHERE order_id=?',(phase,reason,oid))

    def finish(self,order,confirmed,reason=None):
        oid=order['id'];status='CONFIRMED' if confirmed else 'FAILED'
        with self.db() as db:
            row=db.execute('SELECT phase FROM saga_steps WHERE order_id=?',(oid,)).fetchone()
            if row['phase']=='DONE': return
            db.execute('UPDATE orders SET status=? WHERE id=?',(status,oid))
            if confirmed:
                message={'event_type':'OrderCreated','order_id':oid,'email':order['email'],'created_at':order['created_at']}
                db.execute('INSERT OR IGNORE INTO outbox (id,payload) VALUES (?,?)',(oid,json.dumps(message)))
            db.execute("UPDATE saga_steps SET phase='DONE',reason=? WHERE order_id=?",(reason,oid))
        (success if confirmed else aborted).inc()
        self.orders_counter.labels(status=status).inc()
        order['status']=status

    async def compensate(self,order,reason):
        oid=order['id'];self.phase(oid,'RELEASING',reason)
        try:
            await release(self.client,oid)
        except Exception:
            compensations.labels('failed').inc()
            log.exception('Compensacao pendente: %s',oid)
            return False
        compensations.labels('success').inc()
        self.finish(order,False,reason)
        return True

    async def settle_payment(self,order):
        # Se houve timeout, uma cobrança ainda em curso pode terminar. Cancelamento
        # atómico impede cobranças tardias; se já houve sucesso, confirma em vez de libertar.
        try:
            status=await cancel_payment(self.client,self.payment_url,order['id'])
        except Exception:
            log.exception('Resultado Payment incerto: %s',order['id'])
            return 'pending'
        if status=='PAID':
            self.finish(order,True,'paid_before_cancel');return 'success'
        return 'compensated' if await self.compensate(order,'payment_failed') else 'pending'

    @staticmethod
    def response(order,outcome,code=503):
        if outcome=='success': return 201,order
        if outcome=='rejected': return code,{'error':'Insufficient stock' if code==409 else 'Unknown event stock','order_id':order['id']}
        if outcome=='pending': return 503,{'error':'Saga recovery pending','order_id':order['id'],'status':'PENDING'}
        return 503,{'error':'Payment system unavailable, try again later'}

    async def checkout(self,order):
        oid=order['id'];self.active.add(oid);initiated.inc();start=perf_counter();outcome='pending'
        try:
            try:
                reserved=await reserve(self.client,order)
            except Exception:
                # Timeout de reserva também é ambíguo: release cria tombstone se necessário.
                if await self.compensate(order,'reserve_uncertain'):
                    outcome='compensated'
                return 503,{'error':'Inventory unavailable','order_id':oid,'status':order['status']}
            if reserved in (404,409):
                self.finish(order,False,'stock_rejected');outcome='rejected'
                return self.response(order,outcome,reserved)
            self.phase(oid,'PAYING')
            try:
                await self.cb.call_payment(self.payment_url,{'order_id':oid,'amount':float(order['total_amount'])})
            except CircuitBreakerOpenError as exc:
                # Quando OPEN sem tentativa, não contactar Payment de novo.
                if not getattr(exc,'attempted',True):
                    outcome='compensated' if await self.compensate(order,'payment_failed') else 'pending'
                else:
                    outcome=await self.settle_payment(order)
            except Exception:
                outcome=await self.settle_payment(order)
            else:
                self.finish(order,True);outcome='success'
            return self.response(order,outcome)
        finally:
            self.active.discard(oid);duration.labels(outcome).observe(perf_counter()-start)

    async def recover_once(self):
        with self.db() as db:
            rows=[dict(r) for r in db.execute("SELECT o.*,s.phase,s.reason FROM orders o JOIN saga_steps s ON s.order_id=o.id WHERE s.phase!='DONE'")]
        for order in rows:
            oid=order['id']
            if oid in self.active: continue
            self.active.add(oid)
            try:
                with self.db() as db:
                    latest=db.execute('SELECT phase,reason FROM saga_steps WHERE order_id=?',(oid,)).fetchone()
                if latest is None or latest['phase']=='DONE': continue
                phase=latest['phase'];reason=latest['reason']
                order.pop('phase');order.pop('reason')
                if phase=='PAYING': await self.settle_payment(order)
                else: await self.compensate(order,reason or 'reserve_uncertain')
            except Exception:
                log.exception('Falha ao recuperar Saga %s',oid)
            finally: self.active.discard(oid)

    async def recovery_loop(self):
        while True:
            try: await self.recover_once()
            except Exception: log.exception('Falha no ciclo de recuperacao')
            await asyncio.sleep(2)
