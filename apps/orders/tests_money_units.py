# -*- coding: utf-8 -*-
from decimal import Decimal
from django.test import SimpleTestCase

from utils.money_units import q1, format_q1


class MoneyUnitsQ1Test(SimpleTestCase):
    def test_half_up(self):
        self.assertEqual(q1('1.14'), Decimal('1.1'))
        self.assertEqual(q1('1.15'), Decimal('1.2'))
        self.assertEqual(q1(1.25), Decimal('1.3'))

    def test_none_and_empty(self):
        self.assertEqual(q1(None), Decimal('0.0'))
        self.assertEqual(q1(''), Decimal('0.0'))

    def test_format(self):
        self.assertEqual(format_q1('12.34'), '12.3')
        self.assertEqual(format_q1('12.35'), '12.4')
