import pathlib,subprocess,os,shutil,time,json,re,sys,sqlite3,base64,tempfile
import requests
from datetime import date
from playwright.sync_api import sync_playwright

R=pathlib.Path(__file__).resolve().parent.parent
REPO=R/'work/repo' if (R/'work/repo').exists() else R
O=pathlib.Path(os.environ.get('NEXOFIADO_TEST_OUTPUT', str(R/'outputs/NF-UX-002_AUDITORIA/evidencias' if (R/'work/repo').exists() else R/'test-results')))
O.mkdir(parents=True,exist_ok=True)
TEMP=tempfile.TemporaryDirectory(prefix='nexofiado-browser-')
remote='--remote' in sys.argv
URL='https://nexofiado-grupo06-demo.onrender.com' if remote else 'http://127.0.0.1:11000'
PRACTICE='http://127.0.0.1:11001'
results=[];errors=[];procs=[]
def test(name,fn):
 try:
  fn();results.append(dict(check=name,status='PASS'))
 except Exception as exc:
  results.append(dict(check=name,status='FAIL',detail=str(exc)[:1700]))
def contains(p,*values):
 txt=p.locator('body').inner_text()
 for v in values:assert v in txt,v
 assert not p.get_by_role('alert').count(),p.get_by_role('alert').all_text_contents()
def login(browser,user,url=URL,js=True):
 c=browser.new_context(locale='es-PE',java_script_enabled=js,viewport=dict(width=1440,height=1000))
 p=c.new_page();p.on('pageerror',lambda e:errors.append(str(e)));p.on('requestfailed',lambda r:errors.append(r.url+' '+str(r.failure)) if r.failure!='net::ERR_ABORTED' else None)
 p.goto(url);p.locator('input[name=email]').fill(user+'@nexofiado.test');p.locator('input[name=password]').fill('Demo2026!');p.get_by_role('button',name='Ingresar al sistema').click()
 assert p.url.endswith(('/cuenta','/tiendas','/inicio')),p.url
 return c,p
def query(p,d):
 p.locator('#query-date').fill(date.fromisoformat(d).strftime('%d/%m/%Y'))
 p.get_by_role('button',name='Consultar mora',exact=True).click()
 p.wait_for_url('**fecha='+d)

if not remote:
 for port,scenario in [(11000,'consulta'),(11001,'practica')]:
  data=pathlib.Path(TEMP.name)/scenario;data.mkdir(parents=True,exist_ok=True)
  shutil.copy2(REPO/'demo.db',data/'nexofiado.db')
  if scenario=='practica':
   with sqlite3.connect(data/'nexofiado.db') as db:
    for table in ['AplicacionPago','Pago','ObligacionCobro','ItemEstadoCuenta','EstadoCuenta','Cuota','DetalleVenta','VentaCredito','Auditoria']:db.execute('DELETE FROM '+table)
   db.close()
  env=os.environ.copy();env.update(PORT=str(port),NEXOFIADO_HOME=str(data),NEXOFIADO_SECURE_COOKIE='0')
  log=open(O/('servidor-'+scenario+'.log'),'w')
  procs.append(subprocess.Popen([sys.executable,'start.py'],cwd=REPO,env=env,stdout=log,stderr=log))
 time.sleep(1)
try:
 with sync_playwright() as pw:
  b=pw.chromium.launch(headless=True)
  def historical():
   c,p=login(b,'cliente2')
   query(p,'2026-09-01');contains(p,'PEN 0.00','PEN 1,000.00','No hay obligaciones generadas','01/09/2026')
   assert p.locator('table').filter(has_text='Cuota #1').count()==0
   assert '394.25' not in p.locator('body').inner_text()
   query(p,'2026-10-25');contains(p,'PEN 394.25','Sin mora:','0.00','25/10/2026')
   query(p,'2026-11-03');contains(p,'PEN 394.25','PEN 605.75','1.28','140.66','Vencido (7d)','03/11/2026')
   assert p.locator('#query-date').input_value()=='03/11/2026'
   p.locator('#query-calendar').fill('2026-11-04');assert p.locator('#query-date').input_value()=='04/11/2026'
   p.locator('#query-date').fill('04/11/2026');assert 'Fecha modificada' in p.locator('#date-hint').inner_text()
   assert '03/11/2026' in p.locator('.result-note').inner_text()
   p.get_by_role('button',name='Consultar mora',exact=True).click();contains(p,'04/11/2026','Vencido (8d)')
   query(p,'2026-11-03');p.screenshot(path=str(O/('remoto_consulta.png' if remote else 'local_consulta.png')),full_page=True)
   p.set_viewport_size(dict(width=390,height=844))
   assert p.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Overflow horizontal de pagina'
   assert p.locator('#query-date').is_visible();p.screenshot(path=str(O/('remoto_movil.png' if remote else 'local_movil.png')),full_page=True)
   c.close()
  test('Consulta historica, fecha aplicada, mora cero y atraso; escritorio/movil',historical)
  def old_payment():
   c,p=login(b,'cliente1');query(p,'2026-09-30')
   row=p.get_by_role('row').filter(has_text='26/09/2026').first
   assert 'Pagado' not in row.inner_text();assert 'posterior a esta consulta' in row.inner_text()
   query(p,'2026-10-01');contains(p,'Pagado','121.79');c.close()
  test('Pago del 01/10 no aparece pagado el 30/09',old_payment)
  def nojs():
   c,p=login(b,'cliente2',js=False);query(p,'2026-11-03');contains(p,'1.28','140.66');c.close()
  test('Login y consulta con JavaScript deshabilitado',nojs)
  for user,path in [('admin','tiendas'),('panaderia','inicio'),('spa','inicio'),('cliente1','cuenta'),('cliente2','cuenta')]:
   def role(user=user,path=path):
    c,p=login(b,user)
    if remote:assert all(cookie['secure'] for cookie in c.cookies() if cookie['name']=='nf')
    for route in (['tiendas','auditoria','ayuda'] if user=='admin' else ['inicio','catalogo','clientes','venta','deudas','auditoria','ayuda'] if user in ['panaderia','spa'] else ['cuenta','ayuda']):
     res=p.goto(URL+'/'+route);assert res.status==200,(route,res.status)
    if user.startswith('cliente'):
     assert p.goto(URL+'/tiendas').status==403
     assert p.goto(URL+'/auditoria').status==403
    if user=='panaderia':assert p.goto(URL+'/catalogo?edit=3').status==400
    assert p.goto(URL+'/no-existe').status==404
    p.goto(URL+'/'+path);p.get_by_role('button',name='Cerrar sesión').click()
    assert not any(cookie['name']=='nf' for cookie in c.cookies())
    c.close()
   test('Perfil '+user+': navegacion, permisos, logout',role)
  def invalid_date():
   c,p=login(b,'cliente2');r=p.goto(URL+'/cuenta?fecha=2026-02-30');assert r.status==400
   assert 'Fecha de consulta inválida' in p.get_by_role('alert').inner_text()
   assert p.locator('#query-date').count()==1
   query(p,'2026-11-03');contains(p,'140.66');c.close()
  test('Fecha invalida recuperable sin bloquear formulario',invalid_date)
  if not remote:
   def admin_crud():
    c,p=login(b,'admin',PRACTICE)
    form=p.locator('form[action="/tienda"]')
    for k,v in dict(nombre='Bodega UX QA',giro='Bodega',direccion='Direccion ficticia',telefono='000000000',email='ux-admin@nexofiado.test',password='Demo2026!').items():form.locator('[name='+k+']').fill(v)
    form.get_by_role('button',name='Crear tienda y administrador').click();contains(p,'Bodega UX QA')
    assert p.url.endswith('/tiendas');p.reload();assert p.get_by_role('row').filter(has_text='Bodega UX QA').count()==2
    row=p.get_by_role('row').filter(has_text='Bodega UX QA').first;row.get_by_role('link',name='Editar',exact=True).click()
    p.locator('form[action="/tienda"] input[name=direccion]').fill('Nueva direccion ficticia');p.get_by_role('button',name='Actualizar tienda').click();contains(p,'Nueva direccion ficticia')
    row=p.get_by_role('row').filter(has_text='Bodega UX QA').first;row.get_by_role('button',name='Desactivar',exact=True).click()
    assert 'Inactiva' in p.get_by_role('row').filter(has_text='Bodega UX QA').first.inner_text()
    p.reload();assert 'Inactiva' in p.get_by_role('row').filter(has_text='Bodega UX QA').first.inner_text()
    p.get_by_role('row').filter(has_text='Bodega UX QA').first.get_by_role('button',name='Reactivar',exact=True).click()
    p.get_by_role('row').filter(has_text='ux-admin@nexofiado.test').get_by_role('button',name='Desactivar',exact=True).click()
    p.get_by_role('row').filter(has_text='ux-admin@nexofiado.test').get_by_role('button',name='Reactivar',exact=True).click()
    c.close()
   test('Administracion alta/edicion/estado tiendas y usuarios; refrescar no duplica ni alterna',admin_crud)
   def forms():
    c,p=login(b,'panaderia',PRACTICE);p.goto(PRACTICE+'/catalogo')
    f=p.locator('form[action="/producto"]')
    for k,v in dict(descripcion='Producto UX',unidad='unidad',marca='QA',proveedor='QA',contado='12.50',lista='13.50').items():f.locator('[name='+k+']').fill(v)
    png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l2cAAAAASUVORK5CYII=')
    f.locator('input[type=file]').set_input_files(dict(name='qa.png',mimeType='image/png',buffer=png))
    f.get_by_role('button',name='Registrar ítem').click();contains(p,'Producto UX')
    row=p.get_by_role('row').filter(has_text='Producto UX');row.get_by_role('link',name='Editar',exact=True).click()
    p.locator('form[action="/producto"] input[name=contado]').fill('14.50');p.get_by_role('button',name='Guardar cambios').click();contains(p,'14.50')
    p.get_by_role('row').filter(has_text='Producto UX').get_by_role('button',name='Desactivar',exact=True).click()
    p.get_by_role('row').filter(has_text='Producto UX').get_by_role('button',name='Reactivar',exact=True).click()
    p.goto(PRACTICE+'/clientes');f=p.locator('form[action="/cliente"]')
    for k,v in dict(nombre='Cliente UX',documento='UX00001',email='cliente-ux@nexofiado.test',password='Demo2026!').items():f.locator('[name='+k+']').fill(v)
    f.get_by_role('button',name='Crear cliente y cuenta').click();contains(p,'Cliente UX')
    row=p.get_by_role('row').filter(has_text='Cliente UX');row.get_by_role('link',name='Editar condiciones').click()
    p.locator('form[action="/cliente"] input[name=limite]').fill('1200');p.get_by_role('button',name='Guardar condiciones').click();contains(p,'1,200.00')
    p.get_by_role('row').filter(has_text='Cliente UX').get_by_role('button',name='Desactivar',exact=True).click()
    p.get_by_role('row').filter(has_text='Cliente UX').get_by_role('button',name='Reactivar',exact=True).click()
    # Server-side error bypasses HTML validation and must preserve non-secret fields.
    p.goto(PRACTICE+'/catalogo');csrf=p.locator('input[name=csrf]').first.get_attribute('value')
    r=c.request.post(PRACTICE+'/producto',form=dict(csrf=csrf,tipo='PRODUCTO',descripcion='Conservar este nombre',unidad='caja',contado='-1',lista='20',moneda='PEN',modalidad='AMBAS'))
    assert r.status==400 and 'value="Conservar este nombre"' in r.text()
    assert 'precios al contado' in r.text()
    c.close()
   test('Catalogo con imagen y cliente: alta/edicion/estado; errores conservan campos',forms)
   def sales():
    c,p=login(b,'panaderia',PRACTICE)
    def sale(product,dt,mode,client):
     p.goto(PRACTICE+'/venta');p.locator('select[name=cliente]').select_option(client)
     p.locator('input[name=fecha]').fill(dt);p.locator('select[name=modalidad]').select_option(mode)
     p.locator('select[name=producto]').first.select_option(product)
     p.get_by_role('button',name='Calcular y revisar vista previa').click();contains(p,'Revisar compra antes de confirmar')
     p.get_by_role('button',name='Confirmar y registrar compra').click();contains(p,'registrada correctamente')
    sale('1','2026-09-15T10:00','FIN_DE_MES','1');sale('2','2026-09-22T10:00','FIN_DE_MES','1')
    p.locator('form[action="/cierre"] input[name=fecha]').fill('2026-09-20T18:00');p.get_by_role('button',name='Generar cierres vencidos').click()
    query(p,'2026-10-01');contains(p,'121.79','0.70','1.09')
    p.get_by_role('link',name='Registrar pago',exact=True).click();contains(p,'Registrar pago íntegro')
    assert p.locator('form[action="/pago"] input[name=fecha]').get_attribute('readonly') is not None
    qform=p.locator('form').filter(has=p.get_by_role('button',name='Actualizar liquidación'))
    qform.locator('input[name=fecha]').fill('2026-10-02');qform.get_by_role('button',name='Actualizar liquidación').click()
    assert p.locator('form[action="/pago"] input[name=importe]').input_value()!='121.79'
    p.locator('form').filter(has=p.get_by_role('button',name='Actualizar liquidación')).locator('input[name=fecha]').fill('2026-10-01')
    p.get_by_role('button',name='Actualizar liquidación').click();assert p.locator('form[action="/pago"] input[name=importe]').input_value()=='121.79'
    p.get_by_role('button',name='Confirmar pago íntegro').click();contains(p,'Pagado');p.reload();contains(p,'Pagado')
    p.locator('form[action="/cierre"] input[name=fecha]').fill('2026-10-20T18:00');p.get_by_role('button',name='Generar cierres vencidos').click();contains(p,'82.27')
    c.close();c,p=login(b,'spa',PRACTICE);sale('3','2026-09-15T10:00','MESES','2');contains(p,'139.38','4.25')
    p.locator('summary').filter(has_text='¿Cómo se calculó?').click();contains(p,'127.55','266.70','131.38','135.32');c.close()
   test('Casos A y B completos: compras/cierre/pago/recalculo/frances y anti duplicados',sales)
   def security():
    s=requests.Session();s.post(PRACTICE+'/login',data=dict(email='panaderia@nexofiado.test',password='Demo2026!'))
    txt=s.get(PRACTICE+'/inicio').text;csrf=re.search(r'name="csrf" value="([^"]+)"',txt).group(1)
    assert s.post(PRACTICE+'/cambiar',data=dict(csrf=csrf,tienda='2')).status_code==400
    assert s.post(PRACTICE+'/producto',data=dict(csrf='incorrecto',descripcion='NO GUARDAR')).status_code==400
    s=requests.Session();s.post(PRACTICE+'/login',data=dict(email='cliente2@nexofiado.test',password='Demo2026!'))
    txt=s.get(PRACTICE+'/cuenta').text;csrf=re.search(r'name="csrf" value="([^"]+)"',txt).group(1)
    assert s.post(PRACTICE+'/tienda',data=dict(csrf=csrf,nombre='NO CREAR')).status_code==403
   test('CSRF, escritura cliente y cambio no autorizado de tienda rechazados',security)
  b.close()
finally:
 for p in procs:p.terminate();p.wait()
results.append(dict(check='Sin errores JavaScript ni solicitudes fallidas',status='PASS' if not errors else 'FAIL',detail=errors))
(O/('navegador_remoto.json' if remote else 'navegador_local.json')).write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(results,ensure_ascii=True,indent=2))
sys.exit(1 if any(x['status']=='FAIL' for x in results) else 0)
