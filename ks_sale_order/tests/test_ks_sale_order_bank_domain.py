# -*- coding: utf-8 -*-
from odoo.tests.common import TransactionCase


class TestSaleOrderBankDomain(TransactionCase):
    """Test ks_bank_id comodel (res.partner.bank) and domain filtering by customer type."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.country_in = cls.env.ref('base.in')
        cls.country_ae = cls.env.ref('base.ae')
        cls.country_hk = cls.env.ref('base.hk')
        cls.country_us = cls.env.ref('base.us')
        cls.currency_usd = cls.env.ref('base.USD')

        cls.company_in = cls.env['res.company'].create({
            'name': 'Bora Exim Test',
            'country_id': cls.country_in.id,
        })
        cls.company_dubai = cls.env['res.company'].create({
            'name': 'Ayaan Impex LLC-T Test',
            'country_id': cls.country_ae.id,
        })
        cls.company_dubai.partner_id.write({'company_id': cls.company_in.id})

        cls.bank_hdfc = cls.env['res.bank'].create({
            'name': 'HDFC BANK TEST',
            'bic': 'HDFCINBB',
            'ifsc_code': 'HDFC0000104',
        })
        cls.bank_adcb = cls.env['res.bank'].create({
            'name': 'ABUDHABI COMML.BANK',
            'bic': '1385975492',
        })

        # Own company INR bank account
        cls.own_bank_acc = cls.env['res.partner.bank'].create({
            'acc_number': '111122223333',
            'bank_id': cls.bank_hdfc.id,
            'partner_id': cls.company_in.partner_id.id,
            'allow_out_payment': True,
        })

        # Dubai sister company bank account scoped to Bora Exim company
        cls.dubai_company_bank_acc = cls.env['res.partner.bank'].create({
            'acc_number': '13859754920002',
            'bank_id': cls.bank_adcb.id,
            'partner_id': cls.company_dubai.partner_id.id,
            'currency_id': cls.currency_usd.id,
            'allow_out_payment': True,
        })

        # Vendor bank account under same company (must never appear in SO bank info)
        cls.vendor = cls.env['res.partner'].create({
            'name': 'Test Vendor',
            'supplier_rank': 1,
            'company_id': cls.company_in.id,
        })
        cls.vendor_bank_acc = cls.env['res.partner.bank'].create({
            'acc_number': '999988887777',
            'bank_id': cls.bank_hdfc.id,
            'partner_id': cls.vendor.id,
        })

        cls.domestic_customer = cls.env['res.partner'].create({
            'name': 'India Customer',
            'customer_rank': 1,
            'country_id': cls.country_in.id,
        })
        cls.export_customer = cls.env['res.partner'].create({
            'name': 'US Export Customer',
            'customer_rank': 1,
            'country_id': cls.country_us.id,
        })
        cls.dubai_customer = cls.env['res.partner'].create({
            'name': 'Dubai Customer',
            'customer_rank': 1,
            'country_id': cls.country_ae.id,
            'city': 'Dubai',
        })
        cls.hk_customer = cls.env['res.partner'].create({
            'name': 'HK Customer',
            'customer_rank': 1,
            'country_id': cls.country_hk.id,
            'city': 'Hong Kong',
        })

    def test_01_ks_bank_id_comodel_is_partner_bank(self):
        field = self.env['sale.order']._fields['ks_bank_id']
        self.assertEqual(field.comodel_name, 'res.partner.bank')

    def test_02_domestic_customer_only_own_company_bank_accounts(self):
        order = self.env['sale.order'].with_company(self.company_in).create({
            'partner_id': self.domestic_customer.id,
            'company_id': self.company_in.id,
        })
        self.assertIn(self.own_bank_acc, order.ks_available_bank_ids)
        self.assertNotIn(self.dubai_company_bank_acc, order.ks_available_bank_ids)
        self.assertNotIn(self.vendor_bank_acc, order.ks_available_bank_ids)

    def test_03_export_and_dubai_hk_customers_include_expected_bank_accounts(self):
        for customer in (self.export_customer, self.dubai_customer, self.hk_customer):
            order = self.env['sale.order'].with_company(self.company_in).create({
                'partner_id': customer.id,
                'company_id': self.company_in.id,
            })
            self.assertIn(self.own_bank_acc, order.ks_available_bank_ids)
            self.assertIn(self.dubai_company_bank_acc, order.ks_available_bank_ids)
            self.assertNotIn(self.vendor_bank_acc, order.ks_available_bank_ids)

    def test_04_onchange_clears_invalid_bank_and_prepare_invoice_copies(self):
        order = self.env['sale.order'].with_company(self.company_in).create({
            'partner_id': self.dubai_customer.id,
            'company_id': self.company_in.id,
            'ks_bank_id': self.dubai_company_bank_acc.id,
        })
        inv_vals = order._prepare_invoice()
        self.assertEqual(inv_vals.get('ks_bank_id'), self.dubai_company_bank_acc.id)

        order.partner_id = self.domestic_customer
        order._compute_ks_available_bank_ids()
        order._onchange_clear_invalid_ks_bank_id()
        self.assertFalse(order.ks_bank_id)

    def test_05_branch_only_user_new_quotation_no_res_company_access_error(self):
        """Branch-only users must not hit res.company read AccessError on new quotation."""
        branch_company = self.env['res.company'].create({
            'name': 'BORA TECHNOVATION PRIVATE LIMITED - Branch Test',
            'parent_id': self.company_in.id,
            'country_id': self.country_in.id,
        })
        shared_parent_bank_acc = self.env['res.partner.bank'].create({
            'acc_number': '444455556666',
            'bank_id': self.bank_hdfc.id,
            'partner_id': self.company_in.partner_id.id,
            'company_id': False,
        })
        branch_user = self.env['res.users'].create({
            'name': 'Branch Sales User',
            'login': 'branch_sales_user_test',
            'company_id': branch_company.id,
            'company_ids': [(6, 0, [branch_company.id])],
            'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('sales_team.group_sale_salesman').id,
            ])],
        })
        SaleOrder = self.env['sale.order'].with_user(branch_user).with_company(branch_company)
        new_order = SaleOrder.new({
            'company_id': branch_company.id,
            'partner_id': self.domestic_customer.id,
        })
        new_order._compute_ks_available_bank_ids()
        self.assertIn(shared_parent_bank_acc, new_order.ks_available_bank_ids)
