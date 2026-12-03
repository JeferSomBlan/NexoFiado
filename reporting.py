"""Lectura de cuentas a una fecha efectiva. No escribe ni modifica las fórmulas."""
from datetime import date, datetime


def query_day(value, fallback):
    if not value:
        return fallback
    try:
        return datetime.strptime(value, '%d/%m/%Y').date() if '/' in value else date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError('Fecha de consulta inválida. Elija una fecha válida en el calendario (día/mes/año).')


def snapshot(c, tienda, usuario, cliente, day):
    end = day.isoformat() + 'T23:59:59.999999'
    clause = ' AND cliente IN (SELECT id FROM Cliente WHERE usuario=? AND tienda=?)' if cliente else ''
    args = (tienda, usuario, tienda) if cliente else (tienda,)
    sales = [dict(r) for r in c.execute('SELECT * FROM VentaCredito WHERE tienda=?' + clause + ' AND fecha<=? ORDER BY fecha,id', (*args, end))]
    ids = {r['id'] for r in sales}
    obs = []
    for r in c.execute('SELECT * FROM ObligacionCobro WHERE tienda=?' + clause + ' ORDER BY vencimiento,id', args):
        o = dict(r)
        if o['cuota']:
            v = c.execute('SELECT venta FROM Cuota WHERE id=?', (o['cuota'],)).fetchone()
            visible = v is not None and v[0] in ids
        else:
            state = c.execute('SELECT ciclo FROM EstadoCuenta WHERE id=?', (o['estado'],)).fetchone()
            # Fecha económica de cierre del ciclo; consultar no genera cierres.
            visible = bool(state and state[0] <= day.isoformat() and any(x[0] in ids for x in c.execute('SELECT venta FROM ItemEstadoCuenta WHERE estado=?', (o['estado'],))))
        if not visible:
            continue
        payment = c.execute('SELECT * FROM Pago WHERE obligacion=?', (o['id'],)).fetchone()
        o['_settled_now'] = bool(o['pagado'])
        o['_payment'] = dict(payment) if payment else None
        o['pagado'] = int(bool(payment and payment['fecha'] <= day.isoformat()))
        obs.append(o)
    used = {}
    for v in sales:
        used[v['moneda']] = used.get(v['moneda'], 0) + v['capital'] + v['gracia']
    paid = {}
    for o in obs:
        if o['pagado']:
            used[o['moneda']] = used.get(o['moneda'], 0) - o['capital']
            paid[o['moneda']] = paid.get(o['moneda'], 0) + o['_payment']['total']
    return dict(sales=sales, obligations=obs, used=used, paid=paid)


def client_exposure(c, cl, currency, day):
    end = day.isoformat() + 'T23:59:59.999999'
    capital = c.execute('SELECT COALESCE(SUM(capital+gracia),0) FROM VentaCredito WHERE cliente=? AND moneda=? AND fecha<=?', (cl, currency, end)).fetchone()[0]
    settled = c.execute('SELECT COALESCE(SUM(o.capital),0) FROM ObligacionCobro o JOIN Pago p ON p.obligacion=o.id WHERE o.cliente=? AND o.moneda=? AND p.fecha<=?', (cl, currency, day.isoformat())).fetchone()[0]
    return max(0, capital - settled)
