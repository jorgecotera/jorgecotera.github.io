const API='https://wayrasystem.online/asesoria-api';
const VAPID_PUBLIC_KEY='BNIZqK5dWAiegwsj3DSn-eWvpkGEaY-TKYz2LfuA__AWQka3fy94IYN_azucfeogV5tAalDLlh3F8EOW7WgZQjs';
const login=document.querySelector('#admin-login');
const consoleBox=document.querySelector('#admin-console');
const loginForm=document.querySelector('#admin-key-form');
const keyInput=document.querySelector('#admin-key');
const loginStatus=document.querySelector('#admin-login-status');
const dateInput=document.querySelector('#admin-date');
const statusBox=document.querySelector('#admin-status');
const rowsBox=document.querySelector('#admin-rows');
const notifyBtn=document.querySelector('#admin-notify');
const filtersBox=document.querySelector('#admin-filters');
const alertBanner=document.querySelector('#admin-alert-banner');
const alertText=document.querySelector('#admin-alert-text');
const alertWa=document.querySelector('#admin-alert-wa');
let adminKey=sessionStorage.getItem('senaAdminKey')||'';
let lastItems=[];
let activeFilter='todos';
let refreshTimer=null;
let lastMaxId=null;
let audioCtx=null;
let titleFlashTimer=null;
const baseTitle=document.title;
const money=new Intl.NumberFormat('es-CO',{style:'currency',currency:'COP',maximumFractionDigits:0});
function esc(value){return String(value??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));}
function headers(){return {'X-Admin-Key':adminKey};}
async function api(path,options={}){
  const response=await fetch(`${API}${path}`,{...options,headers:{...headers(),...(options.headers||{})}});
  if(response.status===401)throw new Error('Clave administrativa inválida.');
  if(!response.ok){const data=await response.json().catch(()=>({}));throw new Error(data.error||'Error del servidor.');}
  return response;
}
function showConsole(){login.hidden=true;consoleBox.hidden=false;startAutoRefresh();}
function showLogin(msg=''){consoleBox.hidden=true;login.hidden=false;loginStatus.textContent=msg;stopAutoRefresh();stopTitleFlash();}

// --- Alarma propia del sitio: no depende de los avisos del sistema operativo ---
function beep(times=1){
  try{
    audioCtx=audioCtx||new (window.AudioContext||window.webkitAudioContext)();
    if(audioCtx.state==='suspended')audioCtx.resume();
    let t=audioCtx.currentTime;
    for(let i=0;i<times;i++){
      const osc=audioCtx.createOscillator(); const gain=audioCtx.createGain();
      osc.type='sine'; osc.frequency.value=660;
      gain.gain.setValueAtTime(0.0001,t);
      gain.gain.exponentialRampToValueAtTime(0.16,t+0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001,t+0.28);
      osc.connect(gain); gain.connect(audioCtx.destination);
      osc.start(t); osc.stop(t+0.3);
      t+=0.4;
    }
  }catch(e){/* el navegador puede bloquear audio sin interacción previa */}
}
function unlockAudio(){try{audioCtx=audioCtx||new (window.AudioContext||window.webkitAudioContext)();if(audioCtx.state==='suspended')audioCtx.resume();}catch(e){}}
function startTitleFlash(msg){
  stopTitleFlash();
  let on=false;
  titleFlashTimer=setInterval(()=>{document.title=on?baseTitle:msg;on=!on;},900);
  const stop=()=>stopTitleFlash();
  window.addEventListener('focus',stop,{once:true});
  document.addEventListener('visibilitychange',function vis(){if(document.visibilityState==='visible'){stop();document.removeEventListener('visibilitychange',vis);}});
}
function stopTitleFlash(){if(titleFlashTimer){clearInterval(titleFlashTimer);titleFlashTimer=null;}document.title=baseTitle;}
function showAlertBanner(mensaje,waLink){
  alertText.textContent=mensaje;
  if(waLink){alertWa.href=waLink;alertWa.hidden=false;}else{alertWa.hidden=true;}
  alertBanner.hidden=false;
}
document.querySelector('#admin-alert-dismiss')?.addEventListener('click',()=>{alertBanner.hidden=true;});
function checkForNewRequests(items){
  const ids=items.map(r=>Number(r.id)).filter(n=>!isNaN(n));
  const maxId=ids.length?Math.max(...ids):0;
  if(lastMaxId!==null&&maxId>lastMaxId){
    const nuevas=items.filter(r=>Number(r.id)>lastMaxId).sort((a,b)=>Number(a.id)-Number(b.id));
    const ultima=nuevas[nuevas.length-1];
    const mensaje=nuevas.length===1
      ?`¡Nueva solicitud! ${ultima.nombre} · ${ultima.programa} · ${ultima.code}`
      :`¡${nuevas.length} solicitudes nuevas! La más reciente: ${ultima.nombre} · ${ultima.code}`;
    beep(1);
    startTitleFlash(`(1) Nueva solicitud — Gestión SENA`);
    showAlertBanner(mensaje,ultima.wa_link||null);
  }
  lastMaxId=maxId;
}

// --- Prioridad y ventanas de tiempo ---
function hoursUntil(fechaStr){
  const hoy=new Date(); hoy.setHours(0,0,0,0);
  const objetivo=new Date(fechaStr+'T00:00:00');
  return (objetivo-hoy)/36e5;
}
function rowBadge(r){
  if(r.estado==='cancelado'||r.estado==='atendido')return '';
  const h=hoursUntil(r.fecha_atencion);
  if(h>=0&&h<24)return '<span class="badge badge-hoy">HOY</span>';
  if(h>=24&&h<=48)return '<span class="badge badge-proxima">PRÓXIMA</span>';
  return '';
}
function rowClass(r){
  if(r.estado==='cancelado'||r.estado==='atendido')return '';
  const h=hoursUntil(r.fecha_atencion);
  return (h>=0&&h<=48)?'row-urgente':'';
}
function matchesFilter(r){
  if(activeFilter==='todos')return true;
  if(activeFilter==='proximos'){const h=hoursUntil(r.fecha_atencion);return h>=0&&h<=48&&r.estado!=='cancelado'&&r.estado!=='atendido';}
  if(activeFilter==='pendientes')return r.pago_estado==='pendiente'||r.pago_estado==='pendiente_verificacion';
  return r.estado===activeFilter;
}
function updateFilterCounts(items){
  const count=f=>items.filter(r=>{const prev=activeFilter;activeFilter=f;const m=matchesFilter(r);activeFilter=prev;return m;}).length;
  document.querySelector('#f-todos').textContent=items.length;
  document.querySelector('#f-proximos').textContent=count('proximos');
  document.querySelector('#f-pendientes').textContent=count('pendientes');
  document.querySelector('#f-confirmado').textContent=count('confirmado');
  document.querySelector('#f-atendido').textContent=count('atendido');
  document.querySelector('#f-cancelado').textContent=count('cancelado');
}
function renderRows(){
  const visible=lastItems.filter(matchesFilter);
  rowsBox.innerHTML=visible.map(r=>{
    const id=Number(r.id);
    return `<tr class="${rowClass(r)}"><td><strong>${esc(r.code)}</strong> ${rowBadge(r)}</td><td>${esc(r.nombre)}</td><td>${esc(r.telefono)}</td><td>${esc(r.programa)}</td><td>${esc(r.fecha_atencion)}</td><td>${esc(r.pago_estado)}<br><small>${esc(r.pago_metodo||r.pago_declarado)}</small></td><td>${r.has_comprobante?`<button class="receipt" data-receipt="${id}">Ver</button>`:'No'}</td><td>${esc(r.estado)}</td><td>${r.wa_link?`<a class="wa-link" href="${esc(r.wa_link)}" target="_blank" rel="noopener noreferrer">📲 Responder</a>`:'—'}</td><td><div class="admin-actions">${r.pago_estado==='confirmado'?'':`<button class="ok" data-id="${id}" data-pay="confirmado">Confirmar pago</button>`}<button data-id="${id}" data-state="atendido">Atendido</button><button class="cancel" data-id="${id}" data-state="cancelado">Cancelar</button></div></td></tr>`;
  }).join('');
}
async function load(){
  const date=dateInput.value;
  statusBox.textContent='Cargando…';
  try{
    const qs=date?`?fecha=${encodeURIComponent(date)}`:'';
    const [listRes,sumRes]=await Promise.all([api(`/admin/solicitudes${qs}`),api(`/admin/resumen${qs}`)]);
    const list=await listRes.json(); const sum=await sumRes.json();
    document.querySelector('#kpi-total').textContent=sum.total;
    document.querySelector('#kpi-confirmed').textContent=sum.confirmados;
    document.querySelector('#kpi-pending').textContent=sum.pendientes;
    document.querySelector('#kpi-value').textContent=money.format(sum.valor_confirmado);
    lastItems=list.items||[];
    checkForNewRequests(lastItems);
    updateFilterCounts(lastItems);
    renderRows();
    statusBox.textContent=`${lastItems.length} registros cargados · actualizado ${new Date().toLocaleTimeString('es-CO')}.`;
  }catch(e){statusBox.textContent=e.message;if(/Clave/.test(e.message)){sessionStorage.removeItem('senaAdminKey');adminKey='';showLogin(e.message);}}
}
function startAutoRefresh(){
  stopAutoRefresh();
  refreshTimer=setInterval(()=>{if(document.visibilityState==='visible')load();},25000);
}
function stopAutoRefresh(){if(refreshTimer){clearInterval(refreshTimer);refreshTimer=null;}}
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'&&!consoleBox.hidden)load();});

filtersBox?.addEventListener('click',e=>{
  const b=e.target.closest('button[data-filter]'); if(!b)return;
  activeFilter=b.dataset.filter;
  filtersBox.querySelectorAll('button').forEach(x=>x.classList.toggle('active',x===b));
  renderRows();
});

loginForm?.addEventListener('submit',async e=>{e.preventDefault();unlockAudio();adminKey=keyInput.value.trim();try{await api('/admin/resumen');sessionStorage.setItem('senaAdminKey',adminKey);showConsole();load();}catch(err){showLogin(err.message);}});
document.querySelector('#admin-refresh')?.addEventListener('click',load);
dateInput?.addEventListener('change',load);
document.querySelector('#admin-logout')?.addEventListener('click',()=>{adminKey='';sessionStorage.removeItem('senaAdminKey');showLogin('Sesión cerrada.');});
rowsBox?.addEventListener('click',async e=>{const b=e.target.closest('button[data-id]');if(!b)return;const body={};if(b.dataset.pay)body.pago_estado=b.dataset.pay;if(b.dataset.state)body.estado=b.dataset.state;try{await api(`/admin/solicitudes/${b.dataset.id}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});load();}catch(err){statusBox.textContent=err.message;}});
rowsBox?.addEventListener('click',async e=>{const b=e.target.closest('button[data-receipt]');if(!b)return;statusBox.textContent='Abriendo comprobante…';try{const r=await api(`/admin/solicitudes/${b.dataset.receipt}/comprobante`);const blob=await r.blob();const url=URL.createObjectURL(blob);window.open(url,'_blank','noopener');setTimeout(()=>URL.revokeObjectURL(url),60000);statusBox.textContent='Comprobante abierto.';}catch(err){statusBox.textContent=err.message;}});
async function download(path){try{const r=await api(path);const blob=await r.blob();const disp=r.headers.get('content-disposition')||'';const m=disp.match(/filename\*?=(?:UTF-8'')?"?([^";]+)/i);const name=m?decodeURIComponent(m[1]):'solicitudes.xlsx';const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}catch(e){statusBox.textContent=e.message;}}
document.querySelector('#admin-export-day')?.addEventListener('click',()=>{if(!dateInput.value){statusBox.textContent='Seleccione primero una fecha.';return;}download(`/admin/export.xlsx?fecha=${encodeURIComponent(dateInput.value)}`);});
document.querySelector('#admin-export-all')?.addEventListener('click',()=>download('/admin/export.xlsx?all=1'));

// --- Notificaciones push ---
function urlBase64ToUint8Array(base64String){
  const padding='='.repeat((4-base64String.length%4)%4);
  const base64=(base64String+padding).replace(/-/g,'+').replace(/_/g,'/');
  const raw=atob(base64); const out=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)out[i]=raw.charCodeAt(i);
  return out;
}
async function enablePush(){
  if(!('serviceWorker' in navigator)||!('PushManager' in window)){
    statusBox.textContent='Este navegador no admite notificaciones push.'; return;
  }
  try{
    const permission=await Notification.requestPermission();
    if(permission!=='granted'){statusBox.textContent='Permiso de notificaciones denegado.';return;}
    const reg=await navigator.serviceWorker.register('sw.js');
    await navigator.serviceWorker.ready;
    let sub=await reg.pushManager.getSubscription();
    if(!sub){
      sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:urlBase64ToUint8Array(VAPID_PUBLIC_KEY)});
    }
    await api('/admin/push-subscribe',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(sub.toJSON())});
    notifyBtn.textContent='🔔 Notificaciones activas'; notifyBtn.disabled=true;
    statusBox.textContent='Notificaciones activadas en este navegador.';
  }catch(err){statusBox.textContent='No se pudo activar: '+err.message;}
}
notifyBtn?.addEventListener('click',enablePush);

consoleBox?.addEventListener('click',unlockAudio,{once:true});

if(adminKey){showConsole();load();}
