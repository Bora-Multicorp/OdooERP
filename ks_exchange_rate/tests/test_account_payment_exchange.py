# -*- coding: utf-8 -*-

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAccountPaymentExchange(TransactionCase):
    """Test editable Exchanged Currency Amount and reverse amount calculation on account.payment."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.aed = cls.env['res.currency'].search([('name', '=', 'AED')], limit=1)
        if not cls.aed:
            cls.aed = cls.env['res.currency'].create({
                'name': 'AED',
                'symbol': 'AED',
                'rounding': 0.01,
            })
        cls.aed.active = True
        cls.company.currency_id = cls.aed

        cls.usd = cls.env['res.currency'].search([('name', '=', 'USD')], limit=1)
        if not cls.usd:
            cls.usd = cls.env['res.currency'].create({
                'name': 'USD',
                'symbol': '$',
                'rounding': 0.01,
            })
        cls.usd.active = True

        cls.today = fields.Date.today()
        # 1 AED = 0.25 USD => 1 USD = 4.00 AED
        cls.env['res.currency.rate'].search([
            ('currency_id', '=', cls.usd.id),
            ('company_id', '=', cls.company.id),
            ('name', '=', cls.today),
        ]).unlink()
        cls.env['res.currency.rate'].create({
            'currency_id': cls.usd.id,
            'company_id': cls.company.id,
            'name': cls.today,
            'rate': 0.25,
        })

        cls.bank_journal_aed = cls.env['account.journal'].search([
            ('company_id', '=', cls.company.id),
            ('type', '=', 'bank'),
            ('currency_id', 'in', (False, cls.aed.id)),
        ], limit=1)
        if not cls.bank_journal_aed:
            cls.bank_journal_aed = cls.env['account.journal'].create({
                'name': 'ADCB Bank - AED',
                'type': 'bank',
                'code': 'ADCB',
                'company_id': cls.company.id,
            })

        cls.partner = cls.env['res.partner'].create({
            'name': 'Test Contra Partner',
            'is_company': True,
        })

    def test_01_form_reverse_calculate_from_exchanged_amount(self):
        """Changing currency from AED to USD lets user edit exchanged_amount and reverse-calculates amount."""
        with Form(self.env['account.payment'].with_context(
            default_payment_type='inbound',
            default_partner_type='customer',
        )) as form:
            form.partner_id = self.partner
            form.journal_id = self.bank_journal_aed
            form.date = self.today
            form.currency_id = self.usd
            form.exchanged_amount = 1000.0
            self.assertAlmostEqual(form.amount, 250.0, places=2)
            self.assertAlmostEqual(form.exchanged_amount, 1000.0, places=2)
        payment = form.save()
        self.assertAlmostEqual(payment.amount, 250.0, places=2)
        self.assertAlmostEqual(payment.exchanged_amount, 1000.0, places=2)

    def test_02_precision_preserved_when_reverse_calculating(self):
        """User-entered exchanged_amount is not overwritten by 2-decimal rounding of amount."""
        # 1 USD = 3.6725 AED => 1000 AED -> 272.29 USD; 272.29 * 3.6725 = 999.99 != 1000.00
        self.env['res.currency.rate'].search([
            ('currency_id', '=', self.usd.id),
            ('company_id', '=', self.company.id),
            ('name', '=', self.today),
        ]).write({'rate': 1.0 / 3.6725})

        with Form(self.env['account.payment'].with_context(
            default_payment_type='inbound',
            default_partner_type='customer',
        )) as form:
            form.partner_id = self.partner
            form.journal_id = self.bank_journal_aed
            form.date = self.today
            form.currency_id = self.usd
            form.exchanged_amount = 1000.0
            self.assertAlmostEqual(form.amount, 272.29, places=2)
            self.assertAlmostEqual(form.exchanged_amount, 1000.0, places=2)
        payment = form.save()
        self.assertAlmostEqual(payment.amount, 272.29, places=2)
        self.assertAlmostEqual(payment.exchanged_amount, 1000.0, places=2)

    def test_03_usd_posting_uses_exchanged_amount_and_aed_uses_amount(self):
        """USD payments post company-currency Debit/Credit with exchanged_amount; AED payments post with amount."""
        # 1) USD entry with manual/exact exchanged_amount = 1000.00 AED (system rate is 4.0 -> 250 USD,
        #    override with manual rate or rounding difference: amount=272.29 USD, exchanged_amount=1000.00 AED).
        usd_payment = self.env['account.payment'].create({
            'payment_type': 'outbound',
            'partner_type': 'supplier',
            'partner_id': self.partner.id,
            'journal_id': self.bank_journal_aed.id,
            'date': self.today,
            'currency_id': self.usd.id,
            'is_exchange': True,
            'rate': 3.6725,
            'exchanged_amount': 1000.0,
        })
        self.assertAlmostEqual(usd_payment.amount, 272.29, places=2)
        self.assertAlmostEqual(usd_payment.amount_company_currency_signed, -1000.0, places=2)
        usd_payment.action_post()
        self.assertTrue(usd_payment.move_id)
        liquidity_lines, counterpart_lines, _writeoff = usd_payment._seek_for_lines()
        self.assertAlmostEqual(sum(liquidity_lines.mapped('amount_currency')), -272.29, places=2)
        self.assertAlmostEqual(sum(liquidity_lines.mapped('balance')), -1000.0, places=2)
        self.assertAlmostEqual(sum(counterpart_lines.mapped('balance')), 1000.0, places=2)

        # 2) AED entry posts with `amount` field as per standard process.
        aed_payment = self.env['account.payment'].create({
            'payment_type': 'outbound',
            'partner_type': 'supplier',
            'partner_id': self.partner.id,
            'journal_id': self.bank_journal_aed.id,
            'date': self.today,
            'currency_id': self.aed.id,
            'amount': 5000.0,
        })
        aed_payment.action_post()
        self.assertTrue(aed_payment.move_id)
        liquidity_lines, counterpart_lines, _writeoff = aed_payment._seek_for_lines()
        self.assertAlmostEqual(sum(liquidity_lines.mapped('balance')), -5000.0, places=2)
        self.assertAlmostEqual(sum(counterpart_lines.mapped('balance')), 5000.0, places=2)

    def test_04_negative_exchanged_amount_rejected(self):
        """Negative exchanged_amount raises ValidationError."""
        payment = self.env['account.payment'].create({
            'payment_type': 'inbound',
            'partner_type': 'customer',
            'partner_id': self.partner.id,
            'journal_id': self.bank_journal_aed.id,
            'date': self.today,
            'currency_id': self.usd.id,
            'amount': 100.0,
        })
        with self.assertRaises(ValidationError):
            payment.write({'exchanged_amount': -50.0})
