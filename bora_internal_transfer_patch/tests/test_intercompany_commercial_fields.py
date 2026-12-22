# -*- coding: utf-8 -*-

from odoo.addons.sale_purchase_inter_company_rules.tests.common import TestInterCompanyRulesCommonSOPO
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestIntercompanyCommercialFields(TestInterCompanyRulesCommonSOPO):
    """Verify incoterm, incoterm_location, and payment_term_id sync across inter-company orders."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.incoterm_cif = cls.env['account.incoterms'].search([('code', '=', 'CIF')], limit=1)
        if not cls.incoterm_cif:
            cls.incoterm_cif = cls.env['account.incoterms'].create({
                'name': 'Cost, Insurance and Freight',
                'code': 'CIF',
            })
        cls.shared_payment_term = cls.env['account.payment.term'].create({
            'name': 'Intercompany Net 45',
            'company_id': False,
        })
        cls.default_partner_term = cls.env['account.payment.term'].create({
            'name': 'Partner Default Net 15',
            'company_id': False,
        })
        cls.company_a.partner_id.with_company(cls.company_b).write({
            'property_payment_term_id': cls.default_partner_term.id,
            'property_supplier_payment_term_id': cls.default_partner_term.id,
        })

    def test_01_po_to_so_copies_incoterms_and_payment_terms(self):
        """Approving an inter-company PO copies incoterm, incoterm_location, and payment_term_id to the SO."""
        self.company_b.write({'intercompany_generate_sales_orders': True})

        po = self.env['purchase.order'].with_company(self.company_a).create({
            'partner_id': self.company_b.partner_id.id,
            'company_id': self.company_a.id,
            'incoterm_id': self.incoterm_cif.id,
            'incoterm_location': 'Delhi ICD',
            'payment_term_id': self.shared_payment_term.id,
            'order_line': [(0, 0, {
                'name': 'Service',
                'product_id': self.product_consultant.id,
                'product_qty': 1.0,
                'price_unit': 100.0,
            })],
        })
        po.button_confirm()
        if po.state != 'purchase':
            po.button_approve()

        so = self.env['sale.order'].with_company(self.company_b).search([
            ('auto_purchase_order_id', '=', po.id),
            ('company_id', '=', self.company_b.id),
        ], limit=1)
        self.assertTrue(so, 'Expected inter-company Sale Order to be created.')
        self.assertEqual(so.incoterm, self.incoterm_cif)
        self.assertEqual(so.incoterm_location, 'Delhi ICD')
        self.assertEqual(so.payment_term_id, self.shared_payment_term)

    def test_02_so_to_po_copies_incoterms_and_payment_terms(self):
        """Confirming an inter-company SO copies incoterm, incoterm_location, and payment_term_id to the PO."""
        self.company_b.write({'intercompany_generate_purchase_orders': True})

        so = self.env['sale.order'].with_company(self.company_a).create({
            'partner_id': self.company_b.partner_id.id,
            'company_id': self.company_a.id,
            'incoterm': self.incoterm_cif.id,
            'incoterm_location': 'Dubai Jebel Ali',
            'payment_term_id': self.shared_payment_term.id,
            'order_line': [(0, 0, {
                'name': 'Service',
                'product_id': self.product_consultant.id,
                'product_uom_qty': 1.0,
                'price_unit': 100.0,
            })],
        })
        so.with_company(self.company_a).action_confirm()

        po = self.env['purchase.order'].with_company(self.company_b).search([
            ('auto_sale_order_id', '=', so.id),
            ('company_id', '=', self.company_b.id),
        ], limit=1)
        self.assertTrue(po, 'Expected inter-company Purchase Order to be created.')
        self.assertEqual(po.incoterm_id, self.incoterm_cif)
        self.assertEqual(po.incoterm_location, 'Dubai Jebel Ali')
        self.assertEqual(po.payment_term_id, self.shared_payment_term)

    def test_03_company_specific_payment_term_resolution(self):
        """Company-specific payment terms resolve by name in target company or fall back cleanly."""
        term_a = self.env['account.payment.term'].create({
            'name': 'Custom 60 Days',
            'company_id': self.company_a.id,
        })
        term_b = self.env['account.payment.term'].create({
            'name': 'Custom 60 Days',
            'company_id': self.company_b.id,
        })
        term_a_only = self.env['account.payment.term'].create({
            'name': 'Company A Exclusive 90 Days',
            'company_id': self.company_a.id,
        })

        self.assertEqual(self.company_b._ks_resolve_intercompany_payment_term(term_a), term_b)
        self.assertFalse(self.company_b._ks_resolve_intercompany_payment_term(term_a_only))

    def test_04_intercompany_location_final_fallback_when_unset(self):
        """Inter-company SO lines fall back cleanly when property_stock_customer is False."""
        self.company_b.partner_id.with_company(self.company_a).write({
            'property_stock_customer': False,
        })
        shipping_partner = self.env['res.partner'].create({
            'name': 'Alternate Intercompany Delivery',
        })
        shipping_partner.with_company(self.company_a).write({
            'property_stock_customer': False,
        })
        so = self.env['sale.order'].with_company(self.company_a).create({
            'partner_id': self.company_b.partner_id.id,
            'partner_shipping_id': shipping_partner.id,
            'company_id': self.company_a.id,
            'order_line': [(0, 0, {
                'name': 'Service',
                'product_id': self.product_consultant.id,
                'product_uom_qty': 1.0,
                'price_unit': 100.0,
            })],
        })
        location = so.order_line[0]._get_location_final()
        self.assertTrue(location, 'Expected _get_location_final() to resolve a valid fallback location.')
