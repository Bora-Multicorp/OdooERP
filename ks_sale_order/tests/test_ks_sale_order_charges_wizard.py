# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestKsSaleOrderChargesWizard(TransactionCase):
    """Tests for Cash Handling & Transfer Charges pop-up wizard on Sale Order."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usd = cls.env.ref('base.USD')
        cls.aed = cls.env['res.currency'].search([('name', '=', 'AED')], limit=1)
        if not cls.aed:
            cls.aed = cls.env['res.currency'].create({
                'name': 'AED',
                'symbol': 'AED',
                'rounding': 0.01,
            })

        cls.company = cls.env['res.company'].create({
            'name': 'Test Charges Company',
            'currency_id': cls.usd.id,
            'ks_enable_shipping_cash_charges': True,
            'ks_cash_handling_charge_type': 'percentage',
            'ks_cash_handling_charge_value': 0.20,
            'ks_cash_handling_charge_currency_id': cls.usd.id,
            'ks_transfer_charge_amount': 160.0,
            'ks_transfer_charge_currency_id': cls.aed.id,
        })
        cls.warehouse = cls.env['stock.warehouse'].create({
            'name': 'Test Charges Warehouse',
            'code': 'TCW',
            'company_id': cls.company.id,
        })
        cls.customer = cls.env['res.partner'].create({
            'name': 'Test Charges Customer',
            'customer_rank': 1,
            'company_id': cls.company.id,
        })
        cls.product = cls.env['product.product'].with_company(cls.company).create({
            'name': 'Test Charge Base Product',
            'type': 'service',
            'sale_ok': True,
            'list_price': 100.0,
            'company_id': cls.company.id,
        })
        cls.pricelist_usd = cls.env['product.pricelist'].create({
            'name': 'Test USD Pricelist',
            'currency_id': cls.usd.id,
            'company_id': cls.company.id,
        })

    def _create_sale_order(self):
        return self.env['sale.order'].with_company(self.company).create({
            'partner_id': self.customer.id,
            'company_id': self.company.id,
            'warehouse_id': self.warehouse.id,
            'pricelist_id': self.pricelist_usd.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 10.0,
                'price_unit': 100.0,
                'tax_id': [(5, 0, 0)],
            })],
        })

    def _open_wizard(self, action):
        self.assertEqual(action.get('type'), 'ir.actions.act_window')
        self.assertEqual(action.get('res_model'), 'ks.sale.order.charge.wizard')
        self.assertEqual(action.get('target'), 'new')
        ctx = action.get('context', {})
        return self.env['ks.sale.order.charge.wizard'].with_context(**ctx).create({})

    def test_01_cash_handling_button_opens_wizard_and_adds_line(self):
        """Clicking Add Cash handling opens wizard pre-filled with 0.20 and lets user edit in (0, 1]."""
        order = self._create_sale_order()
        action = order.action_add_cash_handling_charge()
        wizard = self._open_wizard(action)

        self.assertEqual(wizard.charge_mode, 'cash_handling')
        self.assertEqual(wizard.cash_handling_charge_type, 'percentage')
        self.assertAlmostEqual(wizard.cash_handling_charge_value, 0.20)

        wizard.cash_handling_charge_value = 0.50
        res = wizard.action_confirm()
        self.assertEqual(res.get('type'), 'ir.actions.act_window_close')

        charge_lines = order.order_line.filtered(lambda l: l.is_cash_handling_charge)
        self.assertEqual(len(charge_lines), 1)
        self.assertAlmostEqual(charge_lines.price_unit, 5.0)
        self.assertAlmostEqual(charge_lines.ks_cash_handling_charge_value, 0.50)
        self.assertIn('0.5%', charge_lines.name)
        self.assertTrue(order.has_cash_handling_charge)
        self.assertAlmostEqual(self.company.ks_cash_handling_charge_value, 0.20)

    def test_02_cash_handling_percentage_validation_bounds(self):
        """Cash handling percentage accepts (0, 1] and rejects <= 0 or > 1."""
        order = self._create_sale_order()
        wizard = self._open_wizard(order.action_add_cash_handling_charge())

        for invalid_val in (0.0, -0.1, 1.01, 2.0):
            wizard.cash_handling_charge_value = invalid_val
            with self.assertRaises(ValidationError):
                wizard.action_confirm()

        wizard.cash_handling_charge_value = 1.0
        wizard.action_confirm()
        charge_line = order.order_line.filtered(lambda l: l.is_cash_handling_charge)
        self.assertEqual(len(charge_line), 1)
        self.assertAlmostEqual(charge_line.price_unit, 10.0)

    def test_03_cash_handling_fixed_mode_in_wizard(self):
        """User can switch Cash Handling type to fixed amount in wizard and must enter positive amount."""
        order = self._create_sale_order()
        wizard = self._open_wizard(order.action_add_cash_handling_charge())
        wizard.cash_handling_charge_type = 'fixed'
        wizard.cash_handling_charge_currency_id = self.usd

        wizard.cash_handling_charge_value = 0.0
        with self.assertRaises(ValidationError):
            wizard.action_confirm()

        wizard.cash_handling_charge_value = 75.0
        wizard.action_confirm()

        charge_line = order.order_line.filtered(lambda l: l.is_cash_handling_charge)
        self.assertEqual(len(charge_line), 1)
        self.assertEqual(charge_line.ks_cash_handling_charge_type, 'fixed')
        self.assertAlmostEqual(charge_line.price_unit, 75.0)
        self.assertIn('75 USD Flat', charge_line.name)

    def test_04_transfer_charge_button_opens_wizard_and_adds_line(self):
        """Clicking Add Transfer Charges opens wizard pre-filled with 160 and validates positive values."""
        order = self._create_sale_order()
        action = order.action_add_transfer_charge()
        wizard = self._open_wizard(action)

        self.assertEqual(wizard.charge_mode, 'transfer')
        self.assertAlmostEqual(wizard.transfer_charge_amount, 160.0)
        self.assertEqual(wizard.transfer_charge_currency_id, self.aed)

        for invalid_amt in (0.0, -50.0):
            wizard.transfer_charge_amount = invalid_amt
            with self.assertRaises(ValidationError):
                wizard.action_confirm()

        wizard.transfer_charge_amount = 250.0
        wizard.transfer_charge_currency_id = self.usd
        res = wizard.action_confirm()
        self.assertEqual(res.get('type'), 'ir.actions.act_window_close')

        transfer_lines = order.order_line.filtered(lambda l: l.is_transfer_charge)
        self.assertEqual(len(transfer_lines), 1)
        self.assertAlmostEqual(transfer_lines.price_unit, 250.0)
        self.assertAlmostEqual(transfer_lines.ks_transfer_charge_amount, 250.0)
        self.assertIn('250 USD Flat', transfer_lines.name)
        self.assertTrue(order.has_transfer_charge)

    def test_05_wizard_values_preserved_on_currency_recomputation(self):
        """Recomputing order charges preserves wizard-entered percentage and flat amount."""
        order = self._create_sale_order()
        cash_wiz = self._open_wizard(order.action_add_cash_handling_charge())
        cash_wiz.cash_handling_charge_value = 0.75
        cash_wiz.action_confirm()

        transfer_wiz = self._open_wizard(order.action_add_transfer_charge())
        transfer_wiz.transfer_charge_amount = 200.0
        transfer_wiz.transfer_charge_currency_id = self.usd
        transfer_wiz.action_confirm()

        order._ks_update_charge_lines_currency()

        cash_line = order.order_line.filtered(lambda l: l.is_cash_handling_charge)
        transfer_line = order.order_line.filtered(lambda l: l.is_transfer_charge)
        self.assertAlmostEqual(cash_line.price_unit, 7.5)
        self.assertAlmostEqual(transfer_line.price_unit, 200.0)

    def test_06_non_admin_sales_user_wizard_access(self):
        """Standard internal sales user can open and confirm the charge wizard without AccessError."""
        sales_group = self.env.ref('sales_team.group_sale_salesman')
        internal_group = self.env.ref('base.group_user')
        admin_group = self.env.ref('base.group_system')
        sales_user = self.env['res.users'].search([
            ('share', '=', False),
            ('id', '!=', self.env.ref('base.user_root').id),
            ('groups_id', 'in', internal_group.id),
            ('groups_id', 'not in', admin_group.id),
        ], limit=1)
        self.assertTrue(sales_user, "Expected at least one non-admin internal user for access test")
        sales_user.write({
            'company_ids': [(4, self.company.id)],
            'groups_id': [(4, sales_group.id)],
        })

        order = self._create_sale_order()
        order_as_user = order.with_user(sales_user).with_company(self.company)
        action = order_as_user.action_add_cash_handling_charge()
        wiz_model = self.env['ks.sale.order.charge.wizard'].with_user(sales_user).with_company(self.company)
        wiz_model.check_access('read')
        wiz_model.check_access('create')
        wiz_model.check_access('write')
        wiz = wiz_model.with_context(**action['context']).create({})
        wiz.cash_handling_charge_value = 0.40
        wiz.action_confirm()

        self.assertEqual(len(order.order_line.filtered(lambda l: l.is_cash_handling_charge)), 1)

    def test_07_charge_buttons_state_permissions(self):
        """Charge buttons/actions are allowed in draft/sent and blocked in confirmed sale without edit approval."""
        order = self._create_sale_order()
        self.assertTrue(order.ks_can_add_charges)

        order.action_quotation_sent()
        self.assertTrue(order.ks_can_add_charges)

        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.ks_can_add_charges)

        with self.assertRaises(UserError):
            order.action_add_cash_handling_charge()
        with self.assertRaises(UserError):
            order.action_add_transfer_charge()

    def test_08_foreign_currency_transfer_charge_totals_and_invoice(self):
        """AED 160 transfer charge on USD SO (rate 3.674) must add 43.55 USD to SO totals and invoice."""
        aed_company = self.env['res.company'].create({
            'name': 'Test AED Charges Company',
            'currency_id': self.aed.id,
            'ks_enable_shipping_cash_charges': True,
            'ks_transfer_charge_amount': 160.0,
            'ks_transfer_charge_currency_id': self.aed.id,
        })
        warehouse = self.env['stock.warehouse'].create({
            'name': 'Test AED Charges Warehouse',
            'code': 'TAC',
            'company_id': aed_company.id,
        })
        pricelist_usd = self.env['product.pricelist'].create({
            'name': 'AED Co USD Pricelist',
            'currency_id': self.usd.id,
            'company_id': aed_company.id,
        })
        order = self.env['sale.order'].with_company(aed_company).create({
            'partner_id': self.customer.id,
            'company_id': aed_company.id,
            'warehouse_id': warehouse.id,
            'pricelist_id': pricelist_usd.id,
            'currency_id': self.usd.id,
            'is_exchange': True,
            'rate': 3.674,
            'order_line': [
                (0, 0, {
                    'product_id': self.product.id,
                    'product_uom_qty': 500.0,
                    'price_unit': 310.0,
                    'tax_id': [(5, 0, 0)],
                }),
                (0, 0, {
                    'product_id': self.product.id,
                    'product_uom_qty': 1.0,
                    'price_unit': 155.0,
                    'tax_id': [(5, 0, 0)],
                }),
            ],
        })

        wiz = self._open_wizard(order.action_add_transfer_charge())
        self.assertAlmostEqual(wiz.transfer_charge_amount, 160.0)
        self.assertEqual(wiz.transfer_charge_currency_id, self.aed)
        wiz.action_confirm()

        transfer_line = order.order_line.filtered(lambda l: l.is_transfer_charge)
        self.assertEqual(len(transfer_line), 1)
        self.assertAlmostEqual(transfer_line.ks_transfer_charge_amount, 160.0, places=2)
        self.assertIn('160 AED Flat', transfer_line.name)
        self.assertAlmostEqual(transfer_line.price_unit, 43.55, places=2)
        self.assertAlmostEqual(transfer_line.price_subtotal, 43.55, places=2)
        self.assertAlmostEqual(order.amount_untaxed, 155198.55, places=2)
        self.assertAlmostEqual(order.amount_total, 155198.55, places=2)
        self.assertAlmostEqual(order.tax_totals['base_amount_currency'], 155198.55, places=2)
        self.assertAlmostEqual(order.tax_totals['total_amount_currency'], 155198.55, places=2)
        inv_vals = transfer_line._prepare_invoice_line()
        self.assertAlmostEqual(inv_vals['price_unit'], 43.55, places=2)

    def test_09_foreign_currency_fixed_cash_handling_totals(self):
        """Fixed AED cash handling charge on USD SO must convert for SO totals and tax_totals."""
        aed_company = self.env['res.company'].create({
            'name': 'Test AED Cash Charges Company',
            'currency_id': self.aed.id,
            'ks_enable_shipping_cash_charges': True,
            'ks_cash_handling_charge_type': 'fixed',
            'ks_cash_handling_charge_value': 160.0,
            'ks_cash_handling_charge_currency_id': self.aed.id,
        })
        warehouse = self.env['stock.warehouse'].create({
            'name': 'Test AED Cash Charges Warehouse',
            'code': 'TAC2',
            'company_id': aed_company.id,
        })
        pricelist_usd = self.env['product.pricelist'].create({
            'name': 'AED Co Cash USD Pricelist',
            'currency_id': self.usd.id,
            'company_id': aed_company.id,
        })
        order = self.env['sale.order'].with_company(aed_company).create({
            'partner_id': self.customer.id,
            'company_id': aed_company.id,
            'warehouse_id': warehouse.id,
            'pricelist_id': pricelist_usd.id,
            'currency_id': self.usd.id,
            'is_exchange': True,
            'rate': 3.674,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 10.0,
                'price_unit': 100.0,
                'tax_id': [(5, 0, 0)],
            })],
        })

        wiz = self._open_wizard(order.action_add_cash_handling_charge())
        wiz.action_confirm()

        cash_line = order.order_line.filtered(lambda l: l.is_cash_handling_charge)
        self.assertEqual(len(cash_line), 1)
        self.assertAlmostEqual(cash_line.ks_cash_handling_charge_value, 160.0, places=2)
        self.assertIn('160 AED Flat', cash_line.name)
        self.assertAlmostEqual(cash_line.price_unit, 43.55, places=2)
        self.assertAlmostEqual(cash_line.price_subtotal, 43.55, places=2)
        self.assertAlmostEqual(order.amount_untaxed, 1043.55, places=2)
        self.assertAlmostEqual(order.amount_total, 1043.55, places=2)
        self.assertAlmostEqual(order.tax_totals['base_amount_currency'], 1043.55, places=2)
        self.assertAlmostEqual(order.tax_totals['total_amount_currency'], 1043.55, places=2)
        inv_vals = cash_line._prepare_invoice_line()
        self.assertAlmostEqual(inv_vals['price_unit'], 43.55, places=2)


