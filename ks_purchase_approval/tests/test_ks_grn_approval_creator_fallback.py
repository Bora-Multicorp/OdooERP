# -*- coding: utf-8 -*-
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestKsGrnApprovalCreatorFallback(TransactionCase):
    """Test GRN approval routing when PO was directly confirmed by an approver."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'GRN Fallback Test Company'})
        purchase_user_group = cls.env.ref('purchase.group_purchase_user')
        purchase_manager_group = cls.env.ref('purchase.group_purchase_manager')
        stock_user_group = cls.env.ref('stock.group_stock_user')

        cls.pm1 = cls.env['res.users'].create({
            'name': 'GRN PM1',
            'login': 'grn_pm1',
            'email': 'grn_pm1@test.com',
            'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'groups_id': [(6, 0, [purchase_manager_group.id, stock_user_group.id])],
        })
        cls.pm2 = cls.env['res.users'].create({
            'name': 'GRN PM2',
            'login': 'grn_pm2',
            'email': 'grn_pm2@test.com',
            'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'groups_id': [(6, 0, [purchase_manager_group.id, stock_user_group.id])],
        })
        cls.inventory_user = cls.env['res.users'].create({
            'name': 'GRN Inventory User',
            'login': 'grn_inventory_user',
            'email': 'grn_inventory@test.com',
            'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'groups_id': [(6, 0, [purchase_user_group.id, stock_user_group.id])],
        })

        cls.env['ks.purchase.approval.config'].sudo().search([('active', '=', True)]).write({'active': False})
        cls.config = cls.env['ks.purchase.approval.config'].create({
            'name': 'GRN Fallback Test Config',
            'ks_approval_mode': 'two_way',
            'ks_approver_1_ids': [(6, 0, [cls.pm1.id])],
            'ks_approver_2_ids': [(6, 0, [cls.pm2.id])],
            'active': True,
        })

        cls.vendor = cls.env['res.partner'].create({
            'name': 'GRN Test Vendor',
            'supplier_rank': 1,
            'company_id': cls.company.id,
        })
        cls.product = cls.env['product.product'].create({
            'name': 'GRN Test Product',
            'type': 'consu',
            'is_storable': True,
            'purchase_ok': True,
        })
        cls.extra_product = cls.env['product.product'].create({
            'name': 'GRN Extra Product',
            'type': 'consu',
            'is_storable': True,
            'purchase_ok': True,
        })

    def _create_direct_po_as(self, creator_user):
        po = self.env['purchase.order'].with_user(creator_user).with_company(self.company).create({
            'partner_id': self.vendor.id,
            'company_id': self.company.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'name': self.product.name,
                'product_qty': 10.0,
                'product_uom': self.product.uom_po_id.id,
                'price_unit': 100.0,
                'date_planned': fields.Datetime.now(),
            })],
        })
        po.with_user(creator_user).button_confirm()
        return po

    def test_01_direct_confirmed_po_routes_grn_approval_to_po_creator(self):
        """Over-receipt on directly confirmed PO routes GRN approval to PO creator who is an approver."""
        po = self._create_direct_po_as(self.pm1)
        self.assertEqual(po.state, 'purchase')
        self.assertFalse(po.ks_approver_1_id)

        picking = po.picking_ids[:1]
        self.assertTrue(picking)

        # Simulate existing PO with no approvers and inventory user adding extra quantity
        move = picking.move_ids[:1]
        move.with_user(self.inventory_user).write({'quantity': 15.0})

        picking_inv = picking.with_user(self.inventory_user)
        with self.assertRaises(UserError):
            picking_inv.button_validate()

        self.assertEqual(picking.ks_grn_approval_state, 'pending_approval')

        # PO creator (PM1) sees Approve/Reject buttons, other approver (PM2) does not
        self.assertTrue(picking.with_user(self.pm1).ks_grn_show_approve_button)
        self.assertTrue(picking.with_user(self.pm1).ks_grn_show_reject_button)
        self.assertFalse(picking.with_user(self.pm2).ks_grn_show_approve_button)

        # PM1 approves -> immediately approved (single fallback approver even in two_way mode)
        picking.with_user(self.pm1)._ks_grn_do_approve('Approved extra qty')
        self.assertEqual(picking.ks_grn_approval_state, 'approved')

    def test_02_direct_confirmed_by_pm2_creator_rejects_grn(self):
        """PO created by PM2 (Approver 2 list) routes GRN approval/rejection to PM2."""
        po = self._create_direct_po_as(self.pm2)
        picking = po.picking_ids[:1]

        # Add a new product not on PO
        self.env['stock.move'].with_user(self.inventory_user).create({
            'name': self.extra_product.name,
            'product_id': self.extra_product.id,
            'product_uom_qty': 1.0,
            'product_uom': self.extra_product.uom_id.id,
            'picking_id': picking.id,
            'location_id': picking.location_id.id,
            'location_dest_id': picking.location_dest_id.id,
        })

        with self.assertRaises(UserError):
            picking.with_user(self.inventory_user).button_validate()

        self.assertEqual(picking.ks_grn_approval_state, 'pending_approval')
        self.assertTrue(picking.with_user(self.pm2).ks_grn_show_approve_button)
        self.assertFalse(picking.with_user(self.pm1).ks_grn_show_approve_button)

        picking.with_user(self.pm2)._ks_grn_do_reject('Unexpected item')
        self.assertEqual(picking.ks_grn_approval_state, 'rejected')
