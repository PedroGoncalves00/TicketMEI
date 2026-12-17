import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';
const BASE=__ENV.BASE_URL||'http://localhost:8000';
const INVENTORY=__ENV.INVENTORY_URL||'http://localhost:8005';
const PAYMENT=__ENV.PAYMENT_URL||'http://localhost:8004';
const EVENT=__ENV.EVENT_ID||'evt-103';
const headers={'Content-Type':'application/json'};
const confirmed=new Counter('saga_confirmed');
const rejected=new Counter('saga_rejected');
const unexpected=new Counter('saga_unexpected');
const successTime=new Trend('saga_success_latency_ms',true);
const rejectTime=new Trend('saga_rejected_latency_ms',true);
export const options={scenarios:{burst:{executor:'per-vu-iterations',vus:1000,iterations:1,maxDuration:'3m'}},thresholds:{saga_confirmed:['count==20'],saga_rejected:['count==980'],saga_unexpected:['count==0'],checks:['rate==1'],iterations:['count==1000']}};
export function setup(){
  // Requer evento de teste sem reservas anteriores. Nunca apagar dados de produção.
  const r=http.post(`${PAYMENT}/payments/configure-faults`,JSON.stringify({error_rate:0,latency_seconds:0}),{headers});
  if(r.status!==200) throw new Error('Payment not configured: '+r.status);
  const s=http.post(`${INVENTORY}/inventory/stock`,JSON.stringify({event_id:EVENT,total_tickets:20}),{headers});
  if(s.status!==200||s.json('available_tickets')!==20) throw new Error('Evento necessita 20 bilhetes livres e zero reservas anteriores');
  const run=__ENV.RUN_ID||String(Date.now()); console.log('RUN_ID='+run); return {run};
}
export default function(data){
  const r = http.post(
    `${BASE}/orders`,
    JSON.stringify({
        customer_id: `saga-${data.run}-${__VU}`,
        event_id: EVENT,
        quantity: 1,
        email: `saga${__VU}@example.com`
    }),
    {
        headers: Object.assign({}, headers, {
            'X-Forwarded-For': `10.77.${Math.floor((__VU-1)/250)}.${((__VU-1)%250)+1}`
        }),
        timeout: '120s'
    }
);
  let ok=false,no=false;
  try {ok=r.status===201&&r.json('status')==='CONFIRMED';no=r.status===409&&r.json('error')==='Insufficient stock';} catch(e){}
  confirmed.add(ok?1:0);rejected.add(no?1:0);unexpected.add(ok||no?0:1);
  if(ok)successTime.add(r.timings.duration);if(no)rejectTime.add(r.timings.duration);
  check(r,{'201 confirmed or 409 no stock':()=>ok||no});
}
export function teardown(){
  const r=http.get(`${INVENTORY}/inventory/${EVENT}`);
  if(r.status!==200||r.json('available_tickets')!==0) throw new Error('Stock final incorrect: '+r.body);
  console.log('Stock final: '+r.body);
}
