# -*- coding: utf-8 -*-
"""Test cases for purchase.order model extensions in ks_templates"""

from .common import KsTemplatesCommon


class TestPurchaseOrder(KsTemplatesCommon):
    """Test cases for purchase.order model"""

    def test_get_amount_in_words_aed_integer(self):
        """Test get_amount_in_words_aed with integer amount"""
        result = self.purchase_order.get_amount_in_words_aed(100.0)
        self.assertIsInstance(result, str)
        self.assertIn('UAE Dirham', result)
        self.assertIn('Only', result)

    def test_get_amount_in_words_aed_with_fractional(self):
        """Test get_amount_in_words_aed with fractional amount"""
        result = self.purchase_order.get_amount_in_words_aed(100.50)
        self.assertIsInstance(result, str)
        self.assertIn('UAE Dirham', result)
        self.assertIn('fils', result.lower())
        self.assertIn('Only', result)

    def test_get_amount_in_words_inr_integer(self):
        """Test get_amount_in_words_inr with integer amount"""
        result = self.purchase_order.get_amount_in_words_inr(100.0)
        self.assertIsInstance(result, str)
        self.assertIn('INR', result)
        self.assertIn('Only', result)

    def test_get_amount_in_words_inr_with_fractional(self):
        """Test get_amount_in_words_inr with fractional amount"""
        result = self.purchase_order.get_amount_in_words_inr(100.50)
        self.assertIsInstance(result, str)
        self.assertIn('INR', result)
        self.assertIn('Paise', result)
        self.assertIn('Only', result)

    def test_format_number(self):
        """Test format_number method"""
        result = self.purchase_order.format_number(1234.567, digits=2)
        self.assertIsInstance(result, str)

    def test_format_currency_amount(self):
        """Test format_currency_amount method"""
        result = self.purchase_order.format_currency_amount(1000.0)
        self.assertIsInstance(result, str)

    def test_format_currency_amount_with_currency(self):
        """Test format_currency_amount with specific currency"""
        result = self.purchase_order.format_currency_amount(1000.0, currency=self.currency_inr)
        self.assertIsInstance(result, str)

    def test_get_discount_amount_no_discount(self):
        """Test get_discount_amount with no discount"""
        discount = self.purchase_order.get_discount_amount()
        self.assertIsInstance(discount, float)
        self.assertEqual(discount, 0.0)

    def test_get_discount_amount_with_discount(self):
        """Test get_discount_amount with discount"""
        # Add discount to order line
        self.purchase_order.order_line[0].discount = 10.0
        discount = self.purchase_order.get_discount_amount()
        self.assertIsInstance(discount, float)
        self.assertGreater(discount, 0.0)

    def test_get_cgst_sgst_info(self):
        """Test get_cgst_sgst_info method"""
        cgst_sgst_info = self.purchase_order.get_cgst_sgst_info()
        
        self.assertIn('cgst_rate', cgst_sgst_info)
        self.assertIn('cgst_amount', cgst_sgst_info)
        self.assertIn('sgst_rate', cgst_sgst_info)
        self.assertIn('sgst_amount', cgst_sgst_info)
        
        # CGST and SGST should be equal (50% each)
        self.assertEqual(cgst_sgst_info['cgst_amount'], cgst_sgst_info['sgst_amount'])

    def test_get_tds_info(self):
        """Test get_tds_info method"""
        tds_info = self.purchase_order.get_tds_info()
        
        self.assertIn('tds_name', tds_info)
        self.assertIn('tds_amount', tds_info)
        self.assertIsInstance(tds_info['tds_name'], str)
        self.assertIsInstance(tds_info['tds_amount'], float)
        self.assertGreaterEqual(tds_info['tds_amount'], 0.0)

    def test_get_line_hsn_code(self):
        """Test get_line_hsn_code method"""
        line = self.purchase_order.order_line[0]
        hsn_code = self.purchase_order.get_line_hsn_code(line)
        self.assertIsInstance(hsn_code, str)

    def test_get_line_hsn_code_with_hsn(self):
        """Test get_line_hsn_code when product has HSN code"""
        # Try to set HSN code if field exists
        if hasattr(self.product.product_tmpl_id, 'l10n_in_hsn_code'):
            self.product.product_tmpl_id.l10n_in_hsn_code = '12345678'
            line = self.purchase_order.order_line[0]
            hsn_code = self.purchase_order.get_line_hsn_code(line)
            # Should return HSN code if field exists and is set
            if hsn_code:
                self.assertIsInstance(hsn_code, str)

    def test_get_bill_to_company_name(self):
        """Test get_bill_to_company_name method returns parent company name for branch company"""
        res = self.purchase_order.get_bill_to_company_name()
        self.assertIsInstance(res, str)
        self.assertTrue(len(res) > 0)

        # Test branch company parent resolution
        parent_company = self.env['res.company'].create({'name': 'Parent Test Company'})
        branch_company = self.env['res.company'].create({
            'name': 'Branch Test Company',
            'parent_id': parent_company.id,
        })
        po_branch = self.purchase_order.copy({'company_id': branch_company.id, 'bill_to_id': False})
        self.assertEqual(po_branch.get_bill_to_company_name(), 'Parent Test Company')

    def test_get_ship_to_company_name(self):
        """Test get_ship_to_company_name method returns parent company name for branch company"""
        res = self.purchase_order.get_ship_to_company_name()
        self.assertIsInstance(res, str)
        self.assertTrue(len(res) > 0)

        # Test branch company parent resolution
        parent_company = self.env['res.company'].create({'name': 'Parent Test Company Ship'})
        branch_company = self.env['res.company'].create({
            'name': 'Branch Test Company Ship',
            'parent_id': parent_company.id,
        })
        po_branch = self.purchase_order.copy({'company_id': branch_company.id, 'picking_type_id': False, 'dest_address_id': False})
        self.assertEqual(po_branch.get_ship_to_company_name(), 'Parent Test Company Ship')

    def test_get_ship_to_company_name_uses_warehouse_partner_name(self):
        """Test get_ship_to_company_name returns warehouse partner's name rather than parent/related company"""
        parent_partner = self.env['res.partner'].create({
            'name': 'Ayaan Impex LLC-',
            'is_company': True,
        })
        warehouse_partner = self.env['res.partner'].create({
            'name': 'Captains Freight Services FZCO - Ayaan Impex LLC',
            'is_company': False,
            'parent_id': parent_partner.id,
        })
        warehouse = self.env['stock.warehouse'].create({
            'name': 'Captains Warehouse',
            'code': 'CAPT',
            'company_id': self.company.id,
            'partner_id': warehouse_partner.id,
        })
        picking_type = self.env['stock.picking.type'].search([
            ('warehouse_id', '=', warehouse.id),
            ('code', '=', 'incoming'),
        ], limit=1)
        po = self.purchase_order.copy({'picking_type_id': picking_type.id})
        self.assertEqual(po.get_ship_to_company_name(), 'Captains Freight Services FZCO - Ayaan Impex LLC')

    def test_get_amount_in_words_currency_aed(self):
        """Test get_amount_in_words_currency routes AED to UAE Dirham format"""
        result = self.purchase_order.get_amount_in_words_currency(100.50, self.currency_aed)
        self.assertIn('UAE Dirham', result)
        self.assertIn('fils', result.lower())
        self.assertIn('Only', result)

    def test_get_exchange_rate_info_usd_to_aed(self):
        """Test get_exchange_rate_info uses manual rate or AED fallback for USD->AED"""
        usd_currency = self.env.ref('base.USD', raise_if_not_found=False) or self.env['res.currency'].search([('name', '=', 'USD')], limit=1)
        aed_company = self.env['res.company'].create({
            'name': 'Dubai Test Company',
            'currency_id': self.currency_aed.id,
        })
        if usd_currency:
            po = self.purchase_order.copy({
                'company_id': aed_company.id,
                'currency_id': usd_currency.id,
                'is_exchange': True,
                'rate': 3.674,
            })
            info = po.get_exchange_rate_info()
            self.assertTrue(info['has_exchange'])
            self.assertAlmostEqual(info['large_rate'], 3.674, places=4)

    def test_compute_ks_invoice_to(self):
        """Test ks_invoice_to compute field returns the same value as get_bill_to_company_name()"""
        self.assertEqual(self.purchase_order.ks_invoice_to, self.purchase_order.get_bill_to_company_name())

    def test_get_line_description_with_part_code(self):
        """Test get_line_description displays [part_code] when part_code is set"""
        line = self.purchase_order.order_line[0]
        line.product_id.default_code = 'DEF_CODE_1'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = 'PART_CODE_1'
        elif hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = 'PART_CODE_1'

        line.name = '[DEF_CODE_1] Test Product Description'
        desc = self.purchase_order.get_line_description(line)
        self.assertTrue(desc.startswith('[PART_CODE_1]'))
        self.assertIn('Test Product Description', desc)
        self.assertEqual(line.get_line_description(), desc)

    def test_get_line_description_fallback_default_code(self):
        """Test get_line_description falls back to [default_code] when part_code is absent or null"""
        line = self.purchase_order.order_line[0]
        line.product_id.default_code = 'DEF_CODE_2'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = False
        if hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = False

        line.name = '[DEF_CODE_2] Test Product Description'
        desc = self.purchase_order.get_line_description(line)
        self.assertTrue(desc.startswith('[DEF_CODE_2]'))
        self.assertIn('Test Product Description', desc)
        self.assertEqual(line.get_line_description(), desc)

    def test_get_line_description_no_brackets_in_name(self):
        """Test get_line_description prepends [part_code] even if line.name has no brackets"""
        line = self.purchase_order.order_line[0]
        line.product_id.default_code = 'DEF_CODE_3'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = 'PART_CODE_3'

        line.name = 'Simple Product Name'
        desc = self.purchase_order.get_line_description(line)
        self.assertEqual(desc, '[PART_CODE_3] Simple Product Name')

    def test_get_line_description_variant_with_template_part_code(self):
        """Test variant item displays template's part_code when variant part_code is absent/null"""
        line = self.purchase_order.order_line[0]
        line.product_id.default_code = 'VAR_DEF_PO'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = False
        if hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = 'TMPL_PART_PO'

        line.name = '[VAR_DEF_PO] Variant PO Product Description'
        desc = self.purchase_order.get_line_description(line)
        self.assertTrue(desc.startswith('[TMPL_PART_PO]'))
        self.assertIn('Variant PO Product Description', desc)
        self.assertEqual(line.get_line_description(), desc)

    def test_get_line_description_variant_fallback_to_variant_default_code(self):
        """Test variant item falls back to variant's default_code when neither variant nor template has part_code"""
        line = self.purchase_order.order_line[0]
        line.product_id.default_code = 'VAR_DEF_PO_2'
        if hasattr(line.product_id.product_tmpl_id, 'default_code'):
            line.product_id.product_tmpl_id.default_code = 'TMPL_DEF_PO_2'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = False
        if hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = False

        line.name = '[VAR_DEF_PO_2] Variant PO Product Description'
        desc = self.purchase_order.get_line_description(line)
        self.assertTrue(desc.startswith('[VAR_DEF_PO_2]'))
        self.assertIn('Variant PO Product Description', desc)
        self.assertEqual(line.get_line_description(), desc)





