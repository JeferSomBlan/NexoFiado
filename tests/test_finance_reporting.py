import os
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
IMPORT_HOME = tempfile.TemporaryDirectory(prefix='nexofiado-tests-')
os.environ['NEXOFIADO_HOME'] = IMPORT_HOME.name
import app
from reporting import snapshot, client_exposure, query_day
import finance


class FinanceTests(unittest.TestCase):
    def test_day_count(self):
        for start, end, expected in [('2026-09-15', '2026-09-26', 11), ('2026-10-26', '2026-11-03', 7), ('2026-10-30', '2026-10-31', 0), ('2026-01-31', '2026-02-28', 28), ('2026-09-26', '2026-10-01', 5)]:
            with self.subTest(start=start, end=end):
                self.assertEqual(finance.days(date.fromisoformat(start), date.fromisoformat(end)), expected)

    def test_nominal_conversion(self):
        self.assertEqual(finance.effective('36', 'NOMINAL', 360, 30, 30), Decimal('.03'))

    def test_compensatory(self):
        self.assertEqual(finance.interest(12000, finance.effective('2.5', 'EFECTIVA', 30, 0, 11)), 109)

    def test_grace(self):
        self.assertEqual(finance.interest(39000, finance.effective('36', 'NOMINAL', 360, 30, 11)), 425)

    def test_french_schedule(self):
        rows = finance.schedule(39425, Decimal('.03'), 3, date(2026, 9, 26), 26)
        self.assertEqual([(r['interest'], r['principal'], r['total'], r['closing']) for r in rows], [(1183, 12755, 13938, 26670), (800, 13138, 13938, 13532), (406, 13532, 13938, 0)])
        self.assertEqual(sum(r['total'] for r in rows), 41814)

    def test_zero_rate(self):
        rows = finance.schedule(10000, Decimal('0'), 3, date(2026, 9, 26), 26)
        self.assertEqual([r['total'] for r in rows], [3333, 3333, 3334])

    def test_cut_boundary(self):
        self.assertEqual(finance.cycle('2026-09-20T17:59:59', 20, '18:00', 26)[0], date(2026, 9, 20))
        self.assertEqual(finance.cycle('2026-09-20T18:00', 20, '18:00', 26)[0], date(2026, 10, 20))

    def test_invalid_rates(self):
        for args in [('-1', 'EFECTIVA', 30, 0, 1), ('36', 'NOMINAL', 360, 7, 30), ('NaN', 'EFECTIVA', 30, 0, 1), ('2', 'EFECTIVA', 0, 0, 1)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                finance.effective(*args)

    def test_date_validation(self):
        self.assertEqual(query_day('', date(2026, 1, 1)), date(2026, 1, 1))
        self.assertEqual(query_day('03/11/2026', date.today()), date(2026, 11, 3))
        for value in ['2026-02-30', 'ayer', '30/02/2026']:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'Fecha de consulta'):
                query_day(value, date.today())


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='nexofiado-case-')
        app.DB = pathlib.Path(self.tmp.name) / 'nexofiado.db'
        shutil.copy2(ROOT / 'demo.db', app.DB)

    def tearDown(self):
        self.tmp.cleanup()

    def view(self, d, t=2, u=5):
        with app.conn() as c:
            return snapshot(c, t, u, True, date.fromisoformat(d))

    def test_before_purchase(self):
        v = self.view('2026-09-01')
        self.assertEqual(v['sales'], [])
        self.assertEqual(v['obligations'], [])
        self.assertEqual(v['used'], {})

    def test_on_purchase_date(self):
        v = self.view('2026-09-15')
        self.assertEqual(len(v['sales']), 1)
        self.assertEqual(len(v['obligations']), 3)
        self.assertEqual(v['used']['PEN'], 39425)

    def test_mora_before_due(self):
        with app.conn() as c:
            o = snapshot(c, 2, 5, True, date(2026, 10, 25))['obligations'][0]
            self.assertEqual(app.liquidation(o, date(2026, 10, 25)), (0, 0))

    def test_mora_on_due(self):
        with app.conn() as c:
            o = snapshot(c, 2, 5, True, date(2026, 10, 26))['obligations'][0]
            self.assertEqual(app.liquidation(o, date(2026, 10, 26)), (0, 0))

    def test_mora_case_b(self):
        with app.conn() as c:
            o = snapshot(c, 2, 5, True, date(2026, 11, 3))['obligations'][0]
            self.assertEqual(app.liquidation(o, date(2026, 11, 3)), (7, 128))

    def test_calendar_day_without_commercial_day(self):
        with app.conn() as c:
            o = dict(c.execute('SELECT * FROM ObligacionCobro WHERE cuota IS NOT NULL LIMIT 1').fetchone())
            o['vencimiento'] = '2026-10-30'
            self.assertEqual(app.liquidation(o, date(2026, 10, 31)), (0, 0))

    def test_payment_not_backdated_in_report(self):
        before = self.view('2026-09-30', 1, 3)
        self.assertEqual(before['obligations'][0]['pagado'], 0)
        self.assertTrue(before['obligations'][0]['_settled_now'])
        self.assertEqual(before['paid'], {})
        after = self.view('2026-10-01', 1, 3)
        self.assertEqual(after['obligations'][0]['pagado'], 1)
        self.assertEqual(after['paid']['PEN'], 12179)

    def test_before_cycle_close(self):
        v = self.view('2026-09-19', 1, 3)
        self.assertEqual(len(v['sales']), 1)
        self.assertEqual(v['obligations'], [])
        self.assertEqual(v['used']['PEN'], 12000)

    def test_historical_exposure(self):
        with app.conn() as c:
            self.assertEqual(client_exposure(c, 1, 'PEN', date(2026, 9, 1)), 0)
            self.assertEqual(client_exposure(c, 1, 'PEN', date(2026, 9, 22)), 20000)
            self.assertEqual(client_exposure(c, 1, 'PEN', date(2026, 10, 1)), 8000)

    def test_separation(self):
        with app.conn() as c:
            v = snapshot(c, 1, 5, True, date(2026, 11, 3))
            self.assertEqual(v['sales'], [])
            self.assertEqual(v['obligations'], [])

    def test_query_is_read_only(self):
        before = app.DB.read_bytes()
        for d in ['2026-09-01', '2026-09-15', '2026-10-01', '2026-11-03', '2027-01-01']:
            self.view(d)
        self.assertEqual(app.DB.read_bytes(), before)

    def test_payment_reduces_capital_not_interest(self):
        with app.conn() as c:
            o = c.execute('SELECT id FROM ObligacionCobro WHERE cuota IS NOT NULL ORDER BY id').fetchone()[0]
            app.pay(c, 2, 4, dict(id=o, fecha='2026-11-03', importe='140.66'))
        with app.conn() as c:
            self.assertEqual(client_exposure(c, 2, 'PEN', date(2026, 11, 2)), 39425)
            self.assertEqual(client_exposure(c, 2, 'PEN', date(2026, 11, 3)), 26670)

    def test_partial_payment_rejected(self):
        with app.conn() as c:
            o = c.execute('SELECT id FROM ObligacionCobro WHERE cuota IS NOT NULL ORDER BY id').fetchone()[0]
            with self.assertRaisesRegex(ValueError, 'Pago íntegro'):
                app.pay(c, 2, 4, dict(id=o, fecha='2026-11-03', importe='1'))

    def test_early_payment_rejected(self):
        with app.conn() as c:
            o = c.execute('SELECT id FROM ObligacionCobro WHERE cuota IS NOT NULL ORDER BY id').fetchone()[0]
            with self.assertRaisesRegex(ValueError, 'Prepago'):
                app.pay(c, 2, 4, dict(id=o, fecha='2026-10-25', importe='139.38'))

    def test_conditions_missing_message(self):
        with app.conn() as c, self.assertRaisesRegex(ValueError, 'condiciones de crédito vigentes'):
            app.condition(c, 2, '2025-01-01T00:00:00')

    def test_idempotent_cycle_close(self):
        with app.conn() as c:
            self.assertEqual(app.close_cycles(c, 1, 2, '2026-12-01T18:00'), 0)

    def test_credit_limit_rejected(self):
        with app.conn() as c, self.assertRaisesRegex(ValueError, 'crédito disponible'):
            app.calc_sale(c, 2, dict(cliente='2', fecha='2027-01-15T10:00', modalidad='MESES', meses='3', productos=['3'], cantidades=['10']))

    def test_wrong_store_item_rejected(self):
        with app.conn() as c, self.assertRaisesRegex(ValueError, 'no autorizado'):
            app.calc_sale(c, 2, dict(cliente='2', fecha='2027-01-15T10:00', modalidad='MESES', meses='3', productos=['1'], cantidades=['1']))

    def test_currency_is_not_merged(self):
        self.assertEqual(app.money_totals({'PEN': 100, 'USD': 200}), 'PEN 1.00<br>USD 2.00')

    def test_bad_image_rejected(self):
        with self.assertRaises(ValueError):
            app.validate_image_bytes(b'<svg onload=alert(1)></svg>')
        with self.assertRaises(ValueError):
            app.validate_image_data_uri('data:image/png;base64,not-valid')

    def test_database_integrity(self):
        with app.conn() as c:
            self.assertEqual(c.execute('pragma integrity_check').fetchone()[0], 'ok')
            self.assertEqual(c.execute('pragma foreign_key_check').fetchall(), [])


if __name__ == '__main__':
    unittest.main()
