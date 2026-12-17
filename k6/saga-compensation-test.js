import http from 'k6/http';
import { check,sleep } from 'k6';
import { Trend } from 'k6/metrics';
const BASE=__ENV.BASE_URL||'http://localhost:8000';
const INV=__ENV.INVENTORY_URL||'http://localhost:8005';
const PAY=__ENV.PAYMENT_URL||'http://localhost:8004';
const EVENT=__ENV.EVENT_ID||'evt-104';
const headers={'Content-Type':'application/json'};
const latency=new Trend('saga_compensated_latency_ms',true);
export const options={vus:1,iterations:5,thresholds:{checks:['rate==1']}};
function faults(rate){return http.post(`${PAY}/payments/configure-faults`,JSON.stringify({error_rate:rate,latency_seconds:0}),{headers});}
export function setup(){
  const r=http.post(`${INV}/inventory/stock`,JSON.stringify({event_id:EVENT,total_tickets:20}),{headers});
  if(r.status!==200||r.json('available_tickets')!==20)throw new Error('Evento sem 20 bilhetes livres');
  if(faults(1).status!==200)throw new Error('Cannot configure faults');
  const run=__ENV.RUN_ID||String(Date.now()); console.log('RUN_ID='+run); return {run};
}
export default function(data){
  const r=http.post(`${BASE}/orders`,JSON.stringify({customer_id:`comp-${data.run}-${__ITER}`,event_id:EVENT,quantity:1,email:'comp@example.com'}),{headers});
  check(r,{'503 compensated':r=>r.status===503&&r.json('error')==='Payment system unavailable, try again later'});
  latency.add(r.timings.duration);
  const stock=http.get(`${INV}/inventory/${EVENT}`);
  check(stock,{'stock restored':r=>r.status===200&&r.json('available_tickets')===20});
  sleep(0.3);
}
export function teardown(){if(faults(0).status!==200)throw new Error('Restore Payment manually');}
