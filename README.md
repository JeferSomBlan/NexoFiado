# NexoFiado — demo web Grupo 6 (2.0.2-academica)

URL: https://nexofiado-grupo06-demo.onrender.com

Acceso publico al formulario de inicio de sesion, sin HTTP Basic, por solicitud posterior del usuario. El repositorio sigue privado. Cuentas ficticias internas: admin, panaderia, spa, cliente1 y cliente2 @nexofiado.test; clave interna Demo2026!.

Render: Python, Free, Virginia. Build: pip install -r requirements.txt. Start: python start.py. Health: /healthz. Escucha 0.0.0.0 y PORT. NEXOFIADO_SECURE_COOKIE=1. NEXOFIADO_GROUP_KEY ya no se utiliza ni es necesaria.

app.py, finance.py y schema.sql conservan los bytes originales. El adaptador start.py mantiene las cookies Secure y el cierre automatico deshabilitado. No usar datos reales.

El escenario Consulta se restaura desde demo.db cuando falta la base SQLite. En Render Free los cambios se pierden al reiniciar, redesplegar o suspenderse la instancia. Para registros en vivo, usar las copias locales Practica o Mora. No duplicar los casos existentes.

Validacion inicial de esta sesion: cinco cuentas por navegador local/remoto, casos financieros, HTTP Basic original, operaciones remotas QA y reinicio. La revision posterior elimina solo HTTP Basic y se verifica sin credenciales externas. La suite original de 33 unitarias no fue suministrada; sus registros historicos no son pruebas nuevas.
