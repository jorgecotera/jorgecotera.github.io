import io, os, re, sqlite3, unicodedata, smtplib, ssl, json, threading
from email.mime.text import MIMEText
from datetime import datetime, timezone, timedelta
from pathlib import Path
from flask import Flask, request, jsonify, send_file, abort
from openpyxl import Workbook
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from werkzeug.utils import secure_filename
from pywebpush import webpush, WebPushException

app=Flask(__name__)
DB=Path(os.environ.get('DB_PATH','/data/asesoria.sqlite3'))
UPLOAD_DIR=Path(os.environ.get('UPLOAD_DIR','/uploads'))
ADMIN_KEY=os.environ.get('ADMIN_KEY','')
ALLOWED_ORIGIN='https://jorgecotera.github.io'
MAX_UPLOAD=5*1024*1024

# --- Avisos: correo y notificaciones push (opcionales; si no estan configurados, no se envian) ---
VAPID_PRIVATE_KEY_PATH=os.environ.get('VAPID_PRIVATE_KEY_PATH','/data/vapid_private_key.pem')
VAPID_SUB=os.environ.get('VAPID_SUB','mailto:sena.jorgecotera@gmail.com')
SMTP_HOST=os.environ.get('SMTP_HOST','smtp.gmail.com')
SMTP_PORT=int(os.environ.get('SMTP_PORT','587'))
SMTP_USER=os.environ.get('SMTP_USER','')
SMTP_PASSWORD=os.environ.get('SMTP_PASSWORD','')
SMTP_TO=os.environ.get('SMTP_TO','sena.jorgecotera@gmail.com')
ADMIN_WA_CONTACT_NAME=os.environ.get('ADMIN_WA_NAME','Jorge Alonso Cotera')

SCHEMA='''
CREATE TABLE IF NOT EXISTS solicitudes(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 code TEXT UNIQUE,
 nombre TEXT NOT NULL,
 familiar TEXT,
 telefono TEXT NOT NULL,
 correo TEXT,
 programa TEXT NOT NULL,
 fecha_atencion TEXT NOT NULL,
 documento_tipo TEXT,
 documento_numero TEXT,
 pago_declarado TEXT NOT NULL DEFAULT 'pendiente',
 pago_metodo TEXT,
 pago_referencia TEXT,
 pago_estado TEXT NOT NULL DEFAULT 'pendiente',
 pago_verificado_at TEXT,
 comprobante_path TEXT,
 estado TEXT NOT NULL DEFAULT 'solicitud_recibida',
 observaciones TEXT,
 consentimiento_at TEXT NOT NULL,
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_solicitudes_fecha ON solicitudes(fecha_atencion);
CREATE INDEX IF NOT EXISTS idx_solicitudes_pago ON solicitudes(pago_estado);
CREATE TABLE IF NOT EXISTS push_subscriptions(
 endpoint TEXT PRIMARY KEY,
 p256dh TEXT NOT NULL,
 auth TEXT NOT NULL,
 created_at TEXT NOT NULL
);
'''

def conn():
    c=sqlite3.connect(DB)
    c.row_factory=sqlite3.Row
    return c

def init_db():
    DB.parent.mkdir(parents=True,exist_ok=True); UPLOAD_DIR.mkdir(parents=True,exist_ok=True)
    with conn() as c: c.executescript(SCHEMA)
init_db()

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')

def cors(resp):
    origin=request.headers.get('Origin')
    if origin==ALLOWED_ORIGIN:
        resp.headers['Access-Control-Allow-Origin']=origin
        resp.headers['Vary']='Origin'
        resp.headers['Access-Control-Allow-Headers']='Content-Type, X-Admin-Key'
        resp.headers['Access-Control-Allow-Methods']='GET, POST, PATCH, OPTIONS'
    return resp
app.after_request(cors)

@app.route('/<path:path>',methods=['OPTIONS'])
@app.route('/',methods=['OPTIONS'])
def options(path=''): return ('',204)

def admin_required():
    if not ADMIN_KEY or request.headers.get('X-Admin-Key')!=ADMIN_KEY: abort(401)

def clean(v,limit=500): return (v or '').strip()[:limit]

def valid_date(v):
    try: datetime.strptime(v,'%Y-%m-%d'); return True
    except Exception: return False

def normalize_wa_number(telefono):
    """Deja solo digitos y antepone el indicativo de Colombia (57) cuando falta."""
    digits=re.sub(r'\D','',telefono or '')
    if not digits: return None
    if digits.startswith('57') and len(digits)>=11: return digits
    if digits.startswith('0057'): return digits[2:]
    if len(digits)==10 and digits.startswith('3'): return '57'+digits
    return digits

def build_wa_link(nombre,telefono,code,programa):
    numero=normalize_wa_number(telefono)
    if not numero: return None
    primer_nombre=(nombre or '').strip().split(' ')[0] or 'Estimado(a)'
    mensaje=(f"Hola {primer_nombre}, soy {ADMIN_WA_CONTACT_NAME}, del servicio de Preparacion SENA. "
             f"Recibi tu solicitud (codigo {code}) para {programa}. Quedo atento(a) para coordinar los detalles.")
    import urllib.parse
    return f"https://wa.me/{numero}?text={urllib.parse.quote(mensaje)}"

def send_admin_email(subject,body_text):
    if not (SMTP_USER and SMTP_PASSWORD and SMTP_TO):
        app.logger.info('Correo de aviso omitido: SMTP no configurado.')
        return
    def _send():
        try:
            msg=MIMEText(body_text,'plain','utf-8')
            msg['Subject']=subject; msg['From']=SMTP_USER; msg['To']=SMTP_TO
            ctx=ssl.create_default_context()
            with smtplib.SMTP(SMTP_HOST,SMTP_PORT,timeout=15) as server:
                server.starttls(context=ctx)
                server.login(SMTP_USER,SMTP_PASSWORD)
                server.sendmail(SMTP_USER,[SMTP_TO],msg.as_string())
        except Exception as e:
            app.logger.warning(f'No se pudo enviar el correo de aviso: {e}')
    threading.Thread(target=_send,daemon=True).start()

def send_push_to_admins(title,body,url):
    if not Path(VAPID_PRIVATE_KEY_PATH).is_file():
        app.logger.info('Notificacion push omitida: VAPID no configurado.')
        return
    def _send():
        payload=json.dumps({'title':title,'body':body,'url':url})
        with conn() as c:
            subs=[dict(r) for r in c.execute('SELECT * FROM push_subscriptions')]
        for sub in subs:
            subscription_info={'endpoint':sub['endpoint'],'keys':{'p256dh':sub['p256dh'],'auth':sub['auth']}}
            try:
                webpush(subscription_info=subscription_info,data=payload,
                        vapid_private_key=VAPID_PRIVATE_KEY_PATH,
                        vapid_claims={'sub':VAPID_SUB})
            except WebPushException as e:
                status=getattr(e.response,'status_code',None)
                if status in (404,410):
                    with conn() as c: c.execute('DELETE FROM push_subscriptions WHERE endpoint=?',(sub['endpoint'],))
                else:
                    app.logger.warning(f'Fallo al enviar notificacion push: {e}')
    threading.Thread(target=_send,daemon=True).start()

def notify_new_request(code,nombre,telefono,programa,fecha,familiar,correo):
    wa_link=build_wa_link(nombre,telefono,code,programa)
    body_lines=[
        f'Codigo: {code}', f'Nombre: {nombre}', f'Telefono: {telefono}',
        f'Acudiente/familiar: {familiar or "-"}', f'Correo: {correo or "-"}',
        f'Programa: {programa}', f'Fecha de atencion: {fecha}',
    ]
    if wa_link: body_lines.append(f'Responder por WhatsApp: {wa_link}')
    body_lines.append('')
    body_lines.append('Panel: https://jorgecotera.github.io/redesign-b/gestion-asesoria-sena.html')
    send_admin_email(f'Nueva solicitud SENA: {code}', '\n'.join(body_lines))
    send_push_to_admins(f'Nueva solicitud SENA: {nombre}', f'{programa} · {fecha} · {code}', wa_link or 'https://jorgecotera.github.io/redesign-b/gestion-asesoria-sena.html')

@app.get('/health')
def health(): return jsonify(ok=True,service='asesoria-sena')

@app.post('/solicitudes')
def create_request():
    f=request.form
    nombre=clean(f.get('nombre'),180); telefono=clean(f.get('telefono'),60)
    programa=clean(f.get('programa'),240); fecha=clean(f.get('fecha'),10)
    if not nombre or not telefono or not programa or not valid_date(fecha):
        return jsonify(error='Faltan datos obligatorios o la fecha no es válida.'),400
    if f.get('acepta') not in ('on','true','1','si','sí'):
        return jsonify(error='Debe aceptar las condiciones del servicio.'),400
    declared=clean(f.get('pago'),60).lower()
    pago_estado='pendiente_verificacion' if 'realic' in declared or 'presencial' in declared else 'pendiente'
    receipt=request.files.get('comprobante')
    saved=None
    ts=now()
    familiar=clean(f.get('familiar'),180); correo=clean(f.get('correo'),180)
    with conn() as c:
        cur=c.execute('''INSERT INTO solicitudes(nombre,familiar,telefono,correo,programa,fecha_atencion,documento_tipo,documento_numero,pago_declarado,pago_metodo,pago_referencia,pago_estado,estado,observaciones,consentimiento_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(
          nombre,familiar,telefono,correo,programa,fecha,
          clean(f.get('documento_tipo'),30),clean(f.get('documento_numero'),60),declared,
          clean(f.get('pago_metodo'),40),clean(f.get('referencia'),120),pago_estado,'solicitud_recibida',clean(f.get('observaciones'),1500),ts,ts,ts))
        rid=cur.lastrowid
        code=f"SOL-{datetime.now().strftime('%Y%m%d')}-{rid:04d}"
        c.execute('UPDATE solicitudes SET code=? WHERE id=?',(code,rid))
        if receipt and receipt.filename:
            receipt.stream.seek(0,2); size=receipt.stream.tell(); receipt.stream.seek(0)
            if size>MAX_UPLOAD: return jsonify(error='El comprobante supera el máximo de 5 MB.'),413
            ext=Path(secure_filename(receipt.filename)).suffix.lower()
            if ext not in ('.jpg','.jpeg','.png','.webp','.pdf'): return jsonify(error='Formato de comprobante no permitido.'),400
            saved=f'{code}{ext}'; receipt.save(UPLOAD_DIR/saved)
            c.execute('UPDATE solicitudes SET comprobante_path=? WHERE id=?',(saved,rid))
    try:
        notify_new_request(code,nombre,telefono,programa,fecha,familiar,correo)
    except Exception as e:
        app.logger.warning(f'No se pudieron enviar los avisos de la solicitud {code}: {e}')
    return jsonify(ok=True,code=code,status='pendiente_verificacion' if pago_estado!='pendiente' else 'pendiente'),201

@app.get('/admin/solicitudes')
def list_requests():
    admin_required(); fecha=clean(request.args.get('fecha'),10); estado=clean(request.args.get('estado'),40)
    sql='SELECT * FROM solicitudes WHERE 1=1'; args=[]
    if fecha: sql+=' AND fecha_atencion=?'; args.append(fecha)
    if estado: sql+=' AND pago_estado=?'; args.append(estado)
    # Prioridad: lo no atendido primero, luego lo mas proximo a atenderse.
    sql+=""" ORDER BY
      CASE estado WHEN 'solicitud_recibida' THEN 0 WHEN 'confirmado' THEN 1 WHEN 'atendido' THEN 2 ELSE 3 END,
      fecha_atencion ASC, created_at ASC"""
    with conn() as c: rows=[dict(r) for r in c.execute(sql,args)]
    for r in rows:
        r['has_comprobante']=bool(r.pop('comprobante_path',None))
        r['wa_link']=build_wa_link(r['nombre'],r['telefono'],r['code'],r['programa'])
    return jsonify(items=rows)

@app.get('/admin/solicitudes/<int:rid>/comprobante')
def get_receipt(rid):
    admin_required()
    with conn() as c:
        row=c.execute('SELECT code, comprobante_path FROM solicitudes WHERE id=?',(rid,)).fetchone()
    if not row: abort(404)
    stored=row['comprobante_path']
    if not stored: return jsonify(error='Esta solicitud no tiene comprobante.'),404
    path=(UPLOAD_DIR/stored).resolve()
    if path.parent!=UPLOAD_DIR.resolve() or not path.is_file(): abort(404)
    return send_file(path,as_attachment=False,download_name=stored)

@app.patch('/admin/solicitudes/<int:rid>')
def update_request(rid):
    admin_required(); data=request.get_json(silent=True) or {}; allowed={}
    if 'pago_estado' in data and data['pago_estado'] in ('pendiente','pendiente_verificacion','confirmado','rechazado'):
        allowed['pago_estado']=data['pago_estado']; allowed['pago_verificado_at']=now() if data['pago_estado']=='confirmado' else None
        if data['pago_estado']=='confirmado': allowed['estado']='confirmado'
    if 'estado' in data and data['estado'] in ('solicitud_recibida','confirmado','atendido','cancelado'):
        allowed['estado']=data['estado']
    if 'observaciones' in data: allowed['observaciones']=clean(data['observaciones'],1500)
    if not allowed: return jsonify(error='Sin cambios válidos.'),400
    allowed['updated_at']=now(); setsql=', '.join(f'{k}=?' for k in allowed)
    with conn() as c:
        cur=c.execute(f'UPDATE solicitudes SET {setsql} WHERE id=?',list(allowed.values())+[rid])
        if not cur.rowcount: abort(404)
    return jsonify(ok=True)

@app.get('/admin/resumen')
def summary():
    admin_required(); fecha=clean(request.args.get('fecha'),10)
    where=' WHERE fecha_atencion=?' if fecha else ''; args=[fecha] if fecha else []
    with conn() as c:
        total=c.execute('SELECT COUNT(*) FROM solicitudes'+where,args).fetchone()[0]
        conf=c.execute("SELECT COUNT(*) FROM solicitudes"+where+(" AND" if where else " WHERE")+" pago_estado='confirmado'",args).fetchone()[0]
        pending=c.execute("SELECT COUNT(*) FROM solicitudes"+where+(" AND" if where else " WHERE")+" pago_estado IN ('pendiente','pendiente_verificacion')",args).fetchone()[0]
        recibidas=c.execute("SELECT COUNT(*) FROM solicitudes"+where+(" AND" if where else " WHERE")+" estado='solicitud_recibida'",args).fetchone()[0]
        atendidas=c.execute("SELECT COUNT(*) FROM solicitudes"+where+(" AND" if where else " WHERE")+" estado='atendido'",args).fetchone()[0]
        canceladas=c.execute("SELECT COUNT(*) FROM solicitudes"+where+(" AND" if where else " WHERE")+" estado='cancelado'",args).fetchone()[0]
    return jsonify(total=total,confirmados=conf,pendientes=pending,recibidas=recibidas,atendidas=atendidas,canceladas=canceladas,valor_confirmado=conf*100000)

@app.post('/admin/push-subscribe')
def push_subscribe():
    admin_required(); data=request.get_json(silent=True) or {}
    endpoint=clean(data.get('endpoint'),500); keys=data.get('keys') or {}
    p256dh=clean(keys.get('p256dh'),400); auth=clean(keys.get('auth'),200)
    if not (endpoint and p256dh and auth): return jsonify(error='Suscripción incompleta.'),400
    with conn() as c:
        c.execute('INSERT OR REPLACE INTO push_subscriptions(endpoint,p256dh,auth,created_at) VALUES(?,?,?,?)',(endpoint,p256dh,auth,now()))
    return jsonify(ok=True),201

@app.post('/admin/push-unsubscribe')
def push_unsubscribe():
    admin_required(); data=request.get_json(silent=True) or {}
    endpoint=clean(data.get('endpoint'),500)
    if endpoint:
        with conn() as c: c.execute('DELETE FROM push_subscriptions WHERE endpoint=?',(endpoint,))
    return jsonify(ok=True)

MONTHS=['','Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']
DAYS=['Lunes','Martes','Miércoles','Jueves','Viernes','Sábado','Domingo']

def export_rows(fecha=None,all_rows=False):
    sql="SELECT * FROM solicitudes WHERE 1=1"; args=[]
    if fecha: sql+=' AND fecha_atencion=?'; args.append(fecha)
    if not all_rows: sql+=" AND pago_estado='confirmado'"
    sql+=' ORDER BY COALESCE(pago_verificado_at,created_at), created_at'
    with conn() as c: return [dict(r) for r in c.execute(sql,args)]

def build_excel(rows,fecha=None):
    wb=Workbook(); ws=wb.active
    if fecha and valid_date(fecha):
        d=datetime.strptime(fecha,'%Y-%m-%d'); ws.title=f'{d.day} {MONTHS[d.month]} - {DAYS[d.weekday()]}'[:31]
    else: ws.title='Solicitudes'
    headers=['ORDEN','SOLICITUD','NOMBRE','FAMILIAR','TELÉFONO','EMAIL','PAGO','ESTADO PAGO','FECHA PAGO','FECHA ATENCIÓN','DOC.','N° DE DOCUMENTO','PROGRAMA','ESTADO','OBSERVACIONES','REGISTRO']
    yellow=PatternFill('solid',fgColor='FFFF00'); blue=PatternFill('solid',fgColor='0070C0'); green=PatternFill('solid',fgColor='92D050'); lightblue=PatternFill('solid',fgColor='BDD7EE'); orange=PatternFill('solid',fgColor='F4B183'); gray=PatternFill('solid',fgColor='E7E6E6')
    thin=Side(style='thin',color='000000'); border=Border(left=thin,right=thin,top=thin,bottom=thin)
    for c,h in enumerate(headers,1):
        cell=ws.cell(1,c,h); cell.fill=yellow; cell.font=Font(bold=True); cell.alignment=Alignment(horizontal='center'); cell.border=border
    for i,r in enumerate(rows,1):
        vals=[i,r['code'],r['nombre'],r['familiar'],r['telefono'],r['correo'],r['pago_metodo'] or r['pago_declarado'],r['pago_estado'],r['pago_verificado_at'],r['fecha_atencion'],r['documento_tipo'],r['documento_numero'],r['programa'],r['estado'],r['observaciones'],r['created_at']]
        for c,v in enumerate(vals,1):
            cell=ws.cell(i+1,c,v); cell.border=border; cell.alignment=Alignment(vertical='top',wrap_text=c in (13,15))
            if c==1: cell.fill=blue; cell.font=Font(bold=True); cell.alignment=Alignment(horizontal='center')
            elif c==3: cell.fill=green
            elif c in (4,5,6): cell.fill=lightblue
            elif c in (7,8,9): cell.fill=yellow
            elif c in (10,11,12): cell.fill=lightblue
            elif c==13: cell.fill=orange
            elif c in (14,15,16): cell.fill=gray
    widths=[9,22,34,28,16,28,16,20,22,18,10,20,48,20,45,24]
    for i,w in enumerate(widths,1): ws.column_dimensions[get_column_letter(i)].width=w
    ws.freeze_panes='D2'; ws.auto_filter.ref=ws.dimensions
    return wb

@app.get('/admin/export.xlsx')
def export_excel():
    admin_required(); fecha=clean(request.args.get('fecha'),10); all_rows=request.args.get('all')=='1'
    rows=export_rows(fecha or None,all_rows)
    wb=build_excel(rows,fecha or None); bio=io.BytesIO(); wb.save(bio); bio.seek(0)
    if fecha and valid_date(fecha):
        d=datetime.strptime(fecha,'%Y-%m-%d'); filename=f'{d.day} de {MONTHS[d.month]} de {d.year}.xlsx'
    else: filename='Solicitudes SENA.xlsx'
    return send_file(bio,as_attachment=True,download_name=filename,mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
