# -*- coding: utf-8 -*-
from odoo import Command, fields
from odoo.tests.common import TransactionCase


class TestPurchaseGstCalculation(TransactionCase):
    """Verify Indian GST (CGST/SGST vs IGST) calculation on Purchase Orders."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.country_in = cls.env.ref('base.in')
        cls.country_us = cls.env.ref('base.us')
        cls.state_dl = cls.env.ref('base.state_in_dl')
        cls.state_hr = cls.env.ref('base.state_in_hr')
        cls.state_mh = cls.env.ref('base.state_in_mh')

        # Parent Indian company in Maharashtra
        cls.parent_company = cls.env['res.company'].create({
            'name': 'Bora Exim Private Limited',
            'country_id': cls.country_in.id,
            'state_id': cls.state_mh.id,
        })
        cls.env['account.chart.template'].try_loading(
            'in', company=cls.parent_company, install_demo=False
        )

        # Branch Indian company in Delhi
        cls.branch_delhi = cls.env['res.company'].create({
            'name': 'Bora Exim Private Limited - DELHI',
            'parent_id': cls.parent_company.id,
            'country_id': cls.country_in.id,
            'state_id': cls.state_dl.id,
        })

        # Ensure parent/branch purchase taxes exist
        cls.gst_18_p = cls.env['account.chart.template'].with_company(
            cls.parent_company
        ).ref('sgst_purchase_18')
        cls.igst_18_p = cls.env['account.chart.template'].with_company(
            cls.parent_company
        ).ref('igst_purchase_18')

        # Partners: Delhi vendor, Haryana vendor, US overseas vendor, SEZ vendor, No-country-but-HR vendor
        cls.vendor_delhi = cls.env['res.partner'].create({
            'name': 'Flightpath Delhi Vendor',
            'country_id': cls.country_in.id,
            'state_id': cls.state_dl.id,
            'supplier_rank': 1,
        })
        cls.vendor_haryana = cls.env['res.partner'].create({
            'name': 'Flightpath Haryana Vendor',
            'country_id': cls.country_in.id,
            'state_id': cls.state_hr.id,
            'supplier_rank': 1,
        })
        cls.vendor_overseas = cls.env['res.partner'].create({
            'name': 'Overseas Supplier',
            'country_id': cls.country_us.id,
            'supplier_rank': 1,
        })
        cls.vendor_sez = cls.env['res.partner'].create({
            'name': 'SEZ Supplier',
            'country_id': cls.country_in.id,
            'state_id': cls.state_dl.id,
            'l10n_in_gst_treatment': 'special_economic_zone',
            'supplier_rank': 1,
        })
        cls.vendor_gstin_only_hr = cls.env['res.partner'].create({
            'name': 'GSTIN Only HR Vendor',
            'vat': '06AABCU9603R1ZM',
            'supplier_rank': 1,
        })

        # Products: normal 18% GST P, misconfigured 18% IGST P, and dual (both GST + IGST)
        cls.prod_gst = cls.env['product.product'].create({
            'name': 'Samsung S26 White',
            'type': 'consu',
            'purchase_ok': True,
            'supplier_taxes_id': [Command.set([cls.gst_18_p.id])],
        })
        cls.prod_igst_only = cls.env['product.product'].create({
            'name': 'Samsung S26 Black',
            'type': 'consu',
            'purchase_ok': True,
            'supplier_taxes_id': [Command.set([cls.igst_18_p.id])],
        })
        cls.prod_both_taxes = cls.env['product.product'].create({
            'name': 'Samsung S26 Dual Tax',
            'type': 'consu',
            'purchase_ok': True,
            'supplier_taxes_id': [Command.set([cls.gst_18_p.id, cls.igst_18_p.id])],
        })

    def _tax_types(self, taxes):
        types = set()
        for tax in taxes:
            if tax.amount_type == 'group':
                for child in tax.children_tax_ids:
                    if child.l10n_in_tax_type:
                        types.add(child.l10n_in_tax_type)
            elif tax.l10n_in_tax_type:
                types.add(tax.l10n_in_tax_type)
        return types

    def test_01_inter_state_branch_po_uses_only_igst_even_with_mixed_product_taxes(self):
        """Inter-state PO for Delhi branch from Haryana vendor applies only IGST across all lines."""
        po = self.env['purchase.order'].with_company(self.branch_delhi).create({
            'partner_id': self.vendor_haryana.id,
            'company_id': self.branch_delhi.id,
            'order_line': [
                Command.create({
                    'product_id': self.prod_gst.id,
                    'name': self.prod_gst.name,
                    'product_qty': 58.0,
                    'product_uom': self.prod_gst.uom_po_id.id,
                    'price_unit': 57627.118,
                    'date_planned': fields.Datetime.now(),
                }),
                Command.create({
                    'product_id': self.prod_igst_only.id,
                    'name': self.prod_igst_only.name,
                    'product_qty': 195.0,
                    'product_uom': self.prod_igst_only.uom_po_id.id,
                    'price_unit': 57627.118,
                    'date_planned': fields.Datetime.now(),
                }),
                Command.create({
                    'product_id': self.prod_both_taxes.id,
                    'name': self.prod_both_taxes.name,
                    'product_qty': 117.0,
                    'product_uom': self.prod_both_taxes.uom_po_id.id,
                    'price_unit': 57627.118,
                    'date_planned': fields.Datetime.now(),
                }),
            ],
        })
        self.assertTrue(po.fiscal_position_id._is_in_igst_fpos())
        for line in po.order_line:
            self.assertEqual(line.taxes_id, self.igst_18_p)
            self.assertEqual(self._tax_types(line.taxes_id), {'igst'})
        # 18% of 370 * 57627.118 = 3,837,966.06 (never 36% or mixed CGST+SGST+IGST)
        self.assertAlmostEqual(po.amount_tax, po.amount_untaxed * 0.18, delta=0.10)

    def test_02_intra_state_branch_po_uses_only_cgst_sgst_even_when_product_has_igst(self):
        """Intra-state PO for Delhi branch from Delhi vendor converts IGST product tax to CGST+SGST."""
        po = self.env['purchase.order'].with_company(self.branch_delhi).create({
            'partner_id': self.vendor_delhi.id,
            'company_id': self.branch_delhi.id,
            'order_line': [
                Command.create({
                    'product_id': self.prod_gst.id,
                    'name': self.prod_gst.name,
                    'product_qty': 10.0,
                    'product_uom': self.prod_gst.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
                Command.create({
                    'product_id': self.prod_igst_only.id,
                    'name': self.prod_igst_only.name,
                    'product_qty': 10.0,
                    'product_uom': self.prod_igst_only.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
                Command.create({
                    'product_id': self.prod_both_taxes.id,
                    'name': self.prod_both_taxes.name,
                    'product_qty': 10.0,
                    'product_uom': self.prod_both_taxes.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
            ],
        })
        self.assertTrue(po.fiscal_position_id._is_in_intra_fpos())
        for line in po.order_line:
            self.assertEqual(line.taxes_id, self.gst_18_p)
            self.assertEqual(self._tax_types(line.taxes_id), {'cgst', 'sgst'})
        self.assertAlmostEqual(po.amount_tax, 30000.0 * 0.18, places=2)

    def test_03_broken_intra_fp_with_empty_state_ids_does_not_steal_inter_state_po(self):
        """Even if a branch Within FP has empty state_ids, inter-state vendor still gets Inter State FP."""
        branch_intra = self.env['account.chart.template'].with_company(
            self.branch_delhi
        ).ref('fiscal_position_in_intra_state', raise_if_not_found=False)
        if branch_intra:
            branch_intra.sudo().write({'state_ids': [(5, 0, 0)]})

        po = self.env['purchase.order'].with_company(self.branch_delhi).create({
            'partner_id': self.vendor_haryana.id,
            'company_id': self.branch_delhi.id,
            'order_line': [
                Command.create({
                    'product_id': self.prod_gst.id,
                    'name': self.prod_gst.name,
                    'product_qty': 5.0,
                    'product_uom': self.prod_gst.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
            ],
        })
        self.assertTrue(po.fiscal_position_id._is_in_igst_fpos())
        self.assertEqual(po.order_line[0].taxes_id, self.igst_18_p)

    def test_04_bill_to_and_picking_type_drive_place_of_supply_and_recompute_taxes(self):
        """Changing bill_to_id or fiscal_position_id updates existing PO line taxes cleanly."""
        delhi_bill_to = self.env['res.partner'].create({
            'name': 'Delhi Warehouse Billing',
            'country_id': self.country_in.id,
            'state_id': self.state_dl.id,
            'company_id': self.parent_company.id,
        })
        # Parent company is Maharashtra; vendor is Delhi -> initially Inter-State (IGST)
        po = self.env['purchase.order'].with_company(self.parent_company).create({
            'partner_id': self.vendor_delhi.id,
            'company_id': self.parent_company.id,
            'order_line': [
                Command.create({
                    'product_id': self.prod_gst.id,
                    'name': self.prod_gst.name,
                    'product_qty': 2.0,
                    'product_uom': self.prod_gst.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
                Command.create({
                    'product_id': self.prod_igst_only.id,
                    'name': self.prod_igst_only.name,
                    'product_qty': 2.0,
                    'product_uom': self.prod_igst_only.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
            ],
        })
        self.assertTrue(po.fiscal_position_id._is_in_igst_fpos())
        self.assertEqual(po.order_line.mapped('taxes_id'), self.igst_18_p)

        # Switching Bill To to Delhi makes Delhi -> Delhi Intra-State (CGST+SGST on all lines)
        po.write({'bill_to_id': delhi_bill_to.id})
        self.assertTrue(po.fiscal_position_id._is_in_intra_fpos())
        for line in po.order_line:
            self.assertEqual(line.taxes_id, self.gst_18_p)

        # Explicitly switching fiscal_position_id back to Inter State flips all lines to IGST
        inter_fp = self.env['account.chart.template'].with_company(
            self.parent_company
        ).ref('fiscal_position_in_inter_state')
        po.write({'fiscal_position_id': inter_fp.id})
        for line in po.order_line:
            self.assertEqual(line.taxes_id, self.igst_18_p)

    def test_05_sez_overseas_and_gstin_only_vendors(self):
        """SEZ, Overseas, and GSTIN-only (missing country/state) vendors resolve to IGST."""
        for vendor in (self.vendor_sez, self.vendor_overseas, self.vendor_gstin_only_hr):
            po = self.env['purchase.order'].with_company(self.branch_delhi).create({
                'partner_id': vendor.id,
                'company_id': self.branch_delhi.id,
                'order_line': [
                    Command.create({
                        'product_id': self.prod_gst.id,
                        'name': self.prod_gst.name,
                        'product_qty': 1.0,
                        'product_uom': self.prod_gst.uom_po_id.id,
                        'price_unit': 1000.0,
                        'date_planned': fields.Datetime.now(),
                    }),
                ],
            })
            self.assertTrue(
                po.fiscal_position_id._is_in_igst_fpos(),
                f"Expected IGST fiscal position for vendor {vendor.name}",
            )
            self.assertEqual(po.order_line[0].taxes_id, self.igst_18_p)

    def test_06_no_tax_allowed_and_copy_with_new_vendor(self):
        """ks_no_tax_allowed stays tax-free; copy() with new vendor recomputes FP and taxes."""
        po = self.env['purchase.order'].with_company(self.branch_delhi).create({
            'partner_id': self.vendor_delhi.id,
            'company_id': self.branch_delhi.id,
            'order_line': [
                Command.create({
                    'product_id': self.prod_gst.id,
                    'name': self.prod_gst.name,
                    'product_qty': 1.0,
                    'product_uom': self.prod_gst.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
            ],
        })
        self.assertEqual(po.order_line[0].taxes_id, self.gst_18_p)

        copied = po.copy({'partner_id': self.vendor_haryana.id})
        self.assertTrue(copied.fiscal_position_id._is_in_igst_fpos())
        self.assertEqual(copied.order_line[0].taxes_id, self.igst_18_p)

        no_tax_po = self.env['purchase.order'].with_company(self.branch_delhi).create({
            'partner_id': self.vendor_haryana.id,
            'company_id': self.branch_delhi.id,
            'ks_no_tax_allowed': True,
            'order_line': [
                Command.create({
                    'product_id': self.prod_gst.id,
                    'name': self.prod_gst.name,
                    'product_qty': 1.0,
                    'product_uom': self.prod_gst.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
            ],
        })
        self.assertFalse(no_tax_po.order_line[0].taxes_id)

    def test_07_tax_totals_summary_and_warehouse_picking_type_and_onchange(self):
        """tax_totals groups, Deliver To warehouse state, and UI onchange never mix CGST/SGST and IGST."""
        hr_wh_partner = self.env['res.partner'].create({
            'name': 'Haryana Warehouse Partner',
            'country_id': self.country_in.id,
            'state_id': self.state_hr.id,
            'company_id': self.branch_delhi.id,
        })
        hr_wh = self.env['stock.warehouse'].sudo().create({
            'name': 'Haryana Warehouse',
            'code': 'HRWH',
            'company_id': self.branch_delhi.id,
            'partner_id': hr_wh_partner.id,
        })
        hr_picking_type = self.env['stock.picking.type'].search([
            ('warehouse_id', '=', hr_wh.id),
            ('code', '=', 'incoming'),
        ], limit=1)

        # Delhi vendor + Haryana Deliver To warehouse -> Inter-State (IGST only in tax_totals)
        po = self.env['purchase.order'].with_company(self.branch_delhi).create({
            'partner_id': self.vendor_delhi.id,
            'company_id': self.branch_delhi.id,
            'picking_type_id': hr_picking_type.id,
            'order_line': [
                Command.create({
                    'product_id': self.prod_gst.id,
                    'name': self.prod_gst.name,
                    'product_qty': 10.0,
                    'product_uom': self.prod_gst.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
                Command.create({
                    'product_id': self.prod_igst_only.id,
                    'name': self.prod_igst_only.name,
                    'product_qty': 10.0,
                    'product_uom': self.prod_igst_only.uom_po_id.id,
                    'price_unit': 1000.0,
                    'date_planned': fields.Datetime.now(),
                }),
            ],
        })
        self.assertTrue(po.fiscal_position_id._is_in_igst_fpos())
        group_names = [
            g['group_name']
            for sub in (po.tax_totals or {}).get('subtotals', [])
            for g in sub.get('tax_groups', [])
        ]
        self.assertEqual(group_names, ['IGST'])
        gst_summary_names = [row['name'] for row in po.get_purchase_gst_summary()]
        self.assertEqual(gst_summary_names, ['Input IGST @18%'])

        # Simulate UI onchange switching vendor to Haryana while Deliver To is Delhi warehouse
        dl_picking_type = self.env['stock.picking.type'].search([
            ('warehouse_id.company_id', '=', self.branch_delhi.id),
            ('warehouse_id', '!=', hr_wh.id),
            ('code', '=', 'incoming'),
        ], limit=1)
        if dl_picking_type:
            po.picking_type_id = dl_picking_type
            po._onchange_in_place_of_supply_fields()
            self.assertTrue(po.fiscal_position_id._is_in_intra_fpos())
            intra_group_names = sorted(
                g['group_name']
                for sub in (po.tax_totals or {}).get('subtotals', [])
                for g in sub.get('tax_groups', [])
            )
            self.assertEqual(intra_group_names, ['CGST', 'SGST'])
            self.assertAlmostEqual(po.amount_tax, 20000.0 * 0.18, places=2)

    def test_08_standalone_cgst_sgst_and_invoice_sale_map_tax(self):
        """Standalone CGST+SGST map to IGST on Inter-State, and Intra-State SO/Bill maps IGST to GST."""
        cgst_9 = self.gst_18_p.children_tax_ids.filtered(lambda t: t.l10n_in_tax_type == 'cgst')
        sgst_9 = self.gst_18_p.children_tax_ids.filtered(lambda t: t.l10n_in_tax_type == 'sgst')
        inter_fp = self.env['account.chart.template'].with_company(
            self.parent_company
        ).ref('fiscal_position_in_inter_state')
        intra_fp = self.env['account.chart.template'].with_company(
            self.parent_company
        ).ref('fiscal_position_in_intra_state')

        mapped_inter = inter_fp.map_tax(cgst_9 | sgst_9)
        self.assertEqual(mapped_inter, self.igst_18_p)

        mapped_intra = intra_fp.map_tax(self.igst_18_p)
        self.assertEqual(mapped_intra, self.gst_18_p)

        # Vendor Bill created directly for Intra-State MH vendor with IGST product tax
        vendor_mh = self.env['res.partner'].create({
            'name': 'MH Local Vendor',
            'country_id': self.country_in.id,
            'state_id': self.state_mh.id,
            'supplier_rank': 1,
        })
        bill = self.env['account.move'].with_company(self.parent_company).create({
            'move_type': 'in_invoice',
            'partner_id': vendor_mh.id,
            'company_id': self.parent_company.id,
            'invoice_line_ids': [
                Command.create({
                    'product_id': self.prod_igst_only.id,
                    'quantity': 1.0,
                    'price_unit': 1000.0,
                }),
            ],
        })
        self.assertEqual(bill.invoice_line_ids[0].tax_ids, self.gst_18_p)
