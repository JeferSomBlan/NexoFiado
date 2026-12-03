"""Adaptador separado para demo privada en Render. No altera app.py."""
import os, pathlib, shutil, base64, hmac
from http.server import ThreadingHTTPServer
key = os.environ.get('NEXOFIADO_GROUP_KEY', '')
if len(key) < 24:
    raise SystemExit('Configure NEXOFIADO_GROUP_KEY (24 caracteres aleatorios o mas).')
base = pathlib.Path(os.environ.get('NEXOFIADO_HOME', '/tmp/nexofiado-demo'))
base.mkdir(parents=True, exist_ok=True)
if not (base/'nexofiado.db').exists():
    shutil.copy2(pathlib.Path(__file__).with_name('demo.db'), base/'nexofiado.db')
os.environ['NEXOFIADO_HOME'] = str(base)
import app
app.init()
expected = 'Basic ' + base64.b64encode(('grupo6:'+key).encode()).decode()
class Protected(app.Handler):
    def authorized(self):
        if hmac.compare_digest(self.headers.get('Authorization','').encode(), expected.encode()):
            return True
        self.send_response(401)
        self.send_header('WWW-Authenticate','Basic realm="NexoFiado Grupo 6"')
        self.send_header('Content-Length','0')
        self.end_headers()
        return False
    def do_GET(self):
        if self.path == '/healthz':
            self.send_response(200); self.send_header('Content-Length','2'); self.end_headers(); self.wfile.write(b'OK'); return
        if self.authorized(): super().do_GET()
    def do_POST(self):
        if self.authorized(): super().do_POST()
    def send(self, body, status=200, cookie=None):
        body = body.replace('Cierre automático activo cada 30 segundos mientras el servidor corre. Puede simular fechas para pruebas académicas.', 'Demo web: cierre automático deshabilitado. Use Generar cierres vencidos con la fecha histórica de referencia.')
        if cookie and os.environ.get('NEXOFIADO_SECURE_COOKIE','1')=='1': cookie += '; Secure'
        super().send(body, status, cookie)
port=int(os.environ.get('PORT','10000'))
print(f'NexoFiado demo protegida :{port}', flush=True)
ThreadingHTTPServer(('0.0.0.0', port),Protected).serve_forever()
