# -*- coding: utf-8 -*-
from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPartnerBankPayment(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_1 = cls.env.company
        cls.company_2 = cls.env['res.company'].create({'name': 'Test Payment Company 2'})

        cls.acc_user_group = cls.env.ref('account.group_account_invoice')
        cls.pay_access_group = cls.env.ref('ks_payment_access_control.group_ks_payment_access')
        cls.validate_bank_group = cls.env.ref('account.group_validate_bank_account')

        cls.user = cls.env['res.users'].create({
            'name': 'Payment Bank Test User',
            'login': 'pay_bank_test_user',
            'email': 'pay_bank_test@example.com',
            'company_id': cls.company_1.id,
            'company_ids': [(6, 0, [cls.company_1.id, cls.company_2.id])],
            'groups_id': [(6, 0, [
                cls.acc_user_group.id,
                cls.pay_access_group.id,
                cls.validate_bank_group.id,
            ])],
        })

        cls.bank_a = cls.env['res.bank'].create({
            'name': 'Test Bank A',
            'bic': 'TSTA0000001',
            'ifsc_code': 'TSTA0000001',
        })

        cls.vendor = cls.env['res.partner'].create({
            'name': 'Multi-Company Bank Vendor',
            'is_company': True,
            'supplier_rank': 1,
            'company_id': cls.company_1.id,
        })
        if 'company_ids' in cls.vendor._fields:
            cls.vendor.write({'company_ids': [(6, 0, [cls.company_1.id, cls.company_2.id])]})

        cls.trusted_bank = cls.env['res.partner.bank'].with_user(cls.user).with_context(
            ks_approve_bank_trust=True
        ).create({
            'partner_id': cls.vendor.id,
            'bank_id': cls.bank_a.id,
            'acc_number': '111222333444',
            'allow_out_payment': True,
        })
        cls.untrusted_bank = cls.env['res.partner.bank'].with_user(cls.user).create({
            'partner_id': cls.vendor.id,
            'bank_id': cls.bank_a.id,
            'acc_number': '999888777666',
            'allow_out_payment': False,
        })

        cls.journal_c2 = cls.env['account.journal'].search([
            ('company_id', '=', cls.company_2.id),
            ('type', 'in', ('bank', 'cash')),
        ], limit=1)
        if not cls.journal_c2:
            cls.journal_c2 = cls.env['account.journal'].create({
                'name': 'Company 2 Bank',
                'type': 'bank',
                'code': 'C2BK',
                'company_id': cls.company_2.id,
            })

    def test_01_only_trusted_bank_accounts_visible_and_multi_company(self):
        payment = self.env['account.payment'].with_user(self.user).with_company(self.company_2).create({
            'payment_type': 'outbound',
            'partner_type': 'supplier',
            'partner_id': self.vendor.id,
            'amount': 500.0,
            'date': fields.Date.today(),
            'company_id': self.company_2.id,
            'journal_id': self.journal_c2.id,
        })
        self.assertIn(self.trusted_bank, payment.available_partner_bank_ids)
        self.assertNotIn(self.untrusted_bank, payment.available_partner_bank_ids)
        self.assertEqual(payment.partner_bank_id, self.trusted_bank)

        # Posting must succeed without raising check_company error on account.move.partner_bank_id
        payment.with_context(skip_payment_approval=True).action_post()
        self.assertIn(payment.state, ('in_process', 'paid'))
        self.assertEqual(payment.move_id.partner_bank_id, self.trusted_bank)

    def test_02_untrust_hides_bank_on_draft_payment(self):
        payment = self.env['account.payment'].with_user(self.user).with_company(self.company_2).create({
            'payment_type': 'outbound',
            'partner_type': 'supplier',
            'partner_id': self.vendor.id,
            'amount': 500.0,
            'date': fields.Date.today(),
            'company_id': self.company_2.id,
            'journal_id': self.journal_c2.id,
        })
        self.assertEqual(payment.partner_bank_id, self.trusted_bank)

        self.trusted_bank.with_user(self.user).write({'allow_out_payment': False})
        payment.invalidate_recordset()
        self.assertNotIn(self.trusted_bank, payment.available_partner_bank_ids)
        self.assertFalse(payment.partner_bank_id)

    def test_03_branch_only_user_create_payment_without_company_access_error(self):
        branch_company = self.env['res.company'].create({
            'name': 'Test Payment Branch',
            'parent_id': self.company_2.id,
        })
        branch_user = self.env['res.users'].create({
            'name': 'Branch Only Payment User',
            'login': 'branch_pay_user',
            'email': 'branch_pay@example.com',
            'company_id': branch_company.id,
            'company_ids': [(6, 0, [branch_company.id])],
            'groups_id': [(6, 0, [
                self.acc_user_group.id,
                self.pay_access_group.id,
            ])],
        })
        if 'company_ids' in self.vendor._fields:
            self.vendor.write({'company_ids': [(4, branch_company.id)]})

        payment_model = self.env['account.payment'].with_user(branch_user).with_company(branch_company)
        defaults = payment_model.default_get(['company_id', 'journal_id', 'currency_id'])
        self.assertEqual(defaults.get('journal_id'), self.journal_c2.id)

        payment = payment_model.create({
            'payment_type': 'outbound',
            'partner_type': 'supplier',
            'partner_id': self.vendor.id,
            'amount': 34.0,
            'date': fields.Date.today(),
            'company_id': branch_company.id,
        })
        self.assertEqual(payment.company_id, branch_company)
        self.assertEqual(payment.journal_id, self.journal_c2)
        self.assertTrue(payment.currency_id)
