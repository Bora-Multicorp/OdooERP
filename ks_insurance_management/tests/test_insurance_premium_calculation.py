# -*- coding: utf-8 -*-

from datetime import date, timedelta

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestInsurancePremiumCalculation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.inr = cls.env.ref('base.INR')
        cls.usd = cls.env.ref('base.USD')
        cls.category = cls.env['insurance.category'].search([], limit=1)
        if not cls.category:
            cls.category = cls.env['insurance.category'].create({'name': 'Test Category'})
        cls.ins_type = cls.env['insurance.type'].search([], limit=1)
        if not cls.ins_type:
            cls.ins_type = cls.env['insurance.type'].create({
                'name': 'Machinery Breakdown Insurance',
                'category_id': cls.category.id,
            })
        cls.ins_company = cls.env['insurance.company'].create({'name': 'United India Insurance Test'})

    def test_01_policy_premium_percentage_and_words(self):
        policy = self.env['insurance.policy'].create({
            'policy_number': 'TEST-PREM-001',
            'insurance_type_id': self.ins_type.id,
            'insurance_company_id': self.ins_company.id,
            'currency_id': self.inr.id,
            'initial_sum_insured': 5000000.0,
            'premium': 7856.0,
            'expiry_date': date.today() + timedelta(days=30),
        })
        self.assertEqual(policy.premium_percentage, 0.133)
        self.assertIn('Seven Thousand, Eight Hundred And Fifty-Six', policy.premium_words)
        self.assertIn('Fifty Lakh', policy.sum_insured_words)

    def test_02_topup_wizard_and_model_percentage(self):
        policy = self.env['insurance.policy'].create({
            'policy_number': 'TEST-TOPUP-001',
            'insurance_type_id': self.ins_type.id,
            'insurance_company_id': self.ins_company.id,
            'currency_id': self.inr.id,
            'initial_sum_insured': 4000000.0,
            'premium': 7856.0,
            'state': 'active',
            'is_paid': True,
            'expiry_date': date.today() + timedelta(days=60),
        })
        wizard = self.env['insurance.policy.payment.wizard'].new({
            'policy_id': policy.id,
            'topup_amount': 1000000.0,
            'premium': 7856.0,
        })
        self.assertEqual(wizard.new_sum_insured, 5000000.0)
        self.assertEqual(wizard.new_premium_percentage, 0.133)

        topup = self.env['insurance.topup'].create({
            'policy_id': policy.id,
            'current_sum_insured': 4000000.0,
            'amount': 1000000.0,
            'premium': 7856.0,
        })
        self.assertEqual(topup.new_premium_percentage, 0.133)

    def test_03_renew_wizard_percentage_and_words(self):
        policy = self.env['insurance.policy'].create({
            'policy_number': 'TEST-RENEW-001',
            'insurance_type_id': self.ins_type.id,
            'insurance_company_id': self.ins_company.id,
            'currency_id': self.inr.id,
            'initial_sum_insured': 5000000.0,
            'premium': 7856.0,
            'state': 'expired',
            'start_date': date.today() - timedelta(days=365),
            'expiry_date': date.today() - timedelta(days=1),
        })
        wizard = self.env['insurance.policy.renew.wizard'].with_context(
            default_policy_id=policy.id
        ).new({})
        self.assertEqual(wizard.premium_percentage, 0.133)
        self.assertIn('Seven Thousand, Eight Hundred And Fifty-Six', wizard.renewal_premium_words)
        self.assertIn('Fifty Lakh', wizard.new_sum_insured_words)
