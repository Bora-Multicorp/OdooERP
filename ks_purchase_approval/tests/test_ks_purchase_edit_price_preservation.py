# -*- coding: utf-8 -*-
from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestKsPurchaseEditPricePreservation(TransactionCase):
    """Verify PO price preservation and line deletion during approved edits."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'Edit Price Test Company'})
        purchase_user_group = cls.env.ref('purchase.group_purchase_user')
        purchase_manager_group = cls.env.ref('purchase.group_purchase_manager')

        cls.pm1 = cls.env['res.users'].create({
            'name': 'Edit Test PM1',
            'login': 'edit_test_pm1',
            'email': 'edit_test_pm1@test.com',
            'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'groups_id': [(6, 0, [purchase_manager_group.id])],
        })
        cls.normal_user = cls.env['res.users'].create({
            'name': 'Edit Test Normal User',
            'login': 'edit_test_normal',
            'email': 'edit_test_normal@test.com',
            'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'groups_id': [(6, 0, [purchase_user_group.id])],
        })

        existing_cfg = cls.env['ks.purchase.approval.config'].sudo().search([('active', '=', True)])
        existing_cfg.write({'active': False})
        cls.config = cls.env['ks.purchase.approval.config'].create({
            'name': 'Edit Test Approval Config',
            'ks_approval_mode': 'single',
            'ks_approver_1_ids': [(6, 0, [cls.pm1.id])],
            'active': True,
        })

        cls.vendor = cls.env['res.partner'].create({
            'name': 'Test Mobile Vendor',
            'supplier_rank': 1,
            'company_id': cls.company.id,
        })
        cls.product = cls.env['product.product'].create({
            'name': 'APPLE IPHONE 15 TEST',
            'type': 'consu',
            'purchase_ok': True,
            'standard_price': 50000.0,
        })
        # Purchase tab history recorded from a previous PO (e.g. 54237.29)
        cls.env['product.supplierinfo'].create({
            'partner_id': cls.vendor.id,
            'product_tmpl_id': cls.product.product_tmpl_id.id,
            'min_qty': 1.0,
            'price': 54237.29,
            'currency_id': cls.company.currency_id.id,
        })

    def _create_and_confirm_po(self, price_unit=8000.0, qty=10.0):
        po = self.env['purchase.order'].with_user(self.normal_user).with_company(self.company).create({
            'partner_id': self.vendor.id,
            'company_id': self.company.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'name': self.product.name,
                'product_qty': qty,
                'product_uom': self.product.uom_po_id.id,
                'price_unit': price_unit,
                'date_planned': fields.Datetime.now(),
            })],
        })
        po.with_user(self.normal_user)._ks_send_to_pending_approval(self.pm1.id, False)
        po.with_user(self.pm1).ks_do_approve('Approved for test')
        return po

    def _approve_edit_request(self, po):
        po.with_user(self.normal_user).write({'ks_edit_pm1_id': self.pm1.id})
        po.with_user(self.normal_user).ks_do_request_edit('Need to adjust qty and rate')
        po.with_user(self.pm1)._ks_do_approve_edit_with_reason('Approved edit', self.pm1)
        return po

    def test_01_case2_edit_qty_and_price_preserves_manual_price(self):
        """Case 2: Changing qty and/or price on an edit-approved PO keeps manual price instead of supplierinfo."""
        po = self._create_and_confirm_po(price_unit=8000.0, qty=10.0)
        self._approve_edit_request(po)

        po_user = po.with_user(self.normal_user).with_company(self.company)
        self.assertFalse(po_user._is_readonly())
        line = po_user.order_line[0]

        # Simulate changing quantity first on existing confirmed line
        spec = {
            'product_id': {},
            'product_uom': {},
            'product_qty': {},
            'price_unit': {},
            'ks_is_manual_price': {},
            'ks_computed_price_unit': {},
            'order_id': {'fields': {'partner_id': {}, 'company_id': {}, 'state': {}}},
        }
        vals = {
            'product_id': self.product.id,
            'product_uom': line.product_uom.id,
            'product_qty': 15.0,
            'price_unit': 8000.0,
            'ks_is_manual_price': line.ks_is_manual_price,
            'ks_computed_price_unit': line.ks_computed_price_unit,
            'order_id': po_user.id,
        }
        res_qty = line.onchange(vals, ['product_qty'], spec)
        # Price must NOT snap back to 54237.29 from Purchase tab
        self.assertNotIn('price_unit', res_qty.get('value', {}))

        # Simulate changing price to 8888 then changing qty to 20
        vals['price_unit'] = 8888.0
        res_price = line.onchange(vals, ['price_unit'], spec)
        self.assertTrue(res_price.get('value', {}).get('ks_is_manual_price'))
        vals['ks_is_manual_price'] = True
        vals['product_qty'] = 20.0
        res_qty2 = line.onchange(vals, ['product_qty'], spec)
        self.assertNotIn('price_unit', res_qty2.get('value', {}))

        line.write({'product_qty': 20.0, 'price_unit': 8888.0})
        self.assertAlmostEqual(line.product_qty, 20.0, places=2)
        self.assertAlmostEqual(line.price_unit, 8888.0, places=2)

    def test_02_case1_delete_line_and_add_same_product_with_custom_price(self):
        """Case 1: Deleting original unreceived/unbilled line and adding same product keeps custom price 8888."""
        po = self._create_and_confirm_po(price_unit=8000.0, qty=10.0)
        self._approve_edit_request(po)

        po_user = po.with_user(self.normal_user).with_company(self.company)
        old_line = po_user.order_line[0]

        # Simulate adding a new line: select product -> edit price -> edit qty
        line_model = self.env['purchase.order.line'].with_user(self.normal_user).with_company(self.company)
        spec = {
            'product_id': {},
            'product_uom': {},
            'product_qty': {},
            'price_unit': {},
            'ks_is_manual_price': {},
            'ks_computed_price_unit': {},
            'order_id': {},
        }
        vals = {
            'order_id': po_user.id,
            'product_id': self.product.id,
            'product_uom': False,
            'product_qty': 1.0,
            'price_unit': 0.0,
            'ks_is_manual_price': False,
            'ks_computed_price_unit': 0.0,
        }
        res_prod = line_model.onchange(vals, ['product_id'], spec)
        fetched_price = res_prod.get('value', {}).get('price_unit', 0.0)
        self.assertAlmostEqual(fetched_price, 54237.29, places=2)

        vals.update({
            'product_uom': self.product.uom_po_id.id,
            'price_unit': 8888.0,
            'ks_computed_price_unit': fetched_price,
        })
        res_price = line_model.onchange(vals, ['price_unit'], spec)
        self.assertTrue(res_price.get('value', {}).get('ks_is_manual_price'))

        vals.update({'ks_is_manual_price': True, 'product_qty': 25.0})
        res_qty = line_model.onchange(vals, ['product_qty'], spec)
        self.assertNotIn('price_unit', res_qty.get('value', {}))

        # Save: delete original line and create replacement line
        po_user.write({
            'order_line': [
                Command.delete(old_line.id),
                Command.create({
                    'product_id': self.product.id,
                    'name': self.product.name,
                    'product_qty': 25.0,
                    'product_uom': self.product.uom_po_id.id,
                    'price_unit': 8888.0,
                    'ks_is_manual_price': True,
                    'date_planned': fields.Datetime.now(),
                }),
            ]
        })
        self.assertEqual(len(po_user.order_line), 1)
        self.assertAlmostEqual(po_user.order_line[0].product_qty, 25.0, places=2)
        self.assertAlmostEqual(po_user.order_line[0].price_unit, 8888.0, places=2)

    def test_03_cannot_delete_line_without_edit_approval(self):
        """Normal user cannot delete confirmed PO line without edit approval."""
        po = self._create_and_confirm_po(price_unit=8000.0, qty=10.0)
        with self.assertRaises(UserError):
            po.order_line.with_user(self.normal_user).unlink()
