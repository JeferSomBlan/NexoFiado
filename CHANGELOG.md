# NexoFiado · 2.1.0-web · NF-UX-002

La consulta de mora ahora reconstruye el estado económico a la fecha elegida. Una consulta anterior a la compra ya no muestra esa compra ni su capital. Un pago posterior no se presenta como pagado antes de su fecha efectiva. Consultar no escribe en la base.

- Fechas de entrada explícitas en día/mes/año, con calendario y resultado aplicado en texto. Aviso cuando el valor escrito aún no se ha consultado.
- Días de mora visibles, explicación de mora cero, accesos a fechas del caso, tarjetas de obligaciones en móvil y formularios agrupados.
- Flujo de recalcular el pago antes de confirmarlo cuando cambia la fecha.
- Redirección después de guardar para evitar repetir operaciones al refrescar. Mensajes accesibles y recuperación de datos no secretos en formularios con errores.
- Rutas separadas por permisos, respuestas 403/404, validación de cuerpos y cantidades; cierre de sesión borra la cookie.
- Montos separados por moneda. finance.py y schema.sql conservan los bytes académicos originales.
- 30 pruebas unitarias/de integración de datos propias y recorridos de navegador reproducibles. La suite histórica original no fue suministrada.

El servicio sigue en Render Free: SQLite es efímero y se restaura desde la plantilla al reiniciar. Es una demostración académica pública con datos y credenciales ficticios; no un servicio de producción con almacenamiento permanente.
