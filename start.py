"""Adaptador web de demostracion en Render. No altera app.py."""
import os, pathlib, shutil
from http.server import ThreadingHTTPServer
base = pathlib.Path(os.environ.get('NEXOFIADO_HOME', '/tmp/nexofiado-demo'))
base.mkdir(parents=True, exist_ok=True)
if not (base/'nexofiado.db').exists():
    shutil.copy2(pathlib.Path(__file__).with_name('demo.db'), base/'nexofiado.db')
os.environ['NEXOFIADO_HOME'] = str(base)
os.environ['NEXOFIADO_AUTO_CLOSE'] = '0'
import app
app.init()
class WebDemo(app.Handler):
    def do_GET(self):
        if self.path == '/healthz':
            self.send_response(200); self.send_header('Content-Length','2'); self.end_headers(); self.wfile.write(b'OK'); return
        super().do_GET()
    def send(self, body, status=200, cookie=None):
        body = body.replace('Cierre automático activo cada 30 segundos mientras el servidor corre. Puede simular fechas para pruebas académicas.', 'Demo web: cierre automático deshabilitado. Use Generar cierres vencidos con la fecha histórica de referencia.')
        if cookie and os.environ.get('NEXOFIADO_SECURE_COOKIE','1')=='1': cookie += '; Secure'
        super().send(body, status, cookie)
port=int(os.environ.get('PORT','10000'))
print(f'NexoFiado demo web :{port}', flush=True)
ThreadingHTTPServer(('0.0.0.0', port),WebDemo).serve_forever()
