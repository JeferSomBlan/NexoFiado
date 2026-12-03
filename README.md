# NexoFiado — demo web de Grupo 6 (2.0.2)

Código académico original sin cambios; `start.py` es un adaptador separado. Solo datos ficticios. No usar para producción.

1. Crear un repositorio GitHub independiente **privado** para NexoFiado y subir el contenido de esta carpeta a su raíz (no el EXE ni el ZIP de entrega académica).
2. En Render crear Web Service conectado a ese repositorio (o Blueprint con render.yaml). Plan free si está disponible. Runtime Python. Build: `pip install -r requirements.txt`. Start: `python start.py`. Health check: `/healthz`. No activar servicios de pago.
3. Configurar `NEXOFIADO_GROUP_KEY` como secreto aleatorio de 24 caracteres o más; no incluirlo en Git. El servidor no inicia sin esta variable. Compartir la clave solo con el grupo. Usar exclusivamente la URL HTTPS publicada por Render. Usuario de protección HTTP: `grupo6`.
4. Tras la protección, iniciar sesión con las cinco cuentas de demostración y contraseña Demo2026!.
5. Verificar `/healthz`, rechazo HTTP 401 sin clave, acceso de los cinco usuarios y los casos financieros. La cookie de sesión se configura Secure por defecto. No cambiar este valor en Render.

SQLite en /tmp: los cambios sobreviven mientras el mismo proceso/almacenamiento esté disponible, pero pueden perderse con reinicios o redeploys. Al faltar la base se restaura demo.db. Para exposición breve esto permite recuperar el escenario inicial, no es almacenamiento persistente garantizado. No es un servicio compartido de producción. Los integrantes deben coordinar cambios; no duplicar las operaciones ya cargadas. Desactivar/eliminar el servicio al finalizar si ya no se necesita.

La instancia inicial incluye dos compras de Panadería, primera pagada, segunda pendiente, y tres cuotas de Luna Spa pendientes. Para demostrar nuevos registros desde cero utilizar una copia local de práctica; para demostrar un pago pendiente del caso A utilizar la copia local Mora. El cierre automático está deshabilitado en este adaptador para controlar los casos históricos; los cierres manuales siguen operativos.

Validación: 33 unitarias originales PASS; prueba HTTP local del adaptador: /healthz, 401 sin clave, cinco sesiones y comprobación de importes PASS. No se ha desplegado en Render ni comprobado HTTPS remoto. La prueba local de HTTP utilizó temporalmente NEXOFIADO_SECURE_COOKIE=0, que no debe utilizarse en la nube.
