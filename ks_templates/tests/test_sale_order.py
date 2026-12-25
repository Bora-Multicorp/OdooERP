# -*- coding: utf-8 -*-
"""Test cases for sale.order model extensions in ks_templates"""

from .common import KsTemplatesCommon


class TestSaleOrder(KsTemplatesCommon):
    """Test cases for sale.order model"""

    def test_ks_other_reference_field(self):
        """Test ks_other_reference field"""
        self.sale_order.ks_other_reference = 'REF001'
        self.assertEqual(self.sale_order.ks_other_reference, 'REF001')

    def test_ks_additional_terms_of_delivery_field(self):
        """Test ks_additional_terms_of_delivery field"""
        self.sale_order.ks_additional_terms_of_delivery = 'CONTRACT NO. : DNS - BORA 2024'
        self.assertEqual(self.sale_order.ks_additional_terms_of_delivery, 'CONTRACT NO. : DNS - BORA 2024')

    def test_ks_despatched_through_field(self):
        """Test ks_despatched_through field"""
        self.sale_order.ks_despatched_through = 'BY SEA'
        self.assertEqual(self.sale_order.ks_despatched_through, 'BY SEA')

    def test_ks_city_port_of_discharge_field(self):
        """Test ks_city_port_of_discharge field"""
        self.sale_order.ks_city_port_of_discharge = 'NEW YORK PORT'
        self.assertEqual(self.sale_order.ks_city_port_of_discharge, 'NEW YORK PORT')

    def test_get_amount_in_words_aed_integer(self):
        """Test get_amount_in_words_aed with integer amount"""
        result = self.sale_order.get_amount_in_words_aed(100.0)
        self.assertIsInstance(result, str)
        self.assertIn('UAE Dirham', result)
        self.assertIn('Only', result)

    def test_get_amount_in_words_aed_with_fractional(self):
        """Test get_amount_in_words_aed with fractional amount"""
        result = self.sale_order.get_amount_in_words_aed(100.50)
        self.assertIsInstance(result, str)
        self.assertIn('UAE Dirham', result)
        self.assertIn('fils', result.lower())
        self.assertIn('Only', result)

    def test_get_amount_in_words_aed_zero(self):
        """Test get_amount_in_words_aed with zero amount"""
        result = self.sale_order.get_amount_in_words_aed(0.0)
        self.assertIsInstance(result, str)
        self.assertIn('UAE Dirham', result)

    def test_format_number(self):
        """Test format_number method"""
        result = self.sale_order.format_number(1234.567, digits=2)
        self.assertIsInstance(result, str)

    def test_format_currency_amount(self):
        """Test format_currency_amount method"""
        result = self.sale_order.format_currency_amount(1000.0)
        self.assertIsInstance(result, str)

    def test_format_currency_amount_with_currency(self):
        """Test format_currency_amount with specific currency"""
        result = self.sale_order.format_currency_amount(1000.0, currency=self.currency_aed)
        self.assertIsInstance(result, str)

    def test_format_currency_with_symbol(self):
        """Test format_currency_with_symbol method"""
        result = self.sale_order.format_currency_with_symbol(1000.0)
        self.assertIsInstance(result, str)

    def test_get_company_bank_info(self):
        """Test get_company_bank_info method"""
        bank_info = self.sale_order.get_company_bank_info()
        
        self.assertIn('ad_code', bank_info)
        self.assertIn('swift_code', bank_info)
        self.assertIn('branch', bank_info)
        self.assertIn('branch_sol_id', bank_info)
        self.assertIn('bank_name', bank_info)
        self.assertIn('acc_number', bank_info)
        self.assertIn('ifsc_code', bank_info)
        self.assertIn('city', bank_info)
        
        # All should be strings
        for key, value in bank_info.items():
            self.assertIsInstance(value, str)

    def test_get_company_bank_info_with_partner_bank(self):
        """Test get_company_bank_info reads res.partner.bank and linked res.bank fields."""
        if 'ks_bank_id' not in self.sale_order._fields:
            return
        bank = self.env['res.bank'].create({
            'name': 'ABUDHABI COMML.BANK',
            'bic': 'ADCBAEAA',
            'city': 'Dubai',
            'ifsc_code': 'ADCB0001',
            'swift_code': 'ADCBAEAA',
            'bank_ad_code': 'AD-123',
            'branch_sol_id': 'SOL-456',
            'branch': 'Main Branch',
        })
        partner_bank = self.env['res.partner.bank'].create({
            'acc_number': '13859754920002',
            'bank_id': bank.id,
            'partner_id': self.company.partner_id.id,
        })
        self.sale_order.ks_bank_id = partner_bank.id
        bank_info = self.sale_order.get_company_bank_info()
        self.assertEqual(bank_info['bank_name'], 'ABUDHABI COMML.BANK')
        self.assertEqual(bank_info['acc_number'], '13859754920002')
        self.assertEqual(bank_info['swift_code'], 'ADCBAEAA')
        self.assertEqual(bank_info['ifsc_code'], 'ADCB0001')
        self.assertEqual(bank_info['ad_code'], 'AD-123')
        self.assertEqual(bank_info['branch_sol_id'], 'SOL-456')
        self.assertEqual(bank_info['branch'], 'Main Branch')
        self.assertEqual(bank_info['city'], 'Dubai')

    def test_get_company_iban(self):
        """Test get_company_iban method"""
        iban = self.sale_order.get_company_iban()
        self.assertIsInstance(iban, str)

    def test_get_company_iban_no_bank(self):
        """Test get_company_iban when company has no bank"""
        # Create sale order with company without bank
        company_no_bank = self.env['res.company'].create({
            'name': 'Company No Bank',
        })
        sale_order = self.env['sale.order'].with_company(company_no_bank).create({
            'partner_id': self.customer.id,
            'company_id': company_no_bank.id,
        })
        
        iban = sale_order.get_company_iban()
        self.assertEqual(iban, '')

    def test_get_line_description_with_part_code(self):
        """Test get_line_description displays [part_code] when part_code is set"""
        line = self.sale_order.order_line[0]
        line.product_id.default_code = 'SO_DEF_1'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = 'SO_PART_1'
        elif hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = 'SO_PART_1'

        line.name = '[SO_DEF_1] Sale Order Line Item'
        desc = self.sale_order.get_line_description(line)
        self.assertTrue(desc.startswith('[SO_PART_1]'))
        self.assertIn('Sale Order Line Item', desc)
        self.assertEqual(line.get_line_description(), desc)

    def test_get_line_description_fallback_default_code(self):
        """Test get_line_description falls back to [default_code] when part_code is absent or null"""
        line = self.sale_order.order_line[0]
        line.product_id.default_code = 'SO_DEF_2'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = False
        if hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = False

        line.name = '[SO_DEF_2] Sale Order Line Item'
        desc = self.sale_order.get_line_description(line)
        self.assertTrue(desc.startswith('[SO_DEF_2]'))
        self.assertIn('Sale Order Line Item', desc)
        self.assertEqual(line.get_line_description(), desc)

    def test_get_line_description_variant_with_template_part_code(self):
        """Test variant item displays template's part_code when variant part_code is absent/null"""
        line = self.sale_order.order_line[0]
        line.product_id.default_code = 'VAR_DEF_SO'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = False
        if hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = 'TMPL_PART_SO'

        line.name = '[VAR_DEF_SO] Variant SO Line Description'
        desc = self.sale_order.get_line_description(line)
        self.assertTrue(desc.startswith('[TMPL_PART_SO]'))
        self.assertIn('Variant SO Line Description', desc)
        self.assertEqual(line.get_line_description(), desc)

    def test_get_line_description_variant_fallback_to_variant_default_code(self):
        """Test variant item falls back to variant's default_code when neither variant nor template has part_code"""
        line = self.sale_order.order_line[0]
        line.product_id.default_code = 'VAR_DEF_SO_2'
        if hasattr(line.product_id.product_tmpl_id, 'default_code'):
            line.product_id.product_tmpl_id.default_code = 'TMPL_DEF_SO_2'
        if hasattr(line.product_id, 'part_code'):
            line.product_id.part_code = False
        if hasattr(line.product_id.product_tmpl_id, 'part_code'):
            line.product_id.product_tmpl_id.part_code = False

        line.name = '[VAR_DEF_SO_2] Variant SO Line Description'
        desc = self.sale_order.get_line_description(line)
        self.assertTrue(desc.startswith('[VAR_DEF_SO_2]'))
        self.assertIn('Variant SO Line Description', desc)
        self.assertEqual(line.get_line_description(), desc)

    def test_transfer_and_cash_handling_charges_identification_and_total_qty(self):
        """Test Transfer Charges and Cash Handling Charges detection and total quantity calculation."""
        # Regular line
        reg_line = self.sale_order.order_line[0]
        reg_line.product_uom_qty = 5.0
        self.assertFalse(reg_line.is_transfer_or_cash_handling_charge())
        self.assertFalse(self.sale_order.is_transfer_or_cash_handling_charge(reg_line))

        # Transfer charge line
        transfer_product = self.env['product.product'].create({
            'name': 'TRANSFER CHARGES',
            'default_code': 'TRANSFER-CHARGES',
            'type': 'service',
        })
        transfer_line = self.env['sale.order.line'].create({
            'order_id': self.sale_order.id,
            'product_id': transfer_product.id,
            'name': 'Transfer Charges (100 USD Flat)',
            'product_uom_qty': 1.0,
            'price_unit': 100.0,
        })
        self.assertTrue(transfer_line.is_transfer_or_cash_handling_charge())
        self.assertTrue(self.sale_order.is_transfer_or_cash_handling_charge(transfer_line))

        # Cash handling charge line
        cash_product = self.env['product.product'].create({
            'name': 'CASH HANDLING CHARGES',
            'default_code': 'CASH-HANDLING',
            'type': 'service',
        })
        cash_line = self.env['sale.order.line'].create({
            'order_id': self.sale_order.id,
            'product_id': cash_product.id,
            'name': 'Cash Handling Charges (1.2% - AED)',
            'product_uom_qty': 1.0,
            'price_unit': 50.0,
        })
        self.assertTrue(cash_line.is_transfer_or_cash_handling_charge())
        self.assertTrue(self.sale_order.is_transfer_or_cash_handling_charge(cash_line))

        # Total qty should only count regular line (5.0), excluding the 1.0 + 1.0 charges
        self.assertEqual(self.sale_order.get_printable_total_qty(), 5.0)

        # Singular variations
        transfer_prod_singular = self.env['product.product'].create({
            'name': 'TRANSFER CHARGE',
            'default_code': 'TRANSFER-CHARGE',
            'type': 'service',
        })
        transfer_line_singular = self.env['sale.order.line'].create({
            'order_id': self.sale_order.id,
            'product_id': transfer_prod_singular.id,
            'name': 'Transfer Charge (80 USD)',
            'product_uom_qty': 2.0,
            'price_unit': 80.0,
        })
        self.assertTrue(transfer_line_singular.is_transfer_or_cash_handling_charge())
        self.assertTrue(self.sale_order.is_transfer_or_cash_handling_charge(transfer_line_singular))

        cash_prod_singular = self.env['product.product'].create({
            'name': 'Cash Handling Charge',
            'default_code': 'CASH-HANDLING-FEE',
            'type': 'service',
        })
        cash_line_singular = self.env['sale.order.line'].create({
            'order_id': self.sale_order.id,
            'product_id': cash_prod_singular.id,
            'name': 'Cash Handling Charge (1%)',
            'product_uom_qty': 3.0,
            'price_unit': 40.0,
        })
        self.assertTrue(cash_line_singular.is_transfer_or_cash_handling_charge())
        self.assertTrue(self.sale_order.is_transfer_or_cash_handling_charge(cash_line_singular))

        # Total qty should still only count regular line (5.0)
        self.assertEqual(self.sale_order.get_printable_total_qty(), 5.0)

    def test_type_of_sale_and_sequence_generation(self):
        """Test type_of_sale selection and custom sequence generation for SO and invoice"""
        company_bora = self.env['res.company'].create({
            'name': 'BORA TECHNOVATION PRIVATE LIMITED-Energy Sector',
        })
        # Ensure sale journal exists for invoice creation in company_bora
        self.env['account.journal'].create({
            'name': 'Customer Invoices Bora',
            'type': 'sale',
            'code': 'SINV',
            'company_id': company_bora.id,
        })
        partner = self.env['res.partner'].create({
            'name': 'Customer Test Bora',
            'company_id': company_bora.id,
        })

        # Test High Seas Sale
        so_hss = self.env['sale.order'].create({
            'partner_id': partner.id,
            'company_id': company_bora.id,
            'type_of_sale': 'high_seas_sale',
        })
        self.assertEqual(so_hss.type_of_sale, 'high_seas_sale')
        self.assertTrue(so_hss.name.startswith('BTPL/HSS/'))
        self.assertTrue(so_hss.name.endswith('/001'))

        inv_vals_hss = so_hss._prepare_invoice()
        self.assertEqual(inv_vals_hss.get('type_of_sale'), 'high_seas_sale')
        inv_hss = self.env['account.move'].create(inv_vals_hss)
        self.assertEqual(inv_hss.type_of_sale, 'high_seas_sale')
        self.assertTrue(inv_hss.name.startswith('BTPL/HSS/'))
        self.assertNotIn('/PI/', inv_hss.name)

        # Test IGCR
        so_igcr = self.env['sale.order'].create({
            'partner_id': partner.id,
            'company_id': company_bora.id,
            'type_of_sale': 'igcr',
        })
        self.assertEqual(so_igcr.type_of_sale, 'igcr')
        self.assertTrue(so_igcr.name.startswith('BTPL/IGCR/'))
        self.assertTrue(so_igcr.name.endswith('/001'))

        inv_vals_igcr = so_igcr._prepare_invoice()
        inv_igcr = self.env['account.move'].create(inv_vals_igcr)
        self.assertEqual(inv_igcr.type_of_sale, 'igcr')
        self.assertTrue(inv_igcr.name.startswith('BTPL/IGCR/'))

        # Test Direct
        so_direct = self.env['sale.order'].create({
            'partner_id': partner.id,
            'company_id': company_bora.id,
            'type_of_sale': 'direct',
        })
        self.assertEqual(so_direct.type_of_sale, 'direct')
        self.assertTrue(so_direct.name.startswith('BTPL/DIRECT/'))
        self.assertTrue(so_direct.name.endswith('/001'))

        inv_vals_direct = so_direct._prepare_invoice()
        inv_direct = self.env['account.move'].create(inv_vals_direct)
        self.assertEqual(inv_direct.type_of_sale, 'direct')
        self.assertTrue(inv_direct.name.startswith('BTPL/DIRECT/'))

        # Test changing dropdown multiple times on existing draft sale order
        # Change 1: from DIRECT to HIGH SEAS SALE
        so_direct.type_of_sale = 'high_seas_sale'
        so_direct._onchange_type_of_sale()
        self.assertTrue(so_direct.name.startswith('BTPL/HSS/'), f"Expected BTPL/HSS/ but got {so_direct.name}")

        # Change 2: from HIGH SEAS SALE to IGCR via write
        so_direct.write({'type_of_sale': 'igcr'})
        self.assertTrue(so_direct.name.startswith('BTPL/IGCR/'), f"Expected BTPL/IGCR/ but got {so_direct.name}")

        # Change 3: from IGCR back to DIRECT
        so_direct.write({'type_of_sale': 'direct'})
        self.assertTrue(so_direct.name.startswith('BTPL/DIRECT/'), f"Expected BTPL/DIRECT/ but got {so_direct.name}")

        # Test changing dropdown multiple times on existing draft invoice
        inv_direct.write({'type_of_sale': 'high_seas_sale'})
        self.assertTrue(inv_direct.name.startswith('BTPL/HSS/'), f"Expected BTPL/HSS/ but got {inv_direct.name}")
        inv_direct.write({'type_of_sale': 'igcr'})
        self.assertTrue(inv_direct.name.startswith('BTPL/IGCR/'), f"Expected BTPL/IGCR/ but got {inv_direct.name}")

    def test_is_dubai_or_hk_company_and_proforma_columns(self):
        """Test Dubai/HK detection for companies & branches and column hiding in Proforma Invoice PDF."""
        country_hk = self.env.ref('base.hk', raise_if_not_found=False) or self.env['res.country'].search([('code', '=', 'HK')], limit=1)
        country_ae = self.env.ref('base.ae', raise_if_not_found=False) or self.env['res.country'].search([('code', '=', 'AE')], limit=1)
        country_in = self.env.ref('base.in', raise_if_not_found=False) or self.env['res.country'].search([('code', '=', 'IN')], limit=1)

        hk_company = self.env['res.company'].create({
            'name': 'HK Parent Company',
            'country_id': country_hk.id if country_hk else False,
        })
        hk_branch = self.env['res.company'].create({
            'name': 'HK Branch Without Country',
            'parent_id': hk_company.id,
        })
        hk_city_company = self.env['res.company'].create({
            'name': 'HK City Only Company',
            'city': 'Hong Kong',
        })
        ae_company = self.env['res.company'].create({
            'name': 'Dubai Parent Company',
            'country_id': country_ae.id if country_ae else False,
        })
        ae_branch = self.env['res.company'].create({
            'name': 'Dubai Branch Without Country',
            'parent_id': ae_company.id,
        })
        in_branch_under_hk = self.env['res.company'].create({
            'name': 'India Branch Under HK',
            'parent_id': hk_company.id,
            'country_id': country_in.id if country_in else False,
        })

        def make_order(comp):
            return self.env['sale.order'].with_company(comp).create({
                'partner_id': self.customer.id,
                'company_id': comp.id,
                'order_line': [(0, 0, {
                    'product_id': self.product.id,
                    'product_uom_qty': 2.0,
                    'price_unit': 100.0,
                })],
            })

        so_hk = make_order(hk_company)
        so_hk_branch = make_order(hk_branch)
        so_hk_city = make_order(hk_city_company)
        so_ae = make_order(ae_company)
        so_ae_branch = make_order(ae_branch)
        so_in = make_order(self.company)
        so_in_branch = make_order(in_branch_under_hk)

        self.assertTrue(so_hk.is_dubai_or_hk_company())
        self.assertTrue(so_hk_branch.is_dubai_or_hk_company())
        self.assertTrue(so_hk_city.is_dubai_or_hk_company())
        self.assertTrue(so_ae.is_dubai_or_hk_company())
        self.assertTrue(so_ae_branch.is_dubai_or_hk_company())
        self.assertFalse(so_in.is_dubai_or_hk_company())
        self.assertFalse(so_in_branch.is_dubai_or_hk_company())

        # Branch-only user must not hit AccessError when checking parent branch country
        branch_user = self.env['res.users'].create({
            'name': 'HK Branch Sales User',
            'login': 'hk_branch_sales_user_test',
            'company_id': hk_branch.id,
            'company_ids': [(6, 0, [hk_branch.id])],
            'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('sales_team.group_sale_salesman').id,
            ])],
        })
        self.assertTrue(so_hk_branch.with_user(branch_user).is_dubai_or_hk_company())

        # Render QWeb HTML for HK company, HK branch, India company + HK customer, and India company
        hk_customer = self.env['res.partner'].create({
            'name': 'Bora Electronics HK Co. Limited',
            'country_id': country_hk.id if country_hk else False,
            'city': 'Hong Kong',
        })
        so_in_to_hk = self.env['sale.order'].with_company(self.company).create({
            'partner_id': hk_customer.id,
            'company_id': self.company.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 1.0,
                'price_unit': 1.0,
            })],
        })
        self.assertFalse(so_in_to_hk.is_dubai_or_hk_company())
        self.assertTrue(so_in_to_hk.is_dubai_or_hk_customer())
        self.assertTrue(so_in_to_hk.is_dubai_or_hk_proforma())
        self.assertFalse(so_in.is_dubai_or_hk_proforma())

        qweb = self.env['ir.qweb']
        html_hk = qweb._render('ks_templates.report_saleorder_dubai', {'docs': so_hk})
        html_hk_branch = qweb._render('ks_templates.report_saleorder_dubai', {'docs': so_hk_branch})
        html_in_to_hk = qweb._render('ks_templates.report_saleorder_dubai', {'docs': so_in_to_hk})
        html_in = qweb._render('ks_templates.report_saleorder_dubai', {'docs': so_in})

        self.assertNotIn('HSN/SAC', html_hk)
        self.assertNotIn('Rate (Incl. Tax)', html_hk)
        self.assertNotIn('HSN/SAC', html_hk_branch)
        self.assertNotIn('Rate (Incl. Tax)', html_hk_branch)
        self.assertNotIn('HSN/SAC', html_in_to_hk)
        self.assertNotIn('Rate (Incl. Tax)', html_in_to_hk)
        self.assertIn('HSN/SAC', html_in)
        self.assertIn('Rate (Incl. Tax)', html_in)




