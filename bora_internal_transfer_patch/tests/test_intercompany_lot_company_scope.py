# -*- coding: utf-8 -*-

from odoo.addons.sale_purchase_inter_company_rules.tests.common import TestInterCompanyRulesCommonSOPO
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestIntercompanyLotCompanyScope(TestInterCompanyRulesCommonSOPO):
    """Verify multi-company stock.lot lookup/creation for shared products."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.shared_serial_product = cls.env['product.product'].create({
            'name': 'Shared Serial Phone',
            'is_storable': True,
            'tracking': 'serial',
            'company_id': False,
        })

    def test_01_prepare_new_lot_vals_scopes_shared_product_to_company(self):
        """New lots created for shared products get move line's company_id so other companies do not collide."""
        wh_a = self.env['stock.warehouse'].search([('company_id', '=', self.company_a.id)], limit=1)
        wh_b = self.env['stock.warehouse'].search([('company_id', '=', self.company_b.id)], limit=1)
        supplier_loc = self.env.ref('stock.stock_location_suppliers')

        # Company B already owns serial SN-SHARED-001
        self.env['stock.lot'].sudo().create({
            'name': 'SN-SHARED-001',
            'product_id': self.shared_serial_product.id,
            'company_id': self.company_b.id,
        })

        picking_a = self.env['stock.picking'].with_company(self.company_a).create({
            'picking_type_id': wh_a.in_type_id.id,
            'location_id': supplier_loc.id,
            'location_dest_id': wh_a.lot_stock_id.id,
            'company_id': self.company_a.id,
        })
        move_a = self.env['stock.move'].with_company(self.company_a).create({
            'name': self.shared_serial_product.name,
            'product_id': self.shared_serial_product.id,
            'product_uom_qty': 1.0,
            'product_uom': self.shared_serial_product.uom_id.id,
            'picking_id': picking_a.id,
            'location_id': supplier_loc.id,
            'location_dest_id': wh_a.lot_stock_id.id,
            'company_id': self.company_a.id,
        })
        picking_a.action_confirm()
        ml_a = self.env['stock.move.line'].with_company(self.company_a).create({
            'move_id': move_a.id,
            'picking_id': picking_a.id,
            'product_id': self.shared_serial_product.id,
            'product_uom_id': self.shared_serial_product.uom_id.id,
            'location_id': supplier_loc.id,
            'location_dest_id': wh_a.lot_stock_id.id,
            'company_id': self.company_a.id,
            'quantity': 1.0,
            'picked': True,
            'lot_name': 'SN-SHARED-001',
        })
        lot_vals = ml_a._prepare_new_lot_vals()
        self.assertEqual(lot_vals.get('company_id'), self.company_a.id)
        picking_a.with_context(skip_imei_lot_validation=True).button_validate()
        self.assertEqual(ml_a.lot_id.company_id, self.company_a)
        self.assertTrue(wh_b)

    def test_02_copy_move_lines_reuses_companyless_lot(self):
        """Inter-company lot sync reuses an existing company_id=False lot instead of creating a conflicting company lot."""
        wh_a = self.env['stock.warehouse'].search([('company_id', '=', self.company_a.id)], limit=1)
        wh_b = self.env['stock.warehouse'].search([('company_id', '=', self.company_b.id)], limit=1)
        interco_loc = self.env.ref('stock.stock_location_inter_company')

        existing_lot = self.env['stock.lot'].sudo().create({
            'name': 'SN-LEGACY-001',
            'product_id': self.shared_serial_product.id,
            'company_id': False,
        })

        delivery_b = self.env['stock.picking'].with_company(self.company_b).create({
            'picking_type_id': wh_b.out_type_id.id,
            'location_id': wh_b.lot_stock_id.id,
            'location_dest_id': interco_loc.id,
            'company_id': self.company_b.id,
        })
        move_b = self.env['stock.move'].with_company(self.company_b).create({
            'name': self.shared_serial_product.name,
            'product_id': self.shared_serial_product.id,
            'product_uom_qty': 1.0,
            'product_uom': self.shared_serial_product.uom_id.id,
            'picking_id': delivery_b.id,
            'location_id': wh_b.lot_stock_id.id,
            'location_dest_id': interco_loc.id,
            'company_id': self.company_b.id,
        })
        self.env['stock.move.line'].with_company(self.company_b).create({
            'move_id': move_b.id,
            'picking_id': delivery_b.id,
            'product_id': self.shared_serial_product.id,
            'product_uom_id': self.shared_serial_product.uom_id.id,
            'location_id': wh_b.lot_stock_id.id,
            'location_dest_id': interco_loc.id,
            'company_id': self.company_b.id,
            'quantity': 1.0,
            'lot_id': existing_lot.id,
            'lot_name': existing_lot.name,
        })

        receipt_a = self.env['stock.picking'].with_company(self.company_a).create({
            'picking_type_id': wh_a.in_type_id.id,
            'location_id': interco_loc.id,
            'location_dest_id': wh_a.lot_stock_id.id,
            'company_id': self.company_a.id,
        })
        self.env['stock.move'].with_company(self.company_a).create({
            'name': self.shared_serial_product.name,
            'product_id': self.shared_serial_product.id,
            'product_uom_qty': 1.0,
            'product_uom': self.shared_serial_product.uom_id.id,
            'picking_id': receipt_a.id,
            'location_id': interco_loc.id,
            'location_dest_id': wh_a.lot_stock_id.id,
            'company_id': self.company_a.id,
        })

        delivery_b._ks_copy_move_lines_to_receipt(receipt_a, self.company_a)
        self.assertEqual(receipt_a.move_line_ids.lot_id, existing_lot)

    def test_03_create_lot_ids_from_move_line_vals_scopes_company(self):
        """_create_lot_ids_from_move_line_vals scopes new lots on shared products to the move company."""
        self.env['stock.lot'].sudo().create({
            'name': 'SN-BATCH-001',
            'product_id': self.shared_serial_product.id,
            'company_id': self.company_b.id,
        })
        vals_list = [{'lot_name': 'SN-BATCH-001', 'quantity': 1.0}]
        self.env['stock.move'].with_company(self.company_a)._create_lot_ids_from_move_line_vals(
            vals_list, self.shared_serial_product.id, self.company_a.id
        )
        lot_a = self.env['stock.lot'].browse(vals_list[0]['lot_id'])
        self.assertEqual(lot_a.company_id, self.company_a)
