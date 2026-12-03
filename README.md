# NexoFiado · 2.1.0-web

Demostracion academica de credito comercial multitienda del Grupo 6.
URL: https://nexofiado-grupo06-demo.onrender.com

## Ejecutar

Requiere Python 3.14; el servidor usa solo la biblioteca estandar.
En PowerShell, configure NEXOFIADO_HOME en una carpeta nueva y escribible, NEXOFIADO_SECURE_COOKIE=0 para localhost y PORT=10000. Ejecute `python start.py` y abra http://localhost:10000. En Render use NEXOFIADO_SECURE_COOKIE=1; no hace falta HTTP Basic ni NEXOFIADO_GROUP_KEY.

## Consultar una fecha

Ingrese dia/mes/anio, por ejemplo 03/11/2026, o use el calendario y pulse Consultar mora. El resultado confirma la fecha aplicada. Si cambia el campo sin consultar, la interfaz indica que los resultados aun corresponden a la fecha anterior. La consulta considera compras y pagos por fecha efectiva; no modifica registros ni el reloj. Las compras anteriores al cierre de ciclo pueden figurar en historial sin tener una obligacion consolidada todavia. No reconstruye la fecha tecnica en que cada registro fue digitado; usa las fechas economicas del caso.

Carlos Rivas: cliente2@nexofiado.test / Demo2026!. Al 03/11/2026: limite 1000, utilizado 394.25, disponible 605.75; cuota 139.38, siete dias comerciales, mora 1.28, total 140.66. Antes del 15/09/2026 no aparece esa compra. Maria Lopez: cliente1@nexofiado.test. Los administradores son admin, panaderia y spa @nexofiado.test; misma clave ficticia.

## Compras, cierres y pagos

Productos y clientes deben estar activos y pertenecer a la tienda. Una compra tiene vista previa y confirmacion. El credito se calcula sobre precio contado; las cuotas usan gracia total y metodo frances. Una compra de pago unico requiere Generar cierres vencidos con una fecha posterior a su corte. La demo web mantiene el cierre automatico apagado para controlar fechas historicas. Para cambiar la fecha de un pago, use Actualizar liquidacion antes de Confirmar pago integro. No se admiten pagos parciales, prepagos ni reversiones en el alcance academico.

Las condiciones de un cliente nuevo entran en vigencia al registrarlo; elija una compra posterior. Las condiciones nuevas no reescriben ventas historicas. La plantilla web ya contiene los casos de 2026; no repetirlos sobre ella. Para un ensayo desde cero use una copia independiente de Practica del respaldo original.

## Pruebas reproducibles

Desde la raiz: `python -m unittest discover -s tests -v` (30 pruebas propias).
Para navegador: `pip install -r requirements-dev.txt`, `python -m playwright install chromium`, `python tests/browser_audit.py`. Se crean bases temporales de Consulta y Practica desde demo.db; no se toca la base habitual. Usa puertos locales 11000 y 11001. Resultados: test-results/, o carpeta definida por NEXOFIADO_TEST_OUTPUT.
`python tests/browser_audit.py --remote` comprueba la URL publica y no registra operaciones financieras; inicia y cierra sesiones de las cuentas ficticias. La suite original de 33 pruebas no estaba incluida, y no se presenta como ejecutada.

## Despliegue y limites

Render Free, Python, Virginia. Build: pip install -r requirements.txt; Start: python start.py; Health: /healthz; escucha 0.0.0.0 y PORT. Repositorio privado. Ver render.yaml.
SQLite es efimero: se restaura demo.db cuando falta la base; reinicios, despliegues o suspension pueden perder cambios. No hay disco de pago, ni garantias de permanencia o disponibilidad de produccion. Solo datos ficticios; los accesos academicos son conocidos y el formulario es publico por solicitud del usuario.
finance.py y schema.sql conservan los bytes academicos originales. app.py tiene correcciones funcionales y de UX justificadas en CHANGELOG.md. Los ZIP y binarios originales se conservan sin reemplazarlos.
