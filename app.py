import os, sys, sqlite3, json, secrets, hashlib, hmac, html, webbrowser, threading, zipfile, base64, socket
from pathlib import Path
from datetime import datetime, date, time, timezone, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit, urlencode
from contextvars import ContextVar
from reporting import snapshot, client_exposure, query_day
from http.cookies import SimpleCookie
from email.parser import BytesParser
from email.policy import default as email_default_policy
from finance import *

BASE = Path(os.environ.get('NEXOFIADO_HOME', str(Path.home() / '.nexofiado')))
BASE.mkdir(parents=True, exist_ok=True)
DB = BASE / 'nexofiado.db'
SESS = {}
HOST = '127.0.0.1'
PORT = int(os.environ.get('NEXOFIADO_PORT', '8765'))
PORT_EXPLICIT = 'NEXOFIADO_PORT' in os.environ
MAX_IMAGE_BYTES = 512_000  # 500 KB max por imagen de producto
FORM_VALUES = ContextVar('form_values', default=None)

# Lima tiene UTC-05:00 sin horario de verano en el escenario académico.
LIMA = timezone(timedelta(hours=-5))
now = lambda: datetime.now(LIMA).replace(tzinfo=None, microsecond=0)


def resource(name):
    if getattr(sys, 'frozen', False):
        return (Path(sys._MEIPASS) / name).read_text(encoding='utf8')
    p = Path(__file__).parent / name
    if p.exists():
        return p.read_text(encoding='utf8')
    with zipfile.ZipFile(sys.argv[0]) as z:
        return z.read(name).decode('utf8')


class Connection(sqlite3.Connection):
    def __exit__(self, *a):
        try:
            return super().__exit__(*a)
        finally:
            self.close()


def conn():
    c = sqlite3.connect(DB, timeout=15, factory=Connection)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c


def pw(s):
    if len(s) < 8:
        raise ValueError('La contraseña debe tener al menos 8 caracteres.')
    salt = secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', s.encode(), bytes.fromhex(salt), 300000).hex()


def check(s, p):
    salt, v = p.split(':')
    return hmac.compare_digest(v, hashlib.pbkdf2_hmac('sha256', s.encode(), bytes.fromhex(salt), 300000).hex())


def add(c, table, **v):
    return c.execute(
        f'INSERT INTO {table} ({",".join(v)}) VALUES ({",".join("?" for _ in v)})',
        tuple(v.values())
    ).lastrowid


def one(c, sql, args=()):
    r = c.execute(sql, args).fetchone()
    if r is None:
        raise ValueError('Registro no disponible o no autorizado.')
    return r


def audit(c, u, t, a, e, d=''):
    add(c, 'Auditoria', usuario=u, tienda=t, fecha=now().isoformat(), accion=a, entidad=e, detalle=str(d))


def user(c, email, password, role='NINGUNO'):
    em = email.strip().lower()
    if '@' not in em or '.' not in em.split('@')[-1]:
        raise ValueError('Ingrese un correo electrónico válido.')
    return add(c, 'Usuario', email=em, password_hash=pw(password), rol_global=role)


def validate_image_bytes(raw_bytes):
    if not raw_bytes:
        return ''
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise ValueError('La imagen supera el tamaño máximo permitido (500 KB).')
    if raw_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
        mime = 'image/png'
    elif raw_bytes.startswith(b'\xff\xd8\xff'):
        mime = 'image/jpeg'
    elif len(raw_bytes) >= 12 and raw_bytes[:4] == b'RIFF' and raw_bytes[8:12] == b'WEBP':
        mime = 'image/webp'
    else:
        raise ValueError('Formato de imagen no permitido. Use un archivo PNG, JPEG o WebP válido.')
    b64 = base64.b64encode(raw_bytes).decode('ascii')
    return f'data:{mime};base64,{b64}'


def validate_image_data_uri(uri):
    uri = (uri or '').strip()
    if not uri:
        return ''
    allowed = ('data:image/png;base64,', 'data:image/jpeg;base64,', 'data:image/webp;base64,')
    if not uri.startswith(allowed):
        raise ValueError('Imagen: cargue un archivo PNG/JPEG/WebP o ingrese un data URI válido.')
    try:
        header, payload = uri.split(',', 1)
        raw = base64.b64decode(payload, validate=True)
    except Exception:
        raise ValueError('La imagen data URI contiene codificación base64 inválida.')
    return validate_image_bytes(raw)


def parse_request_body(content_type, raw_bytes):
    """Analiza formularios application/x-www-form-urlencoded y multipart/form-data sin dependencias externas."""
    fields = {}
    multi = {}
    files = {}
    ct = (content_type or '').lower()
    if ct.startswith('multipart/form-data'):
        msg = BytesParser(policy=email_default_policy).parsebytes(
            f'Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n'.encode('utf8') + raw_bytes
        )
        if not msg.is_multipart():
            raise ValueError('Solicitud multipart inválida.')
        for part in msg.iter_parts():
            cd = part.get('Content-Disposition', '')
            if not cd:
                continue
            name = part.get_param('name', header='content-disposition')
            if not name:
                continue
            filename = part.get_param('filename', header='content-disposition')
            payload = part.get_payload(decode=True) or b''
            if filename is not None:
                files[name] = (filename, payload)
            else:
                val = payload.decode('utf8', errors='replace')
                multi.setdefault(name, []).append(val)
                if name not in fields:
                    fields[name] = val
    else:
        raw = parse_qs(raw_bytes.decode('utf8'), keep_blank_values=True)
        for k, v in raw.items():
            multi[k] = v
            fields[k] = v[0]
    fields['productos'] = multi.get('producto', [])
    fields['cantidades'] = multi.get('cantidad', [])
    return fields, files


def seed(c):
    if c.execute('SELECT 1 FROM Usuario').fetchone():
        return
    user(c, 'admin@nexofiado.test', 'Demo2026!', 'ADMIN_GENERAL')
    for nombre, giro, email, client, doc, price, comp, ct, cp, cc, mora in [
        ('Panadería Santa Rosa', 'Panadería', 'panaderia', 'María López', '00000001', 120, '2.5', 'EFECTIVA', 30, 0, '3.5'),
        ('Luna Spa', 'Servicios de estética', 'spa', 'Carlos Rivas', '00000002', 390, '36', 'NOMINAL', 360, 30, '4'),
    ]:
        t = add(c, 'Tienda', nombre=nombre, giro=giro, direccion='Dirección ficticia de demostración', telefono='999-000-00' + str(1 if email == 'panaderia' else 2))
        u = user(c, email + '@nexofiado.test', 'Demo2026!')
        add(c, 'UsuarioTienda', usuario=u, tienda=t, rol='ADMIN_NEGOCIO')
        v = user(c, 'cliente' + str(t) + '@nexofiado.test', 'Demo2026!')
        add(c, 'UsuarioTienda', usuario=v, tienda=t, rol='CONSULTA')
        cl = add(c, 'Cliente', tienda=t, usuario=v, nombre=client, documento=doc, direccion='Zona de influencia local', telefono='999-100-00' + str(t))
        add(
            c, 'CondicionCreditoCliente', cliente=cl, moneda='PEN', limite=100000, max_meses=12,
            corte=20, hora='18:00', pago=26, comp=comp, comp_tipo=ct, comp_periodo=cp, comp_cap=cc,
            mora=mora, mora_tipo='EFECTIVA', mora_periodo=30, mora_cap=0, desde='2026-01-01T00:00:00'
        )
        add(
            c, 'ProductoServicio', tienda=t, tipo='SERVICIO' if t == 2 else 'PRODUCTO',
            descripcion='Paquete de servicios' if t == 2 else 'Canasta de productos',
            unidad='unidad', marca='NexoDemo', proveedor='Local', moneda='PEN',
            contado=price * 100, lista=price * 100, modalidad='AMBAS'
        )
        if t == 1:
            add(
                c, 'ProductoServicio', tienda=t, tipo='PRODUCTO',
                descripcion='Compra adicional', unidad='unidad', marca='NexoDemo', proveedor='Local',
                moneda='PEN', contado=8000, lista=8000, modalidad='AMBAS'
            )


def init():
    with conn() as c:
        c.executescript(resource('schema.sql'))
        seed(c)


def condition(c, cl, when):
    row = c.execute(
        'SELECT * FROM CondicionCreditoCliente WHERE cliente=? AND desde<=? ORDER BY desde DESC,id DESC LIMIT 1',
        (cl, when)
    ).fetchone()
    if row is None:
        raise ValueError('No hay condiciones de crédito vigentes para esa fecha. Revise la fecha de compra o la vigencia del cliente.')
    return row


def rate(s, p, d):
    return effective(s[p], s[p + '_tipo'], s[p + '_periodo'], s[p + '_cap'], d)


def exposure(c, cl, currency):
    # Compras pago único no cerradas + capital de obligaciones impagas (sin duplicar).
    a = c.execute(
        "SELECT COALESCE(SUM(capital),0) FROM VentaCredito v WHERE cliente=? AND moneda=? AND modalidad='FIN_DE_MES' "
        "AND NOT EXISTS(SELECT 1 FROM ItemEstadoCuenta i WHERE i.venta=v.id)",
        (cl, currency)
    ).fetchone()[0]
    b = c.execute(
        'SELECT COALESCE(SUM(capital),0) FROM ObligacionCobro WHERE cliente=? AND moneda=? AND pagado=0',
        (cl, currency)
    ).fetchone()[0]
    return a + b


def calc_sale(c, t, f):
    cl = int(f['cliente'])
    when = datetime.fromisoformat(f['fecha']).isoformat(timespec='seconds')
    mode = f['modalidad']
    n = int(f.get('meses') or 1)
    one(c, 'SELECT id FROM Tienda WHERE id=? AND activo=1', (t,))
    one(c, 'SELECT id FROM Cliente WHERE id=? AND tienda=? AND activo=1', (cl, t))
    s = dict(condition(c, cl, when))
    items = []
    if len(f.get('productos', [])) != len(f.get('cantidades', [])):
        raise ValueError('Cada producto debe tener una cantidad.')
    for p, q in zip(f.get('productos', []), f.get('cantidades', [])):
        if not p:
            continue
        q = dec(q)
        row = dict(one(c, 'SELECT * FROM ProductoServicio WHERE id=? AND tienda=? AND activo=1', (int(p), t)))
        if q <= 0 or q != q.quantize(D('.001')) or row['moneda'] != s['moneda'] or row['modalidad'] not in (mode, 'AMBAS'):
            raise ValueError('Ítem incompatible, moneda, cantidad o modalidad inválida.')
        items.append((row, str(q), cents(D(row['contado']) / 100 * q)))
    if any(subtotal <= 0 for _, _, subtotal in items):
        raise ValueError('El importe de cada ítem debe ser al menos 0.01. Aumente su cantidad.')
    if not items or mode not in ('FIN_DE_MES', 'MESES'):
        raise ValueError('Seleccione al menos un ítem y una modalidad válida.')
    cap = sum(i[2] for i in items)
    when_dt = datetime.fromisoformat(when)
    cut, due = cycle(when, s['corte'], s['hora'], s['pago'])
    # Política NF-009 (vigencia diferida determinista del ciclo original):
    # Para modalidad FIN_DE_MES, la asignación de ciclo se determina respecto a la frontera de
    # corte original del ciclo ya inaugurado, independientemente de si close_cycles() ya se ejecutó.
    # - Si when < corte_original del ciclo inaugurado: pertenece a ese ciclo con su corte, pago y mora originales
    #   (la nueva tasa compensatoria sí aplica a esta nueva compra sin alterar ventas previas).
    # - Si when >= corte_original del ciclo inaugurado: pasa obligatoriamente al ciclo siguiente con las
    #   nuevas condiciones (evitando que un cambio de hora/día de corte vuelva a meter compras posteriores
    #   al corte original dentro del ciclo ya vencido o cerrado).
    if mode == 'FIN_DE_MES':
        prev_sale = c.execute(
            "SELECT ciclo, vencimiento, snapshot FROM VentaCredito "
            "WHERE cliente=? AND moneda=? AND modalidad='FIN_DE_MES' AND fecha<=? "
            "ORDER BY ciclo DESC, id DESC LIMIT 1",
            (cl, s['moneda'], when)
        ).fetchone()
        if prev_sale:
            orig_snap = json.loads(prev_sale['snapshot'])
            orig_cut_date = date.fromisoformat(prev_sale['ciclo'])
            orig_cut_dt = datetime.combine(orig_cut_date, time.fromisoformat(orig_snap['hora']))
            if when_dt < orig_cut_dt:
                cut = orig_cut_date
                due = date.fromisoformat(prev_sale['vencimiento'])
                for k in ('corte', 'hora', 'pago', 'mora', 'mora_tipo', 'mora_periodo', 'mora_cap'):
                    s[k] = orig_snap[k]
                s['ciclo_heredado'] = True
            elif (cut.year, cut.month) <= (orig_cut_date.year, orig_cut_date.month):
                next_cut = month(date(orig_cut_date.year, orig_cut_date.month, 1), 1, s['corte'])
                next_due = month(next_cut, 0, s['pago'])
                if next_due < next_cut or int(s['pago']) < int(s['corte']):
                    next_due = month(next_cut, 1, s['pago'])
                cut, due = next_cut, next_due
    d = days(when_dt.date(), due)
    eq_rate = rate(s, 'comp', d)
    i = interest(cap, eq_rate)
    tem_rate = rate(s, 'comp', 30)
    rows = []
    if mode == 'MESES':
        if not 1 <= n <= s['max_meses']:
            raise ValueError(f'El plazo ({n} meses) supera el máximo autorizado ({s["max_meses"]} meses).')
        rows = schedule(cap + i, tem_rate, n, due, s['pago'])
    used = exposure(c, cl, s['moneda'])
    inc = cap + i if rows else cap
    if used + inc > s['limite']:
        raise ValueError(
            f'Compra excede el crédito disponible. Disponible: {s["moneda"]} {sol(max(0, s["limite"] - used))}; '
            f'requerido: {s["moneda"]} {sol(inc)}.'
        )
    if c.execute(
        'SELECT 1 FROM EstadoCuenta WHERE cliente=? AND ciclo=? AND moneda=?',
        (cl, cut.isoformat(), s['moneda'])
    ).fetchone():
        raise ValueError('El ciclo ya fue cerrado; no admite nuevas compras históricas.')
    return dict(
        cl=cl, when=when, mode=mode, s=s, items=items, cap=cap,
        cut=cut.isoformat(), due=due.isoformat(), d=d, i=i,
        eq_rate=eq_rate, tem_rate=tem_rate, rows=rows, used=used
    )


def save_sale(c, t, u, f):
    r = calc_sale(c, t, f)
    s = r['s']
    snap = json.dumps(s)
    vid = add(
        c, 'VentaCredito', tienda=t, cliente=r['cl'], condicion=s['id'], fecha=r['when'],
        modalidad=r['mode'], ciclo=r['cut'], vencimiento=r['due'], moneda=s['moneda'],
        capital=r['cap'], gracia=r['i'] if r['rows'] else 0, interes=0 if r['rows'] else r['i'],
        snapshot=snap, token=f['token']
    )
    for p, q, subtotal in r['items']:
        add(
            c, 'DetalleVenta', venta=vid, producto=p['id'], descripcion=p['descripcion'],
            cantidad=q, contado=p['contado'], lista=p['lista'], subtotal=subtotal
        )
    for row in r['rows']:
        k = add(
            c, 'Cuota', venta=vid, n=row['n'], vencimiento=row['due'],
            saldo_inicial=row['opening'], interes=row['interest'],
            capital=row['principal'], total=row['total'], saldo_final=row['closing']
        )
        add(
            c, 'ObligacionCobro', tienda=t, cliente=r['cl'], cuota=k,
            vencimiento=row['due'], moneda=s['moneda'],
            capital=row['principal'], interes=row['interest'], snapshot=snap
        )
    audit(c, u, t, 'VENTA', 'VentaCredito', f'Compra #{vid} ({r["mode"]}) {s["moneda"]} {sol(r["cap"])}')
    return vid


def close_cycles(c, t, u, asof, errors_out=None):
    # La hora de corte debe haber transcurrido; una obligación consolidada por cliente/ciclo/moneda.
    # Cada grupo se ejecuta en un SAVEPOINT independiente para que un error aislado de un cliente
    # nunca bloquee el cierre de otros clientes ni de otras tiendas. Todo error individual queda
    # registrado en Auditoria (accion='CIERRE_ERROR') y opcionalmente devuelto en errors_out.
    dt = datetime.fromisoformat(asof)
    sales = c.execute(
        "SELECT v.* FROM VentaCredito v WHERE tienda=? AND modalidad='FIN_DE_MES' "
        "AND NOT EXISTS(SELECT 1 FROM ItemEstadoCuenta i WHERE i.venta=v.id) ORDER BY fecha,id",
        (t,)
    ).fetchall()
    groups = {}
    for v in sales:
        s = json.loads(v['snapshot'])
        cut = datetime.combine(date.fromisoformat(v['ciclo']), time.fromisoformat(s['hora']))
        if cut <= dt:
            groups.setdefault((v['cliente'], v['ciclo'], v['moneda']), []).append(v)
    closed = 0
    errors = []
    for idx, ((cl, cy, cur), vs) in enumerate(groups.items()):
        sp = f'sp_close_{idx}'
        c.execute(f'SAVEPOINT {sp}')
        try:
            if len({v['vencimiento'] for v in vs}) != 1:
                raise ValueError(f'Cliente #{cl} ciclo {cy}: vencimientos distintos; requiere revisión.')
            snaps = [json.loads(v['snapshot']) for v in vs]
            keys = ['mora', 'mora_tipo', 'mora_periodo', 'mora_cap']
            if any(tuple(s[k] for k in keys) != tuple(snaps[0][k] for k in keys) for s in snaps):
                raise ValueError(f'Cliente #{cl} ciclo {cy}: tasas moratorias incompatibles; requiere revisión.')
            e = add(c, 'EstadoCuenta', tienda=t, cliente=cl, ciclo=cy, vencimiento=vs[0]['vencimiento'], moneda=cur)
            for v in vs:
                add(c, 'ItemEstadoCuenta', estado=e, venta=v['id'])
            add(
                c, 'ObligacionCobro', tienda=t, cliente=cl, estado=e,
                vencimiento=vs[0]['vencimiento'], moneda=cur,
                capital=sum(v['capital'] for v in vs),
                interes=sum(v['interes'] for v in vs),
                snapshot=vs[0]['snapshot']
            )
            audit(c, u, t, 'CIERRE', 'EstadoCuenta', f'EstadoCuenta #{e} ciclo {cy} ({len(vs)} compra(s))')
            c.execute(f'RELEASE SAVEPOINT {sp}')
            closed += 1
        except (ValueError, sqlite3.Error) as err:
            c.execute(f'ROLLBACK TO SAVEPOINT {sp}')
            c.execute(f'RELEASE SAVEPOINT {sp}')
            msg_err = str(err)
            errors.append(msg_err)
            audit(c, u, t, 'CIERRE_ERROR', 'EstadoCuenta', msg_err)
    if errors_out is not None:
        errors_out.extend(errors)
    if errors and closed == 0:
        raise ValueError('; '.join(errors))
    return closed


def liquidation(o, day):
    d = days(date.fromisoformat(o['vencimiento']), day) if day >= date.fromisoformat(o['vencimiento']) else 0
    base = o['capital'] + o['interes']
    return d, interest(base, rate(json.loads(o['snapshot']), 'mora', d))


def pay(c, t, u, f):
    o = one(c, 'SELECT * FROM ObligacionCobro WHERE id=? AND tienda=? AND pagado=0', (int(f['id']), t))
    day = date.fromisoformat(f['fecha'])
    if day < date.fromisoformat(o['vencimiento']):
        raise ValueError('Prepago anticipado no habilitado en esta versión académica; pague en o después del vencimiento.')
    d, m = liquidation(o, day)
    total = o['capital'] + o['interes'] + m
    if cents(f['importe']) != total:
        raise ValueError('Pago íntegro requerido (no se admiten pagos parciales): ' + o['moneda'] + ' ' + sol(total))
    p = add(c, 'Pago', obligacion=o['id'], usuario=u, fecha=day.isoformat(), total=total)
    # Orden de imputación obligatorio (Anexo A): 1. Mora -> 2. Interés compensatorio -> 3. Capital
    for k, v in [('MORA', m), ('COMPENSATORIO', o['interes']), ('CAPITAL', o['capital'])]:
        add(c, 'AplicacionPago', pago=p, concepto=k, importe=v)
    c.execute('UPDATE ObligacionCobro SET pagado=1 WHERE id=?', (o['id'],))
    audit(c, u, t, 'PAGO', 'Pago', f'Pago #{p} Obligación #{o["id"]} {o["moneda"]} {sol(total)} (mora {sol(m)})')
    return p


E = lambda x: html.escape(str(x if x is not None else ''), quote=True)


def display_date(value):
    text = str(value)
    parsed = date.fromisoformat(text[:10])
    return parsed.strftime('%d/%m/%Y') + (' ' + text[11:16] if 'T' in text else '')


def long_date(day):
    months = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre')
    return f'{day.day} de {months[day.month - 1]} de {day.year}'


def money_totals(values):
    return '<br>'.join(E(cur) + ' ' + sol(amount) for cur, amount in sorted(values.items())) or 'PEN 0.00'


def restored_value(name, default):
    values = FORM_VALUES.get()
    if not values:
        return default
    repeated = {'producto': 'productos', 'cantidad': 'cantidades'}
    if name in repeated:
        counts = values.setdefault('_restore_counts', {})
        idx = counts.get(name, 0)
        counts[name] = idx + 1
        items = values.get(repeated[name], [])
        return items[idx] if idx < len(items) else default
    return values.get(name, default)


def fmt(c, v):
    return E(c) + ' ' + sol(v)


def badge(text, kind='info'):
    return f'<span class="badge badge-{E(kind)}">{E(text)}</span>'


def field(n, label, value='', typ='text', help='', required=True, extra=''):
    restored = FORM_VALUES.get()
    if restored and typ not in ('password', 'file', 'hidden'):
        value = restored_value(n, value)
    autocomplete = '' if 'autocomplete=' in extra else ' autocomplete="username"' if typ == 'email' else ' autocomplete="new-password"' if typ == 'password' else ''
    h = help or 'Complete este campo según las reglas de operación.'
    return (
        f'<label>{E(label)}'
        f'<input name="{n}" type="{typ}" value="{E(value)}" {"required" if required else ""} {extra}{autocomplete}>'
        f'<small>{E(h)}</small></label>'
    )


def select(n, label, opts, value='', help='Seleccione una opción de la lista.'):
    restored = FORM_VALUES.get()
    if restored:
        value = restored_value(n, value)
    return (
        f'<label>{E(label)}<select name="{n}">'
        + ''.join(
            f'<option value="{E(k)}" {"selected" if str(k) == str(value) else ""}>{E(v)}</option>'
            for k, v in opts
        )
        + f'</select><small>{E(help)}</small></label>'
    )


def table(headers, rows):
    return (
        '<div class="table" tabindex="0" role="region" aria-label="Tabla de ' + E(' · '.join(headers[:2])) + '"><table><thead><tr>'
        + ''.join('<th scope="col">' + E(h) + '</th>' for h in headers)
        + '</tr></thead><tbody>'
        + (''.join('<tr>' + ''.join('<td>' + str(v) + '</td>' for v in r) + '</tr>' for r in rows)
           or f'<tr><td colspan="{len(headers)}" class="empty">No hay registros para mostrar.</td></tr>')
        + '</tbody></table></div>'
    )


def form(action, body, button='Guardar', hidden='', enctype='', cls=''):
    enc = f' enctype="{E(enctype)}"' if enctype else ''
    c_attr = f' class="{E(cls)}"' if cls else ''
    return (
        f'<form method="post" action="/{action}"{enc}{c_attr} data-operation="{E(action)}">'
        f'<input type="hidden" name="csrf" value="__CSRF__">{hidden}'
        f'<div class="fields">{body}</div>'
        f'<button type="submit">{E(button)}</button></form>'
    )


def hidden(n, v):
    return f'<input type="hidden" name="{n}" value="{E(v)}">'


def panel(title, body, subtitle=''):
    sub = f'<p class="panel-sub">{E(subtitle)}</p>' if subtitle else ''
    return f'<section><div class="panel-head"><h2>{E(title)}</h2>{sub}</div>{body}</section>'


def toggle(action, id, active):
    cls = 'btn-secondary' if active else 'btn-accent'
    label = 'Desactivar' if active else 'Reactivar'
    return (
        f'<form method="post" action="/{action}" class="inline-form">'
        f'<input type="hidden" name="csrf" value="__CSRF__">'
        f'{hidden("id", id)}<button type="submit" class="{cls}">{label}</button></form>'
    )


def svg_bars_chart(title, items):
    """Genera un gráfico SVG limpio con barras horizontales a partir de datos reales."""
    if not items:
        return f'<div class="chart-box"><h3>{E(title)}</h3><p class="muted">Sin datos registrados todavía.</p></div>'
    max_val = max((v for _, v, _ in items), default=1) or 1
    row_h = 34
    h = 20 + len(items) * row_h
    bars = []
    for idx, (lbl, val, color) in enumerate(items):
        y = 10 + idx * row_h
        w = max(4, int((val / max_val) * 260)) if val > 0 else 2
        bars.append(
            f'<text x="0" y="{y + 16}" fill="#102942" font-size="12" font-weight="600">{E(lbl[:24])}</text>'
            f'<rect x="155" y="{y + 4}" width="260" height="16" rx="8" fill="#e6f1f3"/>'
            f'<rect x="155" y="{y + 4}" width="{w}" height="16" rx="8" fill="{E(color)}"/>'
            f'<text x="425" y="{y + 16}" fill="#09283c" font-size="12" font-weight="700">{E(str(val))}</text>'
        )
    return (
        f'<div class="chart-box"><h3>{E(title)}</h3>'
        f'<svg viewBox="0 0 510 {h}" width="100%" height="{h}" role="img" aria-label="{E(title)}">'
        + ''.join(bars) + '</svg></div>'
    )


CSS = '''
:root{
  --navy:#09283c; --navy-2:#103954; --teal:#087e76; --teal-hover:#06645d;
  --mint:#55d4b5; --bg:#f2f7f8; --card:#ffffff; --line:#d8e5e9;
  --text:#102942; --muted:#526a7a; --ok-bg:#dcf5ea; --ok-fg:#0b6b4b;
  --warn-bg:#fef3dc; --warn-fg:#8a5600; --err-bg:#fde6e5; --err-fg:#96241d;
  --info-bg:#e2f2f5; --info-fg:#0a5468;
}
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--text)}
header{background:linear-gradient(120deg,var(--navy),var(--navy-2));color:#fff;padding:16px 5%;display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;border-bottom:3px solid var(--mint)}
.brand{font-size:26px;font-weight:800;letter-spacing:-0.6px;display:flex;align-items:center;gap:8px}
.brand b{color:var(--mint)}
.brand-pill{font-size:11px;font-weight:700;background:#ffffff1a;color:#dff7f0;padding:3px 9px;border-radius:999px;letter-spacing:0.3px}
.user-meta{font-size:13px;color:#d6ebe8;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
nav{background:#fff;display:flex;align-items:center;gap:6px;padding:10px 5%;flex-wrap:wrap;border-bottom:1px solid var(--line);box-shadow:0 2px 6px #09283c08}
a{color:var(--teal);text-decoration:none;font-weight:600}
a:hover{text-decoration:underline}
nav a{padding:8px 13px;border-radius:8px;color:var(--text);text-decoration:none;font-size:14px;transition:background .15s}
nav a:hover{background:#e3f4f0;color:var(--navy);text-decoration:none}
nav a.active{background:var(--navy);color:#fff}
nav .logout-form{margin-left:auto}
nav .logout-form .fields{display:none}
nav .logout-form button{margin:0;padding:7px 13px;background:#eef4f6;color:var(--navy);font-size:13px}
nav .logout-form button:hover{background:#dce9ed}
main{max-width:1280px;margin:24px auto;padding:0 20px}
h1{font-size:28px;margin:6px 0 14px;color:var(--navy);letter-spacing:-0.4px}
h2{font-size:19px;margin:0;color:var(--navy)}
h3{font-size:15px;margin:0 0 10px;color:var(--navy)}
p{line-height:1.55;margin:8px 0}
.panel-head{margin-bottom:14px}
.panel-sub{color:var(--muted);font-size:13px;margin:4px 0 0}
section{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:22px;margin:18px 0;box-shadow:0 4px 14px #09283c0a}
.fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}
label{font-weight:600;font-size:13.5px;display:flex;flex-direction:column;gap:5px;color:var(--navy)}
small{font-weight:400;color:var(--muted);font-size:12px;line-height:1.35}
input,select{padding:10px 11px;border:1px solid #b8cdd4;border-radius:8px;background:#fff;color:var(--text);width:100%;font:inherit;font-size:14px}
input:focus,select:focus{outline:2px solid #55d4b580;border-color:var(--teal)}
button{border:0;border-radius:8px;background:var(--teal);color:#fff;font:inherit;font-size:14px;font-weight:600;padding:10px 16px;cursor:pointer;margin-top:14px;transition:background .15s}
button:hover{background:var(--teal-hover)}
.btn-secondary{background:#e7eff2;color:var(--navy)}
.btn-secondary:hover{background:#d4e2e7}
.btn-accent{background:#0b6b4b;color:#fff}
.inline-form{display:inline-block;margin-left:6px}
.inline-form button{margin:0;padding:5px 10px;font-size:12px}
.table{overflow-x:auto;border:1px solid #e3edf0;border-radius:10px}
table{border-collapse:collapse;width:100%;font-size:13.5px}
td,th{padding:11px 10px;text-align:left;border-bottom:1px solid #e3edf0;vertical-align:top}
th{background:#eaf4f5;font-weight:700;color:var(--navy);white-space:nowrap}
tr:last-child td{border-bottom:0}
tr:hover td{background:#f8fbfc}
.empty{text-align:center;color:var(--muted);padding:18px}
.notice{background:var(--ok-bg);color:var(--ok-fg);border:1px solid #b3e6d0;padding:12px 15px;border-radius:10px;font-weight:600}
.error{background:var(--err-bg);color:var(--err-fg);border:1px solid #f4c1be;padding:12px 15px;border-radius:10px;font-weight:600}
.hero{padding:24px;border-radius:16px;background:linear-gradient(120deg,var(--navy) 0%,var(--teal) 100%);color:#fff;display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;margin-bottom:18px}
.hero h2{color:#fff;font-size:22px;margin-bottom:4px}
.hero p{color:#dcf4ef;margin:0}
.hero-actions{display:flex;gap:10px;flex-wrap:wrap}
.hero-btn{background:#fff;color:var(--navy);padding:9px 15px;border-radius:8px;font-weight:700;font-size:13.5px;text-decoration:none}
.hero-btn:hover{background:#e5f7f2;text-decoration:none}
.hero-btn.ghost{background:#ffffff1f;color:#fff;border:1px solid #ffffff40}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin:16px 0}
.metric{background:#fff;border:1px solid var(--line);border-left:4px solid var(--teal);padding:16px;border-radius:12px;box-shadow:0 2px 8px #09283c06}
.metric.warn{border-left-color:#d9822b}
.metric.danger{border-left-color:#c93b32}
.metric.navy{border-left-color:var(--navy)}
.metric span{font-size:12.5px;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.3px}
.metric strong{display:block;font-size:24px;margin-top:6px;color:var(--navy)}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.chart-box{background:#f8fbfc;border:1px solid #e1ecef;border-radius:12px;padding:16px}
.badge{display:inline-block;padding:3px 9px;border-radius:999px;font-size:11.5px;font-weight:700;white-space:nowrap}
.badge-ok{background:var(--ok-bg);color:var(--ok-fg)}
.badge-warn{background:var(--warn-bg);color:var(--warn-fg)}
.badge-err{background:var(--err-bg);color:var(--err-fg)}
.badge-info{background:var(--info-bg);color:var(--info-fg)}
.badge-muted{background:#edf1f3;color:#526a7a}
details{margin:6px 0;padding:10px 12px;background:#f2f8f9;border:1px solid #dce9ec;border-radius:8px}
summary{cursor:pointer;font-weight:650;color:var(--navy);font-size:13px}
.formula-box{background:#f4faf9;border:1px solid #cbe7e2;border-radius:10px;padding:14px;margin:12px 0;font-size:13.5px}
.formula-box code{background:#e2f3f0;padding:2px 6px;border-radius:4px;font-family:Consolas,monospace;color:var(--navy)}
.login{max-width:520px;margin:34px auto}
.img{width:60px;height:46px;object-fit:contain;border-radius:6px;border:1px solid #dce6e9;background:#fff;padding:2px}
.muted{color:var(--muted);font-size:13px}
footer{margin:28px 0 18px;padding-top:14px;border-top:1px solid var(--line);color:var(--muted);font-size:12.5px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px}
.store-bar{display:flex;align-items:flex-end;gap:10px;background:#fff;border:1px solid var(--line);padding:12px 16px;border-radius:12px;margin-bottom:14px}
.store-bar .fields{flex:1}
.store-bar button{margin-top:0}
@media(max-width:680px){
  header{padding:14px 14px}
  nav{padding:8px 10px}
  main{padding:0 10px;margin:14px auto}
  section{padding:15px}
  h1{font-size:22px}
  .hero{padding:16px}
  nav .logout-form{margin-left:0}
}
'''


def friendly_db_error(e):
    msg = str(e)
    if 'Usuario.email' in msg:
        return 'Ya existe una cuenta registrada con ese correo electrónico.'
    if 'Cliente.tienda, Cliente.documento' in msg:
        return 'Ya existe un cliente registrado en esta tienda con ese número de documento.'
    if 'VentaCredito.token' in msg:
        return 'Esta compra ya fue registrada anteriormente (prevención de duplicado).'
    if 'Pago.obligacion' in msg:
        return 'Esta obligación ya fue pagada anteriormente (prevención de pago duplicado).'
    if 'EstadoCuenta.cliente' in msg:
        return 'El estado de cuenta para ese cliente y ciclo ya fue generado.'
    if 'FOREIGN KEY' in msg:
        return 'El registro relacionado ya no está disponible. Actualice la página y revise su selección.'
    if 'CHECK constraint' in msg or 'NOT NULL' in msg:
        return 'Revise los campos obligatorios y los valores permitidos antes de guardar.'
    return 'No se pudo completar la operación con los datos proporcionados. Revise el formulario e inténtelo de nuevo.'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def session(self):
        cookie = SimpleCookie(self.headers.get('Cookie', ''))
        key = cookie['nf'].value if 'nf' in cookie else ''
        s = SESS.get(key)
        if s and s['expires'] > datetime.now().timestamp():
            return key, s
        return '', None

    def send(self, body, status=200, cookie=None):
        data = body.encode('utf8')
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; form-action 'self'; base-uri 'none'; object-src 'none'"
        )
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(data)

    def page(self, title, body, s=None, msg='', err=False, cookie=None, active='', status=200):
        role = s['role'] if s else ''
        nav = (
            [('tiendas', 'Tiendas y cuentas'), ('auditoria', 'Auditoría')]
            if role == 'ADMIN_GENERAL'
            else [
                ('inicio', 'Panel'),
                ('catalogo', 'Productos y servicios'),
                ('clientes', 'Clientes'),
                ('venta', 'Nueva compra'),
                ('deudas', 'Deudas y pagos'),
                ('auditoria', 'Auditoría'),
            ]
            if role == 'ADMIN_NEGOCIO'
            else [('cuenta', 'Mi cuenta')]
            if s
            else []
        )
        menu = ''.join(
            f'<a href="/{p}" class="{"active" if active == p else ""}">{l}</a>'
            for p, l in nav
        )
        if s:
            menu += f'<a href="/ayuda" class="{"active" if active == "ayuda" else ""}">Ayuda</a>'
            menu += form('logout', '', 'Cerrar sesión', cls='logout-form')
        banner = f'<p class="{"error" if err else "notice"}" role="{"alert" if err else "status"}">{E(msg)}</p>' if msg else ''
        meta = (
            f'{badge(role.replace("_", " "), "info")} <span>{E(s.get("nombre", ""))}</span>'
            if s
            else '<span>Crédito comercial multitienda · UPC 2026-20</span>'
        )
        result = (
            f'<!doctype html><html lang="es"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{E(title)} | NexoFiado</title><style>{CSS}</style><link rel="stylesheet" href="/assets/ui.css"><script src="/assets/ui.js" defer></script></head><body>'
            f'<a class="skip-link" href="#contenido">Ir al contenido</a>'
            f'<header><span class="brand"><span>Nexo<b>Fiado</b></span><span class="brand-pill">Académica · 2.1</span></span>'
            f'<div class="user-meta">{meta}</div></header>'
            f'<nav aria-label="Navegación principal">{menu}</nav>'
            f'<main id="contenido"><h1>{E(title)}</h1>{banner}{body}'
            f'<footer><span>NexoFiado · Curso 1ASI0642 (SI642) Finanzas e Ingeniería Económica · UPC Grupo 6</span>'
            f'<span>Demostración académica · Datos ficticios</span></footer></main></body></html>'
        )
        self.send(result.replace('__CSRF__', s['csrf'] if s else ''), status=status, cookie=cookie)

    def redirect(self, target, cookie=None):
        self.send_response(303)
        self.send_header('Location', target)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', '0')
        if cookie:
            if os.environ.get('NEXOFIADO_SECURE_COOKIE', '0') == '1':
                cookie += '; Secure'
            self.send_header('Set-Cookie', cookie)
        self.end_headers()

    def login(self, msg='', err=False, email=''):
        self.page(
            'Acceso al sistema',
            '<div class="login"><section><div class="panel-head"><h2>Inicia sesión en NexoFiado</h2>'
            '<p class="panel-sub">Gestión de cuenta corriente y crédito comercial para pequeños establecimientos.</p></div>'
            + form(
                'login',
                field('email', 'Correo electrónico', email, typ='email', help='Ingrese su correo de administrador general, tienda o cliente.')
                + field('password', 'Contraseña', typ='password', help='Contraseña de al menos 8 caracteres.', extra='autocomplete="current-password"'),
                'Ingresar al sistema'
            )
            + '<details><summary>Credenciales ficticias de demostración</summary>'
            '<p><strong>Contraseña inicial:</strong> <code>Demo2026!</code></p>'
            '<p>• <code>admin@nexofiado.test</code> — Administrador general<br>'
            '• <code>panaderia@nexofiado.test</code> — Panadería Santa Rosa (Caso A)<br>'
            '• <code>spa@nexofiado.test</code> — Luna Spa (Caso B)<br>'
            '• <code>cliente1@nexofiado.test</code> — María López (Cliente Panadería)<br>'
            '• <code>cliente2@nexofiado.test</code> — Carlos Rivas (Cliente Luna Spa)</p>'
            '</details></section></div>',
            msg=msg, err=err
        )

    def get_user(self, c, s):
        one(c, 'SELECT id FROM Usuario WHERE id=? AND activo=1', (s['u'],))
        if s['role'] != 'ADMIN_GENERAL':
            one(c, 'SELECT 1 FROM UsuarioTienda WHERE usuario=? AND tienda=? AND rol=?', (s['u'], s['tienda'], s['role']))

    def do_GET(self):
        path = urlsplit(self.path).path.strip('/') or 'inicio'
        if path in ('assets/ui.js', 'assets/ui.css'):
            name = path.split('/')[-1]
            data = resource(name).encode('utf8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript; charset=utf-8' if name.endswith('.js') else 'text/css; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(data)
            return
        if path == 'favicon.ico':
            self.send_response(204); self.end_headers(); return
        key, s = self.session()
        if not s:
            return self.login()
        query = parse_qs(urlsplit(self.path).query)
        if path in ('inicio', 'cuenta', 'deudas') and query.get('fecha'):
            try:
                normalized = query_day(query['fecha'][0], now().date()).isoformat()
                if query['fecha'][0] != normalized:
                    query['fecha'] = [normalized]
                    return self.redirect('/' + path + '?' + urlencode(query, doseq=True))
            except ValueError:
                pass  # show() renders a recoverable validation message.
        try:
            with conn() as c:
                self.get_user(c, s)
                self.show(c, s, path, query, s.pop('flash', ''))
        except (ValueError, KeyError, ArithmeticError, sqlite3.Error) as e:
            self.page('Operación no disponible', '<p>Revise la información o regrese a la sección correspondiente desde el menú.</p>', s, friendly_db_error(e), True, status=400)

    def do_POST(self):
        path = urlsplit(self.path).path.strip('/')
        key, s = self.session()
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 <= size <= 2_500_000:
                raise ValueError('La solicitud supera el límite máximo permitido (2.5 MB).')
            raw_bytes = self.rfile.read(size)
            f, files = parse_request_body(self.headers.get('Content-Type', ''), raw_bytes)

            if path == 'login':
                with conn() as c:
                    u = one(c, 'SELECT * FROM Usuario WHERE email=? AND activo=1', (f.get('email', '').lower().strip(),))
                    if not check(f.get('password', ''), u['password_hash']):
                        raise ValueError('Credenciales incorrectas')
                    memberships = c.execute(
                        'SELECT ut.*,t.nombre FROM UsuarioTienda ut JOIN Tienda t ON t.id=ut.tienda WHERE usuario=?',
                        (u['id'],)
                    ).fetchall()
                    r = memberships[0] if memberships else None
                    if u['rol_global'] != 'ADMIN_GENERAL' and not r:
                        raise ValueError('Cuenta sin tienda asignada')
                    token = secrets.token_urlsafe(32)
                    if key:
                        SESS.pop(key, None)
                    for old_key, old_session in list(SESS.items()):
                        if old_session['expires'] <= datetime.now().timestamp():
                            SESS.pop(old_key, None)
                    s = dict(
                        u=u['id'],
                        role='ADMIN_GENERAL' if u['rol_global'] == 'ADMIN_GENERAL' else r['rol'],
                        tienda=None if u['rol_global'] == 'ADMIN_GENERAL' else r['tienda'],
                        nombre=u['email'] if not r else r['nombre'],
                        csrf=secrets.token_urlsafe(24),
                        expires=datetime.now().timestamp() + 28800,
                    )
                    SESS[token] = s
                    audit(c, u['id'], s['tienda'], 'LOGIN', 'Usuario', u['email'])
                return self.redirect('/tiendas' if s['role'] == 'ADMIN_GENERAL' else '/cuenta' if s['role'] == 'CONSULTA' else '/inicio', cookie='nf=' + token + '; Path=/; HttpOnly; SameSite=Strict')

            if not s or not hmac.compare_digest(f.get('csrf', ''), s['csrf']):
                raise ValueError('Sesión expirada o solicitud CSRF inválida.')
            if path == 'logout':
                SESS.pop(key, None)
                return self.redirect('/', cookie='nf=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict')

            t = s['tienda']
            u = s['u']
            role = s['role']
            msg = 'Operación registrada correctamente.'

            with conn() as c:
                self.get_user(c, s)
                c.execute('BEGIN IMMEDIATE')
                if path == 'cambiar':
                    one(c, 'SELECT 1 FROM UsuarioTienda WHERE usuario=? AND tienda=? AND rol=?', (u, int(f['tienda']), role))
                    s['tienda'] = int(f['tienda'])
                    s['nombre'] = one(c, 'SELECT nombre FROM Tienda WHERE id=?', (s['tienda'],))[0]
                    s.pop('draft', None)
                    target = 'inicio'
                elif role == 'ADMIN_GENERAL' and path in ('tienda', 'tienda_estado', 'usuario_estado', 'usuario_tienda'):
                    if path == 'tienda_estado':
                        tid = int(f['id'])
                        one(c, 'SELECT id FROM Tienda WHERE id=?', (tid,))
                        c.execute('UPDATE Tienda SET activo=1-activo WHERE id=?', (tid,))
                        audit(c, u, tid, 'ESTADO', 'Tienda', f'Cambio de estado tienda #{tid}')
                    elif path == 'usuario_estado':
                        uid = int(f['id'])
                        if uid == u:
                            raise ValueError('No puede desactivar su propia cuenta de administrador general.')
                        one(c, 'SELECT id FROM Usuario WHERE id=?', (uid,))
                        c.execute('UPDATE Usuario SET activo=1-activo WHERE id=?', (uid,))
                        audit(c, u, None, 'ESTADO', 'Usuario', f'Cambio de estado usuario #{uid}')
                    elif path == 'usuario_tienda':
                        tid = int(f['tienda'])
                        one(c, 'SELECT id FROM Tienda WHERE id=?', (tid,))
                        uid = user(c, f['email'], f['password'])
                        add(c, 'UsuarioTienda', usuario=uid, tienda=tid, rol='ADMIN_NEGOCIO')
                        audit(c, u, tid, 'CREAR_ADMIN', 'UsuarioTienda', f'Usuario #{uid} asignado a tienda #{tid}')
                    else:
                        vals = {k: f.get(k, '').strip() for k in ('nombre', 'giro', 'direccion', 'telefono')}
                        if not vals['nombre'] or not vals['giro']:
                            raise ValueError('El nombre comercial y el giro son obligatorios.')
                        if f.get('id'):
                            tid = int(f['id'])
                            one(c, 'SELECT id FROM Tienda WHERE id=?', (tid,))
                            c.execute(
                                'UPDATE Tienda SET nombre=?,giro=?,direccion=?,telefono=? WHERE id=?',
                                (*vals.values(), tid)
                            )
                        else:
                            tid = add(c, 'Tienda', **vals)
                            uid = user(c, f['email'], f['password'])
                            add(c, 'UsuarioTienda', usuario=uid, tienda=tid, rol='ADMIN_NEGOCIO')
                        audit(c, u, tid, 'GUARDAR', 'Tienda', vals['nombre'])
                    target = 'tiendas'
                elif role == 'ADMIN_NEGOCIO':
                    if path in ('producto', 'producto_estado', 'cliente', 'cliente_estado', 'venta', 'confirmar') and not one(c, 'SELECT activo FROM Tienda WHERE id=?', (t,))[0]:
                        raise ValueError('Tienda inactiva: solo se permite consultar historial y registrar pagos.')
                    if path == 'producto':
                        vals = {k: f.get(k, '').strip() for k in ('tipo', 'descripcion', 'unidad', 'marca', 'proveedor', 'imagen', 'moneda', 'modalidad')}
                        vals.update(contado=cents(f['contado']), lista=cents(f['lista']))
                        if vals['contado'] <= 0 or vals['lista'] <= 0:
                            raise ValueError('Los precios al contado y de lista deben ser mayores a cero.')
                        if vals['tipo'] not in ('PRODUCTO', 'SERVICIO') or vals['moneda'] not in ('PEN', 'USD') or vals['modalidad'] not in ('FIN_DE_MES', 'MESES', 'AMBAS') or not vals['descripcion'] or not vals['unidad']:
                            raise ValueError('Datos de catálogo inválidos o incompletos.')
                        img_file = files.get('imagen_archivo')
                        if img_file and img_file[1]:
                            vals['imagen'] = validate_image_bytes(img_file[1])
                        elif vals['imagen']:
                            vals['imagen'] = validate_image_data_uri(vals['imagen'])
                        elif f.get('id'):
                            prev = one(c, 'SELECT imagen FROM ProductoServicio WHERE id=? AND tienda=?', (int(f['id']), t))
                            vals['imagen'] = prev['imagen'] or ''
                        if f.get('id'):
                            pid = int(f['id'])
                            one(c, 'SELECT id FROM ProductoServicio WHERE id=? AND tienda=?', (pid, t))
                            c.execute(
                                'UPDATE ProductoServicio SET ' + ','.join(k + '=?' for k in vals) + ' WHERE id=? AND tienda=?',
                                (*vals.values(), pid, t)
                            )
                        else:
                            pid = add(c, 'ProductoServicio', tienda=t, **vals)
                        audit(c, u, t, 'GUARDAR', 'ProductoServicio', f'#{pid} {vals["descripcion"]}')
                        target = 'catalogo'
                    elif path in ('producto_estado', 'cliente_estado'):
                        tab = 'ProductoServicio' if path == 'producto_estado' else 'Cliente'
                        rid = int(f['id'])
                        one(c, f'SELECT id FROM {tab} WHERE id=? AND tienda=?', (rid, t))
                        c.execute(f'UPDATE {tab} SET activo=1-activo WHERE id=? AND tienda=?', (rid, t))
                        audit(c, u, t, 'ESTADO', tab, f'Cambio de estado #{rid}')
                        target = 'catalogo' if path == 'producto_estado' else 'clientes'
                    elif path == 'cliente':
                        vals = {k: f.get(k, '').strip() for k in ('nombre', 'documento', 'direccion', 'telefono')}
                        svals = {k: f[k] for k in ('moneda', 'hora', 'comp', 'comp_tipo', 'mora', 'mora_tipo')}
                        svals.update({k: int(f[k] or 0) for k in ('max_meses', 'corte', 'pago', 'comp_periodo', 'comp_cap', 'mora_periodo', 'mora_cap')})
                        svals['limite'] = cents(f['limite'])
                        if svals['limite'] < 0 or not (1 <= svals['corte'] <= 31) or not (1 <= svals['pago'] <= 31):
                            raise ValueError('Límite, día de corte o día de pago fuera de rango válido.')
                        time.fromisoformat(svals['hora'])
                        rate(svals, 'comp', 30)
                        rate(svals, 'mora', 30)
                        if not vals['nombre'] or not vals['documento'] or not 1 <= svals['max_meses'] <= 120:
                            raise ValueError('Datos de cliente o plazo máximo inválidos.')
                        if f.get('id'):
                            cl = int(f['id'])
                            one(c, 'SELECT * FROM Cliente WHERE id=? AND tienda=?', (cl, t))
                            prev = condition(c, cl, now().isoformat())
                            if prev['moneda'] != svals['moneda'] and exposure(c, cl, prev['moneda']):
                                raise ValueError('No cambie la moneda del cliente mientras tenga deuda activa.')
                            c.execute(
                                'UPDATE Cliente SET nombre=?,documento=?,direccion=?,telefono=? WHERE id=?',
                                (*vals.values(), cl)
                            )
                        else:
                            uid = user(c, f['email'], f['password'])
                            add(c, 'UsuarioTienda', usuario=uid, tienda=t, rol='CONSULTA')
                            cl = add(c, 'Cliente', tienda=t, usuario=uid, **vals)
                        add(c, 'CondicionCreditoCliente', cliente=cl, desde=now().isoformat(), **svals)
                        audit(c, u, t, 'CONDICION', 'Cliente', f'Cliente #{cl} {vals["nombre"]} ({svals["moneda"]} {sol(svals["limite"])})')
                        target = 'clientes'
                    elif path == 'venta':
                        r = calc_sale(c, t, f)
                        s['draft'] = {**f, 'token': secrets.token_urlsafe(20)}
                        c.rollback()
                        return self.preview(s, r)
                    elif path == 'confirmar':
                        draft = s.get('draft')
                        if not draft:
                            raise ValueError('Revise una compra antes de confirmar (o esta compra ya fue confirmada).')
                        vid = save_sale(c, t, u, draft)
                        s.pop('draft', None)
                        msg = f'Compra #{vid} registrada correctamente.'
                        target = 'deudas'
                    elif path == 'cierre':
                        errs = []
                        cnt = close_cycles(c, t, u, f['fecha'], errors_out=errs)
                        msg = f'{cnt} ciclo(s) generado(s) correctamente.' + (f' Advertencia ({len(errs)} error(es) en auditoría): ' + '; '.join(errs) if errs else '')
                        target = 'deudas'
                    elif path == 'pago':
                        pid = pay(c, t, u, f)
                        msg = f'Pago #{pid} registrado correctamente.'
                        target = 'deudas'
                    else:
                        raise ValueError('Operación no autorizada.')
                else:
                    raise ValueError('Operación no autorizada.')
            s['flash'] = msg
            reference = f.get('fecha', '').split('T')[0] if path in ('cierre', 'pago') else ''
            return self.redirect('/' + target + ('?' + urlencode({'fecha': reference}) if reference else ''))
        except sqlite3.Error as e:
            if path == 'login':
                return self.login('Credenciales inválidas o cuenta no habilitada.', True, locals().get('f', {}).get('email', ''))
            self.form_error(path, s, locals().get('f', {}), friendly_db_error(e))
        except (ValueError, KeyError, ArithmeticError) as e:
            if path == 'login':
                return self.login('Credenciales inválidas o cuenta no habilitada.', True, locals().get('f', {}).get('email', ''))
            message = 'Complete los campos obligatorios del formulario.' if isinstance(e, KeyError) else 'Ingrese importes y tasas numéricos válidos; revise los campos del formulario.' if isinstance(e, ArithmeticError) else str(e)
            self.form_error(path, s, locals().get('f', {}), message)

    def form_error(self, path, s, values, message):
        target = {'tienda': 'tiendas', 'producto': 'catalogo', 'cliente': 'clientes', 'venta': 'venta', 'cierre': 'deudas', 'pago': 'deudas'}.get(path)
        if target and s:
            token = FORM_VALUES.set(dict(values))
            try:
                q = {'edit': [values['id']]} if values.get('id') and path in ('tienda', 'producto', 'cliente') else {}
                if path == 'pago':
                    q = {'cobrar': [values.get('id', '')], 'fecha': [values.get('fecha', '')]}
                with conn() as c:
                    return self.show(c, s, target, q, message + ' Sus datos se conservaron. Si ingresó una contraseña, vuelva a escribirla.', err=True)
            except (ValueError, KeyError, ArithmeticError, sqlite3.Error):
                pass
            finally:
                FORM_VALUES.reset(token)
        self.page('No se registró la operación', '<p>Regrese desde el menú para continuar. Ningún cambio fue guardado.</p>', s, message, True, status=400)

    def preview(self, s, r):
        cur = r['s']['moneda']
        cond = r['s']
        tasa_desc = f'{cond["comp"]}% {cond["comp_tipo"]} (período {cond["comp_periodo"]} d' + (f', cap. {cond["comp_cap"]} d)' if cond['comp_tipo'] == 'NOMINAL' else ')')
        b = (
            '<div class="cards">'
            f'<div class="metric navy"><span>Capital contado</span><strong>{fmt(cur, r["cap"])}</strong></div>'
            f'<div class="metric"><span>Días comerciales (30E/360)</span><strong>{r["d"]} días</strong></div>'
            f'<div class="metric"><span>{"Interés de gracia" if r["rows"] else "Interés compensatorio"}</span><strong>{fmt(cur, r["i"])}</strong></div>'
            f'<div class="metric"><span>{"Capital capitalizado (Cg)" if r["rows"] else "Total al vencimiento"}</span><strong>{fmt(cur, r["cap"] + r["i"])}</strong></div>'
            '</div>'
            '<div class="formula-box">'
            f'<strong>¿Cómo se calculó?</strong><br>'
            f'• <strong>Corte del ciclo:</strong> {E(r["cut"])} · <strong>Fecha de referencia / pago:</strong> {E(r["due"])}<br>'
            f'• <strong>Tasa pactada:</strong> {E(tasa_desc)}<br>'
            f'• <strong>Tasa efectiva equivalente ({r["d"]} días):</strong> <code>{E(fmt_rate(r["eq_rate"]))}</code><br>'
        )
        if r['rows']:
            b += (
                f'• <strong>TEM aplicada a cuotas (30 días):</strong> <code>{E(fmt_rate(r["tem_rate"]))}</code><br>'
                f'• <strong>Fórmulas:</strong> <code>Cg = C + Ig</code> · <code>R = Cg × TEM / [1 − (1 + TEM)^(−n)]</code> · <code>A_k = R − I_k</code> (última cuota ajustada para saldo 0.00).'
            )
        else:
            b += '• <strong>Fórmula:</strong> <code>I = C × [(1 + i)^(d/p) − 1]</code> · Redondeo comercial HALF_UP a 2 decimales.'
        b += '</div>'
        b += table(
            ['Producto / Servicio', 'Cantidad', 'Precio contado', 'Precio lista (ref.)', 'Subtotal'],
            [[E(p['descripcion']), E(q), fmt(cur, p['contado']), fmt(cur, p['lista']), fmt(cur, sub)] for p, q, sub in r['items']]
        )
        if r['rows']:
            b += '<h3 style="margin-top:16px">Cronograma francés proyectado</h3>' + table(
                ['Cuota', 'Vencimiento', 'Saldo inicial', 'Interés', 'Amortización', 'Cuota total', 'Saldo final'],
                [[x['n'], x['due'], *[sol(x[k]) for k in ('opening', 'interest', 'principal', 'total', 'closing')]] for x in r['rows']]
            )
        self.page(
            'Revisar compra antes de confirmar',
            panel(
                'Vista previa del cálculo financiero',
                b + form('confirmar', '', 'Confirmar y registrar compra') + '<p><a href="/venta">← Cancelar y volver al formulario</a></p>',
                'Verifique los importes, la tasa equivalente y las fechas antes de guardar la operación en base de datos.'
            ),
            s,
            active='venta'
        )

    def show(self, c, s, path, q, msg='', cookie=None, err=False):
        role = s['role']
        t = s['tienda']
        u = s['u']
        edit = q.get('edit', [''])[0]
        title = ''
        b = ''
        active = path
        allowed = {
            'ADMIN_GENERAL': {'inicio', 'tiendas', 'auditoria', 'ayuda'},
            'ADMIN_NEGOCIO': {'inicio', 'catalogo', 'clientes', 'venta', 'deudas', 'auditoria', 'ayuda'},
            'CONSULTA': {'inicio', 'cuenta', 'ayuda'},
        }
        if path not in set().union(*allowed.values()):
            return self.page('Página no encontrada', '<p>Use el menú para abrir una sección disponible.</p>', s, status=404)
        if path not in allowed.get(role, set()):
            return self.page('Acceso no autorizado', '<p>Su perfil no tiene permiso para abrir esta sección. Puede continuar desde el menú.</p>', s, status=403)

        if path == 'ayuda':
            title = 'Ayuda y convenciones financieras'
            b = (
                panel(
                    'Guía rápida por perfil',
                    '<p><strong>Administrador general:</strong> registra, edita, desactiva/reactiva tiendas y administra cuentas autorizadas.</p>'
                    '<p><strong>Administrador de tienda:</strong> gestiona el catálogo (con carga de imágenes PNG/JPEG/WebP), registra clientes y condiciones de crédito, emite compras en pago único o método francés, genera cierres de ciclo, cobra pagos íntegros y revisa la auditoría.</p>'
                    '<p><strong>Cliente:</strong> consulta su crédito disponible, historial de compras, cronogramas, obligaciones, mora proyectada y pagos realizados sin capacidad de modificación.</p>'
                )
                + panel(
                    'Convenciones de cálculo (Anexo A operativo)',
                    '<div class="formula-box">'
                    '• <strong>Base comercial:</strong> Año de 360 días y mes de 30 días (conteo 30E/360: día 31 tratado como 30).<br>'
                    '• <strong>Tasa efectiva equivalente:</strong> <code>i(d) = (1 + i_p)^(d/p) − 1</code> · <strong>Nominal:</strong> <code>i(d) = (1 + j/(p/c))^(d/c) − 1</code>.<br>'
                    '• <strong>Precisión:</strong> Aritmética <code>Decimal</code> (40 dígitos internos), tasas desplegadas con 7 decimales, redondeo monetario <code>HALF_UP</code> a 2 decimales.<br>'
                    '• <strong>Corte y continuidad de ciclo:</strong> Compras antes de la fecha y hora de corte entran al ciclo vigente; compras exactas al corte o posteriores pasan al ciclo siguiente. Si cambian el día de pago o la tasa moratoria mientras hay compras abiertas en el ciclo actual, esos cambios entran en vigor en el ciclo siguiente para garantizar la consolidación sin alterar ventas previas.<br>'
                    '• <strong>Método francés:</strong> Gracia total capitalizada hasta la fecha de pago del ciclo; cuotas vencidas mensuales con <code>A_k = R − I_k</code> y ajuste de última cuota a saldo 0.00.<br>'
                    '• <strong>Mora y prelación de pagos:</strong> Mora compuesta sobre deuda vencida; imputación obligatoria <code>1. Mora → 2. Interés compensatorio → 3. Capital</code>.<br>'
                    '• <strong>Reglas de control:</strong> Base sobre precio contado (lista informativo); sin pagos parciales, sin exceso de límite, sin inventarios ni impuestos.'
                    '</div>'
                    '<p class="muted">Demostración académica UPC. No se admiten prepagos, pagos parciales ni reversión financiera. En la demo web, los cambios pueden restablecerse al reiniciar o suspenderse el servicio. Para trabajar sin internet, conserve el paquete local del grupo y utilice el lanzador del escenario correspondiente.</p>'
                )
            )
        elif path == 'auditoria' and role in ('ADMIN_GENERAL', 'ADMIN_NEGOCIO'):
            title = 'Registro de auditoría'
            if role == 'ADMIN_GENERAL':
                rows = c.execute(
                    'SELECT a.*, u.email, ti.nombre AS tienda_nombre FROM Auditoria a '
                    'LEFT JOIN Usuario u ON u.id=a.usuario LEFT JOIN Tienda ti ON ti.id=a.tienda '
                    'ORDER BY a.id DESC LIMIT 120'
                ).fetchall()
                b = panel(
                    'Eventos recientes del sistema',
                    table(
                        ['ID', 'Fecha', 'Tienda', 'Usuario', 'Acción', 'Entidad', 'Detalle'],
                        [[x['id'], E(x['fecha']), E(x['tienda_nombre'] or 'Global'), E(x['email'] or 'Sistema'), badge(x['accion'], 'info'), E(x['entidad'] or '—'), E(x['detalle'] or '—')] for x in rows]
                    ),
                    'Trazabilidad de accesos, cambios de catálogo, condiciones, ventas, cierres y pagos.'
                )
            else:
                rows = c.execute(
                    'SELECT a.*, u.email FROM Auditoria a LEFT JOIN Usuario u ON u.id=a.usuario '
                    'WHERE a.tienda=? ORDER BY a.id DESC LIMIT 120',
                    (t,)
                ).fetchall()
                b = panel(
                    'Auditoría de operaciones de la tienda',
                    table(
                        ['ID', 'Fecha', 'Usuario', 'Acción', 'Entidad', 'Detalle'],
                        [[x['id'], E(x['fecha']), E(x['email'] or 'Sistema'), badge(x['accion'], 'info'), E(x['entidad'] or '—'), E(x['detalle'] or '—')] for x in rows]
                    ),
                    'Registro inmutable de operaciones realizadas dentro de esta tienda.'
                )
        elif role == 'ADMIN_GENERAL':
            active = 'tiendas'
            title = 'Administración general de tiendas y cuentas'
            rows = c.execute('SELECT * FROM Tienda ORDER BY id').fetchall()
            r = dict(one(c, 'SELECT * FROM Tienda WHERE id=?', (int(edit),))) if edit else {}
            f_html = (
                field('nombre', 'Nombre comercial', r.get('nombre', ''), help='Nombre del establecimiento (ej. Bodega Central).')
                + field('giro', 'Giro del negocio', r.get('giro', ''), help='Rubro comercial (ej. Panadería, Spa, Bodega, Farmacia).')
                + field('direccion', 'Dirección', r.get('direccion', ''), required=False, help='Ubicación referencial en la zona de influencia.')
                + field('telefono', 'Teléfono', r.get('telefono', ''), required=False, help='Teléfono de contacto comercial.')
            )
            if not edit:
                f_html += (
                    field('email', 'Correo del administrador de tienda', typ='email', help='Cuenta inicial con perfil ADMIN_NEGOCIO para esta tienda.')
                    + field('password', 'Contraseña inicial', typ='password', extra='minlength="8"', help='Mínimo 8 caracteres; se almacena con PBKDF2-HMAC-SHA256.')
                )
            users = c.execute(
                'SELECT u.id, u.email, u.rol_global, u.activo, '
                "COALESCE(GROUP_CONCAT(ti.nombre || ' (' || ut.rol || ')', ', '), 'Acceso global') AS asignacion "
                'FROM Usuario u LEFT JOIN UsuarioTienda ut ON ut.usuario=u.id LEFT JOIN Tienda ti ON ti.id=ut.tienda '
                'GROUP BY u.id ORDER BY u.id'
            ).fetchall()
            active_shops = sum(1 for x in rows if x['activo'])
            b = (
                '<div class="cards">'
                f'<div class="metric navy"><span>Tiendas registradas</span><strong>{len(rows)}</strong></div>'
                f'<div class="metric"><span>Tiendas activas</span><strong>{active_shops}</strong></div>'
                f'<div class="metric"><span>Cuentas autorizadas</span><strong>{len(users)}</strong></div>'
                '</div>'
                + panel(
                    'Tiendas registradas',
                    table(
                        ['ID', 'Nombre comercial', 'Giro', 'Dirección', 'Estado', 'Acciones'],
                        [[
                            x['id'], E(x['nombre']), E(x['giro']), E(x['direccion'] or '—'),
                            badge('Activa', 'ok') if x['activo'] else badge('Inactiva', 'muted'),
                            f'<a href="/tiendas?edit={x["id"]}">Editar</a>' + toggle('tienda_estado', x['id'], x['activo'])
                        ] for x in rows]
                    ),
                    'Las tiendas inactivas bloquean nuevas ventas pero preservan historial y pagos.'
                )
                + panel(
                    'Editar tienda' if edit else 'Registrar nueva tienda',
                    form('tienda', f_html, 'Actualizar tienda' if edit else 'Crear tienda y administrador', hidden=hidden('id', edit))
                )
                + panel(
                    'Cuentas autorizadas del sistema',
                    table(
                        ['ID', 'Correo', 'Rol global', 'Tienda / Perfil asignado', 'Estado', 'Acción'],
                        [[
                            x['id'], E(x['email']), E(x['rol_global']), E(x['asignacion']),
                            badge('Activa', 'ok') if x['activo'] else badge('Inactiva', 'muted'),
                            'Cuenta actual' if x['id'] == u else toggle('usuario_estado', x['id'], x['activo'])
                        ] for x in users]
                    )
                    + '<details style="margin-top:14px"><summary>Agregar administrador adicional a una tienda existente</summary>'
                    + form(
                        'usuario_tienda',
                        select('tienda', 'Tienda destino', [(x['id'], x['nombre']) for x in rows], help='Establecimiento al que se asociará el nuevo responsable.')
                        + field('email', 'Correo del nuevo administrador', typ='email', help='Debe ser un correo único no registrado previamente.')
                        + field('password', 'Contraseña inicial', typ='password', extra='minlength="8"', help='Mínimo 8 caracteres.'),
                        'Crear cuenta de administrador'
                    )
                    + '</details>'
                )
            )
        elif role == 'ADMIN_NEGOCIO' and path == 'catalogo':
            title = 'Productos y servicios'
            rows = c.execute('SELECT * FROM ProductoServicio WHERE tienda=? ORDER BY id', (t,)).fetchall()
            r = dict(one(c, 'SELECT * FROM ProductoServicio WHERE id=? AND tienda=?', (int(edit), t))) if edit else {}
            f_html = (
                select('tipo', 'Tipo de ítem', [('PRODUCTO', 'Producto'), ('SERVICIO', 'Servicio')], r.get('tipo'), 'Indique si es un bien físico o un servicio.')
                + field('descripcion', 'Descripción', r.get('descripcion', ''), help='Nombre comercial visible en compras y estados de cuenta.')
                + field('unidad', 'Unidad de medida', r.get('unidad', 'unidad'), help='Ej. unidad, kg, paquete, sesión, caja.')
                + field('marca', 'Marca', r.get('marca', ''), required=False, help='Opcional; identifica fabricante o línea.')
                + field('proveedor', 'Proveedor', r.get('proveedor', ''), required=False, help='Opcional; proveedor habitual del comercio.')
                + select('moneda', 'Moneda', [('PEN', 'PEN · Soles'), ('USD', 'USD · Dólares')], r.get('moneda'), 'Debe coincidir con la moneda de crédito del cliente.')
                + field('contado', 'Precio al contado', D(r.get('contado', 0)) / 100 if r else '', 'number', 'Base del capital financiado en compras a crédito (> 0).', True, 'min="0.01" step="0.01"')
                + field('lista', 'Precio de lista (crédito)', D(r.get('lista', 0)) / 100 if r else '', 'number', 'Precio referencial histórico de lista (> 0).', True, 'min="0.01" step="0.01"')
                + select('modalidad', 'Modalidad permitida', [('AMBAS', 'Ambas modalidades'), ('FIN_DE_MES', 'Solo pago único por ciclo'), ('MESES', 'Solo cuotas (método francés)')], r.get('modalidad'), 'Restringe cómo puede financiarse este ítem.')
                + '<label>Cargar imagen desde archivo (PNG, JPEG o WebP)<input name="imagen_archivo" type="file" accept="image/png,image/jpeg,image/webp"><small>Máximo 500 KB. Se valida firma binaria real y se guarda de forma segura.</small></label>'
                + field('imagen', 'O imagen en formato data URI (opcional)', r.get('imagen', ''), required=False, help='Alternativa directa; si sube archivo arriba, este campo se reemplaza automáticamente.')
            )
            b = (
                panel(
                    'Catálogo de la tienda',
                    table(
                        ['Imagen', 'Tipo', 'Descripción', 'Unidad', 'Contado', 'Lista (ref.)', 'Modalidad', 'Estado', 'Acciones'],
                        [[
                            f'<img class="img" src="{E(x["imagen"])}" alt="{E(x["descripcion"])}">' if x['imagen'] else badge('Sin foto', 'muted'),
                            E(x['tipo']), E(x['descripcion']), E(x['unidad']),
                            fmt(x['moneda'], x['contado']), fmt(x['moneda'], x['lista']),
                            E(x['modalidad']),
                            badge('Activo', 'ok') if x['activo'] else badge('Inactivo', 'muted'),
                            f'<a href="/catalogo?edit={x["id"]}">Editar</a>' + toggle('producto_estado', x['id'], x['activo'])
                        ] for x in rows]
                    ),
                    'El capital financiado se calcula sobre el precio al contado; el precio de lista se conserva como referencia histórica.'
                )
                + panel(
                    'Editar producto o servicio' if edit else 'Nuevo producto o servicio',
                    form('producto', f_html, 'Guardar cambios' if edit else 'Registrar ítem', hidden=hidden('id', edit), enctype='multipart/form-data')
                )
            )
        elif role == 'ADMIN_NEGOCIO' and path == 'clientes':
            title = 'Clientes y condiciones de crédito'
            rows = c.execute('SELECT * FROM Cliente WHERE tienda=? ORDER BY id', (t,)).fetchall()
            r = dict(one(c, 'SELECT * FROM Cliente WHERE id=? AND tienda=?', (int(edit), t))) if edit else {}
            v = dict(condition(c, int(edit), now().isoformat())) if edit else {}
            f_html = (
                '<fieldset class="form-section"><legend>1. Datos y acceso del cliente</legend>'
                + field('nombre', 'Nombre completo', r.get('nombre', ''), help='Nombres y apellidos del cliente vecino/residente.')
                + field('documento', 'Documento de identidad', r.get('documento', ''), help='DNI, CE o código único dentro de la tienda.')
                + field('direccion', 'Dirección', r.get('direccion', ''), required=False, help='Dirección dentro de la zona de influencia.')
                + field('telefono', 'Teléfono', r.get('telefono', ''), required=False, help='Número de contacto referencial.')
            )
            if not edit:
                f_html += (
                    field('email', 'Correo de acceso del cliente', typ='email', help='Credencial de consulta para el portal del cliente.')
                    + field('password', 'Contraseña inicial', typ='password', extra='minlength="8"', help='Mínimo 8 caracteres.')
                )
            f_html += (
                '</fieldset><fieldset class="form-section"><legend>2. Crédito y ciclo de facturación</legend>'
                + select('moneda', 'Moneda del crédito', [('PEN', 'PEN · Soles'), ('USD', 'USD · Dólares')], v.get('moneda'), 'No puede cambiarse mientras exista deuda activa.')
                + field('limite', 'Límite máximo de crédito', D(v.get('limite', 100000)) / 100, 'number', 'Tope de capital pendiente (incluye capital de gracia).', True, 'min="0" step="0.01"')
                + field('max_meses', 'Máximo de meses (cuotas)', v.get('max_meses', 12), 'number', 'Plazo máximo permitido en método francés (1 a 120).', True, 'min="1" max="120"')
                + field('corte', 'Día de corte mensual', v.get('corte', 20), 'number', 'Día del mes (1 a 31) en que cierra el ciclo.', True, 'min="1" max="31"')
                + field('hora', 'Hora de corte', v.get('hora', '18:00'), 'time', 'Compras exactas a esta hora o posteriores pasan al ciclo siguiente.')
                + field('pago', 'Día de pago mensual', v.get('pago', 26), 'number', 'Día comprometido para pagar cada ciclo o cuota (1 a 31).', True, 'min="1" max="31"')
                + '</fieldset>'
            )
            for p_key, lbl in [('comp', 'compensatoria'), ('mora', 'moratoria')]:
                f_html += (
                    f'<fieldset class="form-section"><legend>{"3. Interés compensatorio" if p_key == "comp" else "4. Interés moratorio"}</legend>'
                    + field(p_key, f'Tasa {lbl} (%)', v.get(p_key, '2.5' if p_key == 'comp' else '3.5'), 'number', f'Porcentaje pactado (admite ≥7 decimales; 0 permitido).', True, 'min="0" step="any"')
                    + select(p_key + '_tipo', f'Tipo tasa {lbl}', [('EFECTIVA', 'Efectiva'), ('NOMINAL', 'Nominal')], v.get(p_key + '_tipo'), 'Nominal requiere indicar días de capitalización.')
                    + field(p_key + '_periodo', f'Período {lbl} (días)', v.get(p_key + '_periodo', 30), 'number', 'Ej. 30 para mensual, 360 para anual.', True, 'min="1"')
                    + field(p_key + '_cap', f'Capitalización {lbl} (días)', v.get(p_key + '_cap', 0), 'number', '0 si es efectiva; ej. 30 si es TNA capitalizable mensualmente.', True, 'min="0"')
                    + '</fieldset>'
                )
            b = (
                panel(
                    'Clientes registrados',
                    table(
                        ['Nombre', 'Documento', 'Límite', 'Capital usado', 'Disponible', 'Corte / Pago', 'Estado', 'Acciones'],
                        [[
                            E(x['nombre']), E(x['documento']),
                            fmt(z['moneda'], z['limite']),
                            fmt(z['moneda'], used),
                            fmt(z['moneda'], max(0, z['limite'] - used)),
                            f'Día {z["corte"]} ({z["hora"]}) / Día {z["pago"]}',
                            badge('Activo', 'ok') if x['activo'] else badge('Inactivo', 'muted'),
                            f'<a href="/clientes?edit={x["id"]}">Editar condiciones</a>' + toggle('cliente_estado', x['id'], x['activo'])
                        ] for x in rows for z in [condition(c, x['id'], now().isoformat())] for used in [exposure(c, x['id'], z['moneda'])]]
                    ),
                    'Al editar las condiciones se crea una nueva versión vigente hacia adelante sin alterar compras históricas.'
                )
                + panel(
                    'Editar cliente y nuevas condiciones' if edit else 'Registrar nuevo cliente',
                    form('cliente', f_html, 'Guardar condiciones' if edit else 'Crear cliente y cuenta', hidden=hidden('id', edit))
                )
            )
        elif role == 'ADMIN_NEGOCIO' and path == 'venta':
            title = 'Nueva compra a crédito'
            cls = c.execute('SELECT id,nombre FROM Cliente WHERE tienda=? AND activo=1 ORDER BY nombre', (t,)).fetchall()
            ps = c.execute('SELECT * FROM ProductoServicio WHERE tienda=? AND activo=1 ORDER BY descripcion', (t,)).fetchall()
            f_html = (
                select('cliente', 'Cliente', [(x['id'], x['nombre']) for x in cls], help='Solo se muestran clientes activos de esta tienda.')
                + field('fecha', 'Fecha y hora de compra', now().isoformat(timespec='minutes'), 'datetime-local', 'Determina si entra al ciclo actual o al siguiente según día y hora de corte.')
                + select('modalidad', 'Modalidad de financiamiento', [('FIN_DE_MES', 'Pago único al cierre de ciclo'), ('MESES', 'Crédito en cuotas (Método francés)')], help='Pago único consolida al cierre; cuotas capitaliza gracia total y genera cronograma.')
                + field('meses', 'Número de cuotas (solo si es en cuotas)', 3, 'number', 'Aplica para método francés; debe estar dentro del máximo autorizado del cliente.', True, 'min="1" max="120"')
            )
            for k in range(4):
                f_html += (
                    '<div class="item-row">'
                    + select('producto', f'Ítem {k + 1}', [('', '— Sin ítem —')] + [(x['id'], x['descripcion'] + ' · ' + fmt(x['moneda'], x['contado'])) for x in ps], help='Seleccione un producto o servicio activo.')
                    + field('cantidad', f'Cantidad {k + 1}', 1, 'number', 'Admite hasta 3 decimales (ej. 1 o 0.500).', True, 'step="0.001" min="0.001"')
                    + '</div>'
                )
            b = panel(
                'Datos de la operación',
                form('venta', f_html, 'Calcular y revisar vista previa'),
                'Primero se mostrará una vista previa detallada con la tasa equivalente, días comerciales y cronograma antes de confirmar.'
            )
            if not cls or not ps:
                b = panel('Prepare la tienda para registrar compras', '<p>Necesita al menos un cliente activo y un producto o servicio activo.</p><div class="hero-actions"><a class="button-link secondary" href="/clientes">Registrar cliente</a><a class="button-link secondary" href="/catalogo">Registrar producto o servicio</a></div>')
        else:
            client = role == 'CONSULTA'
            active = 'cuenta' if client else ('deudas' if path == 'deudas' else 'inicio')
            title = 'Mi cuenta corriente' if client else ('Deudas, cierres y pagos' if path == 'deudas' else 'Panel de control de tienda')
            clause = ' AND cliente IN (SELECT id FROM Cliente WHERE usuario=? AND tienda=?)' if client else ''
            args = (t, u, t) if client else (t,)
            try:
                day = query_day(q.get('fecha', [''])[0], now().date())
            except ValueError as exc:
                day = now().date()
                msg, err = str(exc) + ' Se muestran los resultados de hoy; vuelva a consultar.', True
            view = snapshot(c, t, u, client, day)
            obs, sales = view['obligations'], view['sales']

            # Métricas reales para el panel
            paid_cnt = sum(1 for o in obs if o['pagado'])
            overdue_cnt = sum(1 for o in obs if not o['pagado'] and day > date.fromisoformat(o['vencimiento']))
            pending_cnt = sum(1 for o in obs if not o['pagado'] and day <= date.fromisoformat(o['vencimiento']))
            totals_paid = view['paid']
            open_cap = sum(o['capital'] for o in obs if not o['pagado'])

            rows = []
            mobile_rows = []
            for o in obs:
                d, m = liquidation(o, day) if not o['pagado'] else (0, 0)
                name = one(c, 'SELECT nombre FROM Cliente WHERE id=?', (o['cliente'],))[0]
                total = o['capital'] + o['interes'] + m
                actions = '—'
                if o['pagado']:
                    p_rec = o['_payment']
                    d = liquidation(o, date.fromisoformat(p_rec['fecha']))[0]
                    m = one(c, "SELECT importe FROM AplicacionPago WHERE pago=? AND concepto='MORA'", (p_rec['id'],))[0]
                    total = p_rec['total']
                    actions = f'Pago #{p_rec["id"]} · {display_date(p_rec["fecha"])}'
                    st_badge = badge('Pagado', 'ok')
                else:
                    if not client and not o['_settled_now'] and day >= date.fromisoformat(o['vencimiento']):
                        actions = f'<a href="/deudas?cobrar={o["id"]}&fecha={day.isoformat()}">Registrar pago</a>'
                    if o['_settled_now']:
                        actions = 'Pago registrado el ' + display_date(o['_payment']['fecha']) + ' (posterior a esta consulta)'
                    elif not client and day < date.fromisoformat(o['vencimiento']):
                        actions = 'Pago habilitado desde el vencimiento'
                    st_badge = badge(f'Vencido ({d}d)', 'err') if d > 0 else badge('Pendiente', 'warn')
                if o['estado']:
                    items = c.execute(
                        'SELECT v.fecha,v.capital,v.interes FROM ItemEstadoCuenta i JOIN VentaCredito v ON v.id=i.venta WHERE i.estado=? ORDER BY v.fecha,v.id',
                        (o['estado'],)
                    ).fetchall()
                    detail = '<details><summary>Estado de cuenta · Compras del ciclo</summary>' + table(
                        ['Fecha compra', 'Capital', 'Interés comp.'],
                        [[E(x['fecha']), sol(x['capital']), sol(x['interes'])] for x in items]
                    ) + '</details>'
                else:
                    detail = 'Cuota #' + str(one(c, 'SELECT n FROM Cuota WHERE id=?', (o['cuota'],))[0])
                rows.append([
                    E(name), detail, display_date(o['vencimiento']),
                    fmt(o['moneda'], o['capital']), sol(o['interes']), str(d), sol(m),
                    f'<strong>{fmt(o["moneda"], total)}</strong>', st_badge, actions
                ])
                origin = 'Cuota #' + str(one(c, 'SELECT n FROM Cuota WHERE id=?', (o['cuota'],))[0]) if o['cuota'] else 'Estado de cuenta'
                mobile_rows.append(
                    '<article class="obligation-card">'
                    f'<div class="obligation-heading"><div><h3>{E(origin)}</h3><small>{E(name)}</small></div>{st_badge}</div>'
                    f'<p class="muted">Vence el {display_date(o["vencimiento"])}</p>'
                    f'<dl><div><dt>Capital</dt><dd>{fmt(o["moneda"], o["capital"])}</dd></div>'
                    f'<div><dt>Interés compensatorio</dt><dd>{sol(o["interes"])}</dd></div>'
                    f'<div><dt>Días comerciales de mora</dt><dd>{d}</dd></div>'
                    f'<div><dt>Mora</dt><dd>{fmt(o["moneda"], m)}</dd></div></dl>'
                    f'<div class="obligation-total"><span>Total a la fecha</span><strong>{fmt(o["moneda"], total)}</strong></div>'
                    + (f'<div class="obligation-action">{actions}</div>' if actions != '—' else '') + '</article>'
                )

            hero_btns = (
                '<div class="hero-actions"><a class="hero-btn" href="/venta">+ Nueva compra</a>'
                '<a class="hero-btn ghost" href="/clientes">Clientes</a>'
                '<a class="hero-btn ghost" href="/catalogo">Catálogo</a></div>'
                if not client else ''
            )
            b = (
                f'<div class="hero"><div><h2>{E(s["nombre"])}</h2>'
                f'<p>{"Consulta de cuenta corriente, cronogramas, obligaciones y pagos." if client else "Control integral de cuenta corriente, intereses compensatorios, mora y cronogramas."}</p></div>'
                f'{hero_btns}</div>'
            )
            route = 'cuenta' if client else 'deudas'
            b += (
                '<section class="date-workspace" aria-labelledby="query-title">'
                '<div class="panel-head"><span class="eyebrow">Consulta a una fecha</span><h2 id="query-title">¿Cómo estaba la cuenta?</h2>'
                '<p class="panel-sub">Elija una fecha y pulse Consultar mora. Se consideran las compras y pagos efectivos hasta ese día, sin modificar los registros.</p></div>'
                f'<form method="get" action="/{route}" class="date-query" data-date-query>'
                f'<label for="query-date">Fecha de consulta / liquidación<span class="date-control"><input id="query-date" name="fecha" type="text" value="{display_date(day.isoformat())}" placeholder="dd/mm/aaaa" inputmode="numeric" pattern="[0-9]{{2}}/[0-9]{{2}}/[0-9]{{4}}" required aria-describedby="date-format date-hint"><span class="calendar-picker"><span aria-hidden="true">▦</span><input id="query-calendar" type="date" value="{day}" aria-label="Elegir fecha en calendario"></span></span><small id="date-format">Día/mes/año. Puede escribir la fecha o usar el calendario.</small></label>'
                '<button type="submit">Consultar mora</button>'
                f'<a class="button-link secondary" href="/{route}">Hoy</a></form>'
                f'<p id="date-hint" class="query-status" role="status">Resultados aplicados al <strong>{display_date(day.isoformat())} · {long_date(day)}</strong><br>Base comercial 30E/360 · Consulta de solo lectura</p>'
                f'<div class="quick-dates"><span>Fechas del caso:</span><a href="/{route}?fecha=2026-09-26">26 sep · vencimiento A</a><a href="/{route}?fecha=2026-10-01">1 oct · pago A</a><a href="/{route}?fecha=2026-11-03">3 nov · mora B</a></div>'
                '</section>'
            )

            if not client:
                active_clients = c.execute('SELECT COUNT(*) FROM Cliente WHERE tienda=? AND activo=1', (t,)).fetchone()[0]
                b += (
                    '<div class="cards">'
                    f'<div class="metric navy"><span>Clientes activos</span><strong>{active_clients}</strong></div>'
                    f'<div class="metric"><span>Capital utilizado a la fecha</span><strong>{money_totals(view["used"])}</strong></div>'
                    f'<div class="metric {"danger" if overdue_cnt else "warn"}"><span>Obligaciones vencidas / pendientes</span><strong>{overdue_cnt} / {pending_cnt}</strong></div>'
                    f'<div class="metric"><span>Cobrado hasta la fecha</span><strong>{money_totals(totals_paid)}</strong></div>'
                    '</div>'
                )
                if path == 'inicio':
                    # Gráficos reales desde la base de datos
                    client_exp = []
                    for cl_row in c.execute('SELECT id, nombre FROM Cliente WHERE tienda=? ORDER BY nombre', (t,)).fetchall():
                        for cur in ('PEN', 'USD'):
                            used_v = float(D(client_exposure(c, cl_row['id'], cur, day)) / 100)
                            if used_v:
                                client_exp.append((cl_row['nombre'] + ' · ' + cur, round(used_v, 2), '#087e76'))
                    b += panel(
                        'Indicadores visuales de cartera (datos reales)',
                        '<div class="charts">'
                        + svg_bars_chart('Obligaciones por estado (cantidad)', [
                            ('Pagadas', paid_cnt, '#0b6b4b'),
                            ('Pendientes (al día)', pending_cnt, '#087e76'),
                            ('Vencidas (con mora)', overdue_cnt, '#c93b32'),
                        ])
                        + svg_bars_chart('Capital utilizado por cliente y moneda', client_exp)
                        + '</div>'
                    )
            else:
                cs = c.execute('SELECT id,nombre FROM Cliente WHERE usuario=? AND tienda=?', (u, t)).fetchall()
                cards_c = []
                for x in cs:
                    z = c.execute('SELECT * FROM CondicionCreditoCliente WHERE cliente=? AND desde<=? ORDER BY desde DESC,id DESC LIMIT 1', (x['id'], day.isoformat() + 'T23:59:59.999999')).fetchone()
                    if z is None:
                        cards_c.append(f'<div class="metric"><span>{E(x["nombre"])}</span><strong>Sin crédito vigente</strong><small>No había condiciones registradas para esta fecha.</small></div>')
                        continue
                    used = client_exposure(c, x['id'], z['moneda'], day)
                    avail = max(0, z['limite'] - used)
                    cards_c.append(
                        f'<div class="metric navy"><span>Cliente</span><strong>{E(x["nombre"])}</strong></div>'
                        f'<div class="metric"><span>Límite autorizado</span><strong>{fmt(z["moneda"], z["limite"])}</strong></div>'
                        f'<div class="metric warn"><span>Capital utilizado</span><strong>{fmt(z["moneda"], used)}</strong></div>'
                        f'<div class="metric"><span>Crédito disponible</span><strong>{fmt(z["moneda"], avail)}</strong></div>'
                    )
                b += '<div class="cards">' + ''.join(cards_c) + '</div>'

            if not client:
                b += panel(
                    'Cierre de ciclo (pago único)',
                    form(
                        'cierre',
                        field('fecha', 'Fecha y hora de referencia para cierre', day.isoformat() + 'T18:00' if q.get('fecha') else now().isoformat(timespec='minutes'), 'datetime-local', 'Agrupa compras de pago único cuyo corte ya ocurrió; nunca duplica cierres.'),
                        'Generar cierres vencidos'
                    )
                    + ('<small>Cierre automático activo cada 30 segundos. Use la fecha de referencia para cierres históricos.</small>' if os.environ.get('NEXOFIADO_AUTO_CLOSE', '1') == '1' else '<small>Cierre automático deshabilitado para la demostración. Genere los cierres manualmente con la fecha de referencia.</small>')
                )

            b += panel(
                'Obligaciones y liquidación de mora',
                ('<p class="empty-state">No hay obligaciones generadas a la fecha consultada. Las compras posteriores no se incluyen. Si hay compras de pago único, revise si su ciclo ya fue cerrado.</p>' if not rows else '')
                + (f'<p class="result-note">{len(rows)} obligación(es) al {display_date(day.isoformat())}. ' + ('Sin mora: ninguna obligación pendiente acumula días comerciales de atraso en esta fecha.' if not any(not o['pagado'] and liquidation(o, day)[0] > 0 for o in obs) else 'La mora se calcula sobre capital e interés compensatorio vencidos, hasta la fecha aplicada.') + '</p>')
                + '<div class="obligation-table">' + table(['Cliente', 'Origen', 'Vencimiento', 'Capital', 'Interés comp.', 'Días de mora', 'Mora', 'Total a la fecha', 'Estado', 'Acción'], rows) + '</div>'
                + '<div class="mobile-obligations">' + ''.join(mobile_rows) + '</div>'
            )

            if q.get('cobrar') and not client:
                o = one(c, 'SELECT * FROM ObligacionCobro WHERE id=? AND tienda=? AND pagado=0', (int(q['cobrar'][0]), t))
                d, m = liquidation(o, day)
                snap = json.loads(o['snapshot'])
                mora_eq = rate(snap, 'mora', d)
                b += panel(
                    'Registrar pago íntegro',
                    '<form method="get" action="/deudas" class="date-query">'
                    + hidden('cobrar', o['id'])
                    + field('fecha', 'Cambiar fecha de liquidación del pago', day, 'date', 'Actualice la liquidación para calcular el importe correcto antes de pagar.')
                    + '<button type="submit">Actualizar liquidación</button></form>'
                    + '<div class="formula-box">'
                    f'<strong>Liquidación a la fecha {E(day.isoformat())}:</strong><br>'
                    f'• Días de mora (30E/360): <strong>{d}</strong> · Tasa moratoria equivalente: <code>{E(fmt_rate(mora_eq))}</code><br>'
                    f'• <strong>Orden de imputación (Anexo A):</strong> 1. Mora <strong>{fmt(o["moneda"], m)}</strong> → 2. Compensatorio <strong>{fmt(o["moneda"], o["interes"])}</strong> → 3. Capital <strong>{fmt(o["moneda"], o["capital"])}</strong>'
                    '</div>'
                    + form(
                        'pago',
                        field('fecha', 'Fecha efectiva de pago', day, 'date', 'Fecha aplicada arriba. Para cambiarla, use Actualizar liquidación.', extra='readonly')
                        + field('importe', 'Importe recibido (pago íntegro)', D(o['capital'] + o['interes'] + m) / 100, 'number', 'No se admiten pagos parciales; debe coincidir exactamente con el total liquidado.', True, 'step="0.01" min="0"'),
                        'Confirmar pago íntegro',
                        hidden('id', o['id'])
                    )
                )

            sr = []
            for v in sales:
                items = c.execute('SELECT * FROM DetalleVenta WHERE venta=?', (v['id'],)).fetchall()
                snap = json.loads(v['snapshot'])
                d_v = days(datetime.fromisoformat(v['fecha']).date(), date.fromisoformat(v['vencimiento']))
                eq_v = rate(snap, 'comp', d_v)
                details = (
                    '<details><summary>¿Cómo se calculó?</summary>'
                    f'<p>Base: precio contado · Días comerciales: <strong>{d_v}</strong> · Fecha ref.: <strong>{E(v["vencimiento"])}</strong><br>'
                    f'Tasa pactada: <strong>{E(snap["comp"])}% {E(snap["comp_tipo"])}</strong> (período {snap["comp_periodo"]} d) · '
                    f'Tasa equivalente: <code>{E(fmt_rate(eq_v))}</code></p>'
                    + table(
                        ['Ítem', 'Cantidad', 'Contado', 'Lista (ref.)', 'Subtotal'],
                        [[E(x['descripcion']), E(x['cantidad']), sol(x['contado']), sol(x['lista']), sol(x['subtotal'])] for x in items]
                    )
                )
                qs = c.execute('SELECT * FROM Cuota WHERE venta=? ORDER BY n', (v['id'],)).fetchall()
                if qs:
                    details += table(
                        ['N°', 'Vence', 'Saldo inicial', 'Interés', 'Amortización', 'Cuota', 'Saldo final'],
                        [[x['n'], E(x['vencimiento']), *[sol(x[k]) for k in ('saldo_inicial', 'interes', 'capital', 'total', 'saldo_final')]] for x in qs]
                    )
                details += '</details>'
                sr.append([
                    v['id'], display_date(v['fecha']),
                    badge('Cuotas (Francés)', 'info') if v['modalidad'] == 'MESES' else badge('Pago único', 'muted'),
                    display_date(v['ciclo']), fmt(v['moneda'], v['capital']), sol(v['gracia']), sol(v['interes']), details
                ])
            b += panel('Historial de compras a crédito', table(['N°', 'Fecha', 'Modalidad', 'Corte', 'Capital', 'Gracia', 'Interés', 'Detalle y fórmulas'], sr))

        if role != 'ADMIN_GENERAL':
            memberships = c.execute(
                'SELECT t.id,t.nombre FROM UsuarioTienda ut JOIN Tienda t ON t.id=ut.tienda WHERE ut.usuario=? AND ut.rol=?',
                (u, role)
            ).fetchall()
            if len(memberships) > 1:
                b = form('cambiar', select('tienda', 'Cambiar tienda autorizada', [(x['id'], x['nombre']) for x in memberships], t), 'Cambiar', cls='store-bar') + b
        self.page(title, b, s, msg, err=err, cookie=cookie, active=active, status=400 if err else 200)


def auto_close():
    while True:
        try:
            with conn() as c:
                shops = [x[0] for x in c.execute('SELECT id FROM Tienda')]
            for t in shops:
                try:
                    with conn() as c:
                        c.execute('BEGIN IMMEDIATE')
                        close_cycles(c, t, None, now().isoformat())
                except (ValueError, sqlite3.Error) as e:
                    print('Cierre pendiente de revisión:', e, flush=True)
        except sqlite3.Error as e:
            print('Cierre automático:', e, flush=True)
        threading.Event().wait(30)


def bind_server(host, preferred_port, explicit=False):
    """Enlaza el servidor HTTP manejando conflictos de puerto de manera segura."""
    candidates = [preferred_port] if explicit else range(preferred_port, preferred_port + 35)
    last_err = None
    for port in candidates:
        try:
            srv = ThreadingHTTPServer((host, port), Handler)
            return srv, port
        except OSError as e:
            last_err = e
            if explicit:
                break
    raise OSError(f'No se pudo iniciar el servidor en {host}:{preferred_port} ({last_err}). Cierre otra instancia o defina NEXOFIADO_PORT.')


def main():
    init()
    if os.environ.get('NEXOFIADO_AUTO_CLOSE', '1') == '1':
        threading.Thread(target=auto_close, daemon=True).start()
    server, actual_port = bind_server(HOST, PORT, PORT_EXPLICIT)
    if actual_port != PORT:
        print(f'Aviso: puerto {PORT} ocupado; NexoFiado inició en puerto libre {actual_port}.', flush=True)
    print(f'NexoFiado activo en: http://{HOST}:{actual_port} | Base de datos: {DB}', flush=True)
    if '--no-browser' not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(f'http://{HOST}:{actual_port}')).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == '__main__':
    main()
