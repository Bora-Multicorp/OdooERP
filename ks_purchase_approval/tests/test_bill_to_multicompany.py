# -*- coding: utf-8 -*-
from odoo.tests.common import TransactionCase


class TestBillToMultiCompanyAccess(TransactionCase):
    """Verify PO creation/onchange does not fail on restricted res.partner records."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'PO Test Company'})
        cls.other_company = cls.env['res.company'].create({'name': 'Other Test Company'})

        purchase_user_group = cls.env.ref('purchase.group_purchase_user')
        cls.purchase_user = cls.env['res.users'].create({
            'name': 'PO Multi-Company User',
            'login': 'po_mc_user_test',
            'email': 'po_mc_user@test.com',
            'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'groups_id': [(6, 0, [purchase_user_group.id])],
        })

        cls.vendor = cls.env['res.partner'].create({
            'name': 'PO Test Vendor',
            'supplier_rank': 1,
            'company_id': cls.company.id,
        })

    def test_01_new_po_onchange_with_restricted_warehouse_and_company_partner(self):
        """Opening a new PO succeeds when warehouse/company partners were restricted to another company."""
        partner_fields = self.env['res.partner']._fields
        wh_partner = self.env['res.partner'].create({
            'name': 'Restricted Warehouse Contact',
            'company_id': self.company.id,
        })

        self.env['stock.warehouse'].create({
            'name': 'Restricted Contact Warehouse',
            'code': 'RCWH',
            'company_id': self.company.id,
            'partner_id': wh_partner.id,
        })

        # Simulate partner later getting restricted to another company (e.g. via
        # partner company_ids edit or parent commercial_fields sync)
        if 'company_ids' in partner_fields:
            wh_partner.sudo().write({'company_ids': [(6, 0, [self.other_company.id])]})
            self.company.partner_id.sudo().write({'company_ids': [(6, 0, [self.other_company.id])]})
        else:
            wh_partner.sudo().write({'company_id': self.other_company.id})
            self.company.partner_id.sudo().write({'company_id': self.other_company.id})

        po_env = self.env['purchase.order'].with_user(self.purchase_user).with_context(
            allowed_company_ids=[self.company.id]
        )
        res = po_env.onchange({}, [], {
            'company_id': {'fields': {'display_name': {}}},
            'picking_type_id': {'fields': {'display_name': {}}},
            'bill_to_id': {'fields': {'display_name': {}}},
            'bill_to_partner_ids': {'fields': {'id': {}}},
            'ks_zone': {},
        })

        linked_ids = [cmd[1] for cmd in res['value'].get('bill_to_partner_ids', []) if len(cmd) > 1]
        self.assertIn(wh_partner.id, linked_ids)
        self.assertIn(self.company.partner_id.id, linked_ids)

        # Simulate RecordSnapshot reading active/display_name on all returned Bill To partners
        self.env['res.partner'].with_user(self.purchase_user).with_context(
            allowed_company_ids=[self.company.id]
        ).browse(linked_ids).read(['active', 'display_name'])

        # Creating the PO as the user must also succeed
        po = po_env.create({
            'partner_id': self.vendor.id,
            'company_id': self.company.id,
            'bill_to_id': wh_partner.id,
        })
        self.assertEqual(po.bill_to_id, wh_partner)
