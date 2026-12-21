# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import SQL, float_compare, sql


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    payment_status = fields.Selection(
        selection=[
            ('no_invoice', 'No Invoice'),
            ('unpaid', 'Unpaid'),
            ('partial', 'Partial'),
            ('paid', 'Paid'),
        ],
        string='Payment Status',
        compute='_compute_payment_status',
        store=True,
        readonly=True,
        copy=False,
        help='Payment status: total_invoice_payment_received + ks_advance_payment_amount vs order amount_total.',
    )

    ks_bank_id = fields.Many2one(
        'res.partner.bank',
        string='Bank Information',
        copy=False,
        check_company=False,
        domain="[('id', 'in', ks_available_bank_ids)]",
        help='Bank account details for this Sale Order.',
    )
    ks_available_bank_ids = fields.Many2many(
        'res.partner.bank',
        string='Available Bank Accounts',
        compute='_compute_ks_available_bank_ids',
    )

    def _auto_init(self):
        self._migrate_ks_bank_id_to_partner_bank()
        return super()._auto_init()

    @api.model
    def _migrate_ks_bank_id_to_partner_bank(self):
        """Migrate legacy res.bank IDs in ks_bank_id to res.partner.bank before FK update."""
        self.env.cr.execute(
            """
            SELECT fk.conname
            FROM pg_constraint AS fk
            JOIN pg_class AS c1 ON fk.conrelid = c1.oid
            JOIN pg_class AS c2 ON fk.confrelid = c2.oid
            JOIN pg_attribute AS a1 ON a1.attrelid = c1.oid AND fk.conkey[1] = a1.attnum
            WHERE fk.contype = 'f'
              AND c1.relname = %s
              AND a1.attname = 'ks_bank_id'
              AND c2.relname = 'res_bank'
            """,
            (self._table,),
        )
        legacy_fks = [row[0] for row in self.env.cr.fetchall()]
        if not legacy_fks:
            return
        for conname in legacy_fks:
            sql.drop_constraint(self.env.cr, self._table, conname)
        self.env.cr.execute(
            SQL(
                """
                UPDATE %s AS tbl
                SET ks_bank_id = (
                    SELECT rpb.id
                    FROM res_partner_bank AS rpb
                    LEFT JOIN res_company AS rc ON rc.id = tbl.company_id
                    LEFT JOIN res_bank AS rb ON rb.id = tbl.ks_bank_id
                    WHERE rpb.active IS TRUE
                      AND (
                          rpb.bank_id = tbl.ks_bank_id
                          OR (
                              rb.bic IS NOT NULL
                              AND rb.bic != ''
                              AND rpb.sanitized_acc_number = regexp_replace(UPPER(rb.bic), '[^A-Z0-9]', '', 'g')
                          )
                      )
                    ORDER BY
                        (rpb.partner_id = rc.partner_id) DESC NULLS LAST,
                        (rpb.company_id = tbl.company_id) DESC NULLS LAST,
                        rpb.id ASC
                    LIMIT 1
                )
                WHERE tbl.ks_bank_id IS NOT NULL
                """,
                SQL.identifier(self._table),
            )
        )

    def _ks_get_customer_partners(self):
        self.ensure_one()
        partners = []
        if self.partner_id:
            partners.extend([
                self.partner_id,
                self.partner_id.commercial_partner_id,
                self.partner_id.parent_id,
            ])
        if getattr(self, 'partner_shipping_id', None):
            partners.append(self.partner_shipping_id)
        return [p for p in partners if p]

    def _ks_is_dubai_or_hk_customer(self):
        """Return True if customer country/state/city is Dubai/UAE (AE) or Hong Kong (HK)."""
        self.ensure_one()
        for partner in self._ks_get_customer_partners():
            country = partner.country_id
            code = (country.code or '').strip().upper() if country else ''
            name = (country.name or '').strip().lower() if country else ''
            if code in ('AE', 'HK'):
                return True
            if any(k in name for k in ('dubai', 'emirates', 'hong kong', 'hongkong', 'uae')):
                return True
            state_name = (partner.state_id.name or '').strip().lower() if partner.state_id else ''
            if any(k in state_name for k in ('dubai', 'hong kong', 'hongkong')):
                return True
            city_name = (partner.city or '').strip().lower()
            if any(k in city_name for k in ('dubai', 'hong kong', 'hongkong')):
                return True
        return False

    def _ks_is_export_customer(self):
        """Return True if customer is outside the company country (or non-IN when company country is unset)."""
        self.ensure_one()
        cust_country = False
        for partner in (
            getattr(self, 'partner_shipping_id', False),
            self.partner_id,
            self.partner_id.commercial_partner_id if self.partner_id else False,
            self.partner_id.parent_id if self.partner_id else False,
        ):
            if partner and partner.country_id:
                cust_country = partner.country_id
                break

        company = self.company_id or self.env.company
        comp_country = (
            company.country_id
            or (company.partner_id and company.partner_id.country_id)
        ) if company else False

        if cust_country:
            if comp_country:
                return (cust_country.code or '').upper() != (comp_country.code or '').upper()
            return (cust_country.code or '').upper() != 'IN'

        if self.partner_id and (
            getattr(self.partner_id, 'is_overseas', False)
            or (self.partner_id.commercial_partner_id and getattr(self.partner_id.commercial_partner_id, 'is_overseas', False))
        ):
            return True
        return False

    def _ks_is_export_or_dubai_hk_customer(self):
        self.ensure_one()
        return self._ks_is_dubai_or_hk_customer() or self._ks_is_export_customer()

    @api.depends(
        'company_id',
        'company_id.country_id',
        'company_id.partner_id',
        'company_id.parent_id',
        'partner_id',
        'partner_id.country_id',
        'partner_id.state_id',
        'partner_id.city',
        'partner_id.commercial_partner_id.country_id',
        'partner_id.parent_id.country_id',
        'partner_shipping_id',
        'partner_shipping_id.country_id',
        'partner_shipping_id.state_id',
        'partner_shipping_id.city',
    )
    def _compute_ks_available_bank_ids(self):
        PartnerBank = self.env['res.partner.bank']
        company_partner_ids = list(self.env['res.company'].sudo()._get_company_partner_ids())
        has_partner_company_ids = 'company_ids' in self.env['res.partner']._fields

        for order in self:
            company = order.company_id or self.env.company
            if not company:
                order.ks_available_bank_ids = PartnerBank
                continue

            own_partner_ids = [company.partner_id.id] if company.partner_id else []
            domain = [
                '|',
                ('partner_id', 'in', own_partner_ids),
                ('journal_id.company_id', '=', company.id),
            ]
            parent_company = company.sudo().parent_id
            if parent_company and parent_company.partner_id:
                domain = [
                    '|',
                    '&',
                    ('partner_id', '=', parent_company.partner_id.id),
                    ('company_id', 'in', [False, company.id]),
                    *domain,
                ]

            if order._ks_is_export_or_dubai_hk_customer():
                company_scope_domain = [('company_id', '=', company.id)]
                if has_partner_company_ids:
                    company_scope_domain = [
                        '|',
                        ('company_id', '=', company.id),
                        '&',
                        ('partner_id', 'in', company_partner_ids),
                        ('partner_id.company_ids', 'in', [company.id]),
                    ]
                export_branch = [
                    '&',
                    *company_scope_domain,
                    '|',
                    ('partner_id', 'in', company_partner_ids),
                    ('partner_id.supplier_rank', '=', 0),
                ]
                domain = ['|', *domain, *export_branch]

            order.ks_available_bank_ids = PartnerBank.search(domain)

    @api.onchange('company_id', 'partner_id', 'partner_shipping_id')
    def _onchange_clear_invalid_ks_bank_id(self):
        if self.ks_bank_id and self.ks_bank_id not in self.ks_available_bank_ids:
            self.ks_bank_id = False

    ks_enable_shipping_cash_charges = fields.Boolean(
        related='company_id.ks_enable_shipping_cash_charges',
        string="Enable Cash Handling & Transfer Charges",
    )
    has_cash_handling_charge = fields.Boolean(
        string="Has Cash Handling Charge",
        compute="_compute_charge_line_presence",
    )
    has_transfer_charge = fields.Boolean(
        string="Has Transfer Charge",
        compute="_compute_charge_line_presence",
    )
    ks_can_add_charges = fields.Boolean(
        string="Can Add Charges",
        compute="_compute_ks_can_add_charges",
    )

    def _ks_is_charge_edit_allowed(self):
        """Return True when cash handling / transfer charge lines can be added."""
        self.ensure_one()
        if self.state in ('draft', 'sent'):
            return True
        if self.state == 'sale' and getattr(self, 'ks_edit_approved', False):
            req_user = getattr(self, 'ks_edit_request_user_id', False)
            is_admin = self._is_admin_user() if hasattr(self, '_is_admin_user') else False
            is_pm = getattr(self, 'ks_is_pm_user', False)
            if not req_user or req_user == self.env.user or is_admin or is_pm:
                return True
        return False

    @api.depends('state')
    @api.depends_context('uid')
    def _compute_ks_can_add_charges(self):
        for order in self:
            order.ks_can_add_charges = order._ks_is_charge_edit_allowed()

    def _is_cash_handling_product(self, product):
        if not product:
            return False
        name = (product.name or '').upper().strip()
        code = (product.default_code or '').upper().strip()
        return 'CASH HANDLING' in name or 'CASH-HANDLING' in code or code == 'CASH-HANDLING'

    def _is_transfer_charge_product(self, product):
        if not product:
            return False
        name = (product.name or '').upper().strip()
        code = (product.default_code or '').upper().strip()
        return 'TRANSFER' in name or 'TRANSFER-CHARGES' in code or code == 'TRANSFER-CHARGES'

    @api.depends('order_line', 'order_line.product_id')
    def _compute_charge_line_presence(self):
        for order in self:
            order.has_cash_handling_charge = any(
                order._is_cash_handling_product(line.product_id) or line.is_cash_handling_charge
                for line in order.order_line
            )
            order.has_transfer_charge = any(
                order._is_transfer_charge_product(line.product_id) or line.is_transfer_charge
                for line in order.order_line
            )

    def _ks_get_or_create_charge_product(self, xml_id, default_name, default_code):
        """Helper to find or create service product for charges."""
        # 1. Try search product.product directly by default_code or name
        variant = self.env['product.product'].search([('default_code', '=', default_code)], limit=1)
        if not variant:
            variant = self.env['product.product'].search([('name', '=', default_name)], limit=1)
        if variant:
            tmpl = variant.product_tmpl_id
            updates = {}
            if tmpl.type != 'service':
                updates['type'] = 'service'
            if hasattr(tmpl, 'is_storable') and tmpl.is_storable:
                updates['is_storable'] = False
            if hasattr(tmpl, 'tracking') and tmpl.tracking != 'none':
                updates['tracking'] = 'none'
            if not tmpl.sale_ok:
                updates['sale_ok'] = True
            if tmpl.purchase_ok:
                updates['purchase_ok'] = False
            if updates:
                tmpl.sudo().write(updates)
            return variant

        # 2. Try search product.template by xml_id, default_code, or name
        product_template = self.env.ref(xml_id, raise_if_not_found=False)
        if not product_template:
            product_template = self.env['product.template'].search([
                '|', ('default_code', '=', default_code), ('name', '=', default_name)
            ], limit=1)
        if not product_template:
            create_vals = {
                'name': default_name,
                'default_code': default_code,
                'type': 'service',
                'invoice_policy': 'order',
                'sale_ok': True,
                'purchase_ok': False,
            }
            if hasattr(self.env['product.template'], 'is_storable'):
                create_vals['is_storable'] = False
            if hasattr(self.env['product.template'], 'tracking'):
                create_vals['tracking'] = 'none'
            product_template = self.env['product.template'].sudo().create(create_vals)
        else:
            updates = {}
            if product_template.type != 'service':
                updates['type'] = 'service'
            if hasattr(product_template, 'is_storable') and product_template.is_storable:
                updates['is_storable'] = False
            if hasattr(product_template, 'tracking') and product_template.tracking != 'none':
                updates['tracking'] = 'none'
            if not product_template.sale_ok:
                updates['sale_ok'] = True
            if product_template.purchase_ok:
                updates['purchase_ok'] = False
            if updates:
                product_template.sudo().write(updates)

        # 3. Get variant from template or create one if missing
        variant = product_template.product_variant_ids[:1]
        if not variant:
            variant = self.env['product.product'].search([('product_tmpl_id', '=', product_template.id)], limit=1)
        if not variant:
            variant = self.env['product.product'].sudo().create({
                'product_tmpl_id': product_template.id,
                'default_code': default_code,
            })
        return variant

    def _ks_convert_charge_amount(self, amount, from_currency, to_currency, order=None):
        """Convert charge amount from setting currency to order pricelist currency using exchange rate / order.rate."""
        if not amount or not from_currency or not to_currency or from_currency == to_currency:
            return amount

        order_obj = order or self
        company = order_obj.company_id if order_obj else self.env.company
        date = order_obj.date_order or fields.Date.today() if order_obj else fields.Date.today()

        # 1. Check order manual exchange rate (order.rate or order.ks_exchange_rate)
        order_rate = 0.0
        if order_obj:
            order_rate = getattr(order_obj, 'rate', 0.0) or getattr(order_obj, 'ks_exchange_rate', 0.0) or 0.0

        if order_rate > 0:
            if order_rate > 1.0:
                # E.g. 1 USD = 3.67 AED -> order_rate = 3.67
                if from_currency == company.currency_id and to_currency != company.currency_id:
                    res = amount / order_rate
                elif from_currency != company.currency_id and to_currency == company.currency_id:
                    res = amount * order_rate
                else:
                    res = amount / order_rate
            else:
                # E.g. 1 AED = 0.27248 USD -> order_rate = 0.27248
                if from_currency == company.currency_id and to_currency != company.currency_id:
                    res = amount * order_rate
                elif from_currency != company.currency_id and to_currency == company.currency_id:
                    res = amount / order_rate
                else:
                    res = amount * order_rate
            return to_currency.round(res) if hasattr(to_currency, 'round') else round(res, 2)

        # 2. Try res.currency._get_conversion_rate
        try:
            rate = self.env['res.currency']._get_conversion_rate(from_currency, to_currency, company, date)
            if rate and rate != 1.0:
                res = amount * rate
                return to_currency.round(res) if hasattr(to_currency, 'round') else round(res, 2)
            # Try inverse rate
            inv_rate = self.env['res.currency']._get_conversion_rate(to_currency, from_currency, company, date)
            if inv_rate and inv_rate != 1.0:
                res = amount / inv_rate
                return to_currency.round(res) if hasattr(to_currency, 'round') else round(res, 2)
        except Exception:
            pass

        # 3. Try standard _convert
        try:
            converted = from_currency._convert(amount, to_currency, company, date)
            if converted and converted != amount:
                return converted
        except Exception:
            pass

        # 4. Check rates on currency records relative to company currency
        try:
            to_rate = to_currency.with_company(company).rate or 0.0
            from_rate = from_currency.with_company(company).rate or 0.0
            if to_rate and to_rate != 1.0:
                if to_rate > 1.0:
                    res = amount / to_rate
                else:
                    res = amount * to_rate
                return to_currency.round(res) if hasattr(to_currency, 'round') else round(res, 2)
            elif from_rate and from_rate != 1.0:
                if from_rate > 1.0:
                    res = amount * from_rate
                else:
                    res = amount / from_rate
                return to_currency.round(res) if hasattr(to_currency, 'round') else round(res, 2)
        except Exception:
            pass

        return amount

    def _ks_get_so_currency(self):
        """Return the effective currency for this Sale Order."""
        self.ensure_one()
        return self.currency_id or self.pricelist_id.currency_id or self.company_id.currency_id

    def _ks_prepare_flat_charge_values(self, charge_mode, amount, charge_currency):
        """Return (line_description, converted_price_unit) for a fixed-amount charge line."""
        self.ensure_one()
        so_currency = self._ks_get_so_currency()
        currency_name = charge_currency.name if charge_currency else (so_currency.name or '')
        if charge_mode == 'transfer':
            line_description = _(
                "Transfer Charges (%(amount)g %(currency)s Flat)",
                amount=amount,
                currency=currency_name,
            )
        else:
            line_description = _(
                "Cash Handling Charges (%(amount)g %(currency)s Flat)",
                amount=amount,
                currency=currency_name,
            )
        converted_price_unit = self._ks_convert_charge_amount(amount, charge_currency, so_currency, self)
        return line_description, converted_price_unit

    def _ks_open_charge_wizard(self, charge_mode):
        """Return act_window action to open the charge wizard for cash handling or transfer charges."""
        self.ensure_one()
        view = self.env.ref('ks_sale_order.view_ks_sale_order_charge_wizard_form', raise_if_not_found=False)
        has_access = self.env['ir.model.access'].sudo().search_count([
            ('model_id.model', '=', 'ks.sale.order.charge.wizard'),
            ('perm_read', '=', True),
            ('perm_create', '=', True),
        ])
        if not view or not has_access:
            raise UserError(_(
                "Please upgrade the 'KS Sale Order - Stock Validation' (ks_sale_order) module "
                "in Apps (or restart with -u ks_sale_order) to initialize the charge wizard."
            ))

        company = self.company_id
        context = {
            'default_sale_order_id': self.id,
            'default_charge_mode': charge_mode,
        }
        if charge_mode == 'cash_handling':
            charge_type = company.ks_cash_handling_charge_type or 'percentage'
            charge_value = company.ks_cash_handling_charge_value or company.ks_cash_handling_charge_pct or 0.0
            charge_currency = company.ks_cash_handling_charge_currency_id or company.currency_id
            context.update({
                'default_cash_handling_charge_type': charge_type,
                'default_cash_handling_charge_value': charge_value,
                'default_cash_handling_charge_currency_id': charge_currency.id if charge_currency else False,
            })
            title = _('Add Cash Handling Charges')
        else:
            flat_amount = company.ks_transfer_charge_amount or 0.0
            charge_currency = company.ks_transfer_charge_currency_id or company.currency_id
            context.update({
                'default_transfer_charge_amount': flat_amount,
                'default_transfer_charge_currency_id': charge_currency.id if charge_currency else False,
            })
            title = _('Add Transfer Charges')

        return {
            'name': title,
            'type': 'ir.actions.act_window',
            'res_model': 'ks.sale.order.charge.wizard',
            'view_mode': 'form',
            'view_id': view.id,
            'target': 'new',
            'context': context,
        }

    def action_add_cash_handling_charge(self):
        """Open wizard to configure and add Cash Handling Charge line to sale order."""
        self.ensure_one()
        if not self.company_id.ks_enable_shipping_cash_charges:
            return
        if not self._ks_is_charge_edit_allowed():
            raise UserError(_(
                "Cash Handling Charges can only be added on Quotations or during an approved Edit Request."
            ))

        # Live check: silently skip if Cash Handling Charge line is already present
        if any(self._is_cash_handling_product(line.product_id) or line.is_cash_handling_charge for line in self.order_line):
            return

        return self._ks_open_charge_wizard('cash_handling')

    def _ks_add_cash_handling_charge_line(self, charge_type=None, charge_value=None, charge_currency=None):
        """Create Cash Handling Charge line on sale order using provided or company-default values."""
        self.ensure_one()
        if not self.company_id.ks_enable_shipping_cash_charges:
            return
        if not self._ks_is_charge_edit_allowed():
            raise UserError(_(
                "Cash Handling Charges can only be added on Quotations or during an approved Edit Request."
            ))

        # Live check: silently skip if Cash Handling Charge line is already present
        if any(self._is_cash_handling_product(line.product_id) or line.is_cash_handling_charge for line in self.order_line):
            return

        product = self._ks_get_or_create_charge_product(
            'ks_sale_order.product_template_cash_handling_charges',
            'CASH HANDLING CHARGES',
            'CASH-HANDLING'
        )
        if not product or not product.id:
            return

        if any(line.product_id == product for line in self.order_line):
            return

        base_amount = sum(
            line.price_subtotal for line in self.order_line
            if not line.display_type and not self._is_cash_handling_product(line.product_id) and not self._is_transfer_charge_product(line.product_id)
        )
        charge_type = charge_type or self.company_id.ks_cash_handling_charge_type or 'percentage'
        val = (
            charge_value
            if charge_value is not None
            else (self.company_id.ks_cash_handling_charge_value or self.company_id.ks_cash_handling_charge_pct or 0.0)
        )

        so_currency = self._ks_get_so_currency()

        if charge_type == 'fixed':
            charge_currency = charge_currency or self.company_id.ks_cash_handling_charge_currency_id or self.company_id.currency_id
            line_description, charge_amount = self._ks_prepare_flat_charge_values(
                'cash_handling', val, charge_currency
            )
        else:
            charge_currency = charge_currency or self.company_id.ks_cash_handling_charge_currency_id or self.company_id.currency_id
            charge_amount = base_amount * (val / 100.0)
            currency_name = so_currency.name if so_currency else ''
            line_description = _("Cash Handling Charges (%(pct)g%% - %(currency)s)", pct=val, currency=currency_name)

        line_vals = {
            'order_id': self.id,
            'product_id': product.id,
            'name': line_description,
            'product_uom_qty': 1.0,
            'price_unit': charge_amount,
            'ks_cash_handling_charge_type': charge_type,
            'ks_cash_handling_charge_value': val,
            'ks_cash_handling_charge_currency_id': charge_currency.id if charge_currency else False,
        }
        if product.product_tmpl_id:
            line_vals['product_template_id'] = product.product_tmpl_id.id
        if product.uom_id:
            line_vals['product_uom'] = product.uom_id.id

        new_line = self.env['sale.order.line'].create(line_vals)
        new_line._compute_amount()
        self.invalidate_recordset(['order_line', 'has_cash_handling_charge', 'has_transfer_charge'])
        self._compute_charge_line_presence()
        return new_line

    def action_add_transfer_charge(self):
        """Open wizard to configure and add Transfer Charge line to sale order."""
        self.ensure_one()
        if not self.company_id.ks_enable_shipping_cash_charges:
            return
        if not self._ks_is_charge_edit_allowed():
            raise UserError(_(
                "Transfer Charges can only be added on Quotations or during an approved Edit Request."
            ))

        # Live check: silently skip if Transfer Charge line is already present
        if any(self._is_transfer_charge_product(line.product_id) or line.is_transfer_charge for line in self.order_line):
            return

        return self._ks_open_charge_wizard('transfer')

    def _ks_add_transfer_charge_line(self, flat_amount=None, charge_currency=None):
        """Create Transfer Charge line on sale order using provided or company-default values."""
        self.ensure_one()
        if not self.company_id.ks_enable_shipping_cash_charges:
            return
        if not self._ks_is_charge_edit_allowed():
            raise UserError(_(
                "Transfer Charges can only be added on Quotations or during an approved Edit Request."
            ))

        # Live check: silently skip if Transfer Charge line is already present
        if any(self._is_transfer_charge_product(line.product_id) or line.is_transfer_charge for line in self.order_line):
            return

        product = self._ks_get_or_create_charge_product(
            'ks_sale_order.product_template_transfer_charges',
            'TRANSFER CHARGES',
            'TRANSFER-CHARGES'
        )
        if not product or not product.id:
            return

        if any(line.product_id == product for line in self.order_line):
            return

        flat_amount = flat_amount if flat_amount is not None else (self.company_id.ks_transfer_charge_amount or 0.0)
        charge_currency = charge_currency or self.company_id.ks_transfer_charge_currency_id or self.company_id.currency_id
        line_description, converted_price_unit = self._ks_prepare_flat_charge_values(
            'transfer', flat_amount, charge_currency
        )

        line_vals = {
            'order_id': self.id,
            'product_id': product.id,
            'name': line_description,
            'product_uom_qty': 1.0,
            'price_unit': converted_price_unit,
            'ks_transfer_charge_amount': flat_amount,
            'ks_transfer_charge_currency_id': charge_currency.id if charge_currency else False,
        }
        if product.product_tmpl_id:
            line_vals['product_template_id'] = product.product_tmpl_id.id
        if product.uom_id:
            line_vals['product_uom'] = product.uom_id.id

        new_line = self.env['sale.order.line'].create(line_vals)
        new_line._compute_amount()
        self.invalidate_recordset(['order_line', 'has_cash_handling_charge', 'has_transfer_charge'])
        self._compute_charge_line_presence()
        return new_line

    @api.onchange('pricelist_id', 'currency_id', 'rate', 'is_exchange')
    def _onchange_pricelist_id_update_charges(self):
        """Recompute Transfer & Cash Handling charge lines when pricelist, currency, or rate changes."""
        for order in self:
            if order.pricelist_id and order.pricelist_id.currency_id:
                order.currency_id = order.pricelist_id.currency_id
            order._ks_update_charge_lines_currency()

    def _ks_update_charge_lines_currency(self):
        """Update existing Transfer Charge and Cash Handling Charge lines when order currency/pricelist/rate changes."""
        for order in self:
            if not order.company_id.ks_enable_shipping_cash_charges:
                continue
            so_currency = order._ks_get_so_currency()

            for line in order.order_line:
                # Transfer Charge line
                if order._is_transfer_charge_product(line.product_id) or line.is_transfer_charge:
                    flat_amount = line.ks_transfer_charge_amount or order.company_id.ks_transfer_charge_amount or 0.0
                    charge_currency = line.ks_transfer_charge_currency_id or order.company_id.ks_transfer_charge_currency_id or order.company_id.currency_id
                    line_description, converted_price_unit = order._ks_prepare_flat_charge_values(
                        'transfer', flat_amount, charge_currency
                    )

                    line.write({
                        'name': line_description,
                        'price_unit': converted_price_unit,
                    })
                    line._compute_amount()

                # Cash Handling Charge line
                elif order._is_cash_handling_product(line.product_id) or line.is_cash_handling_charge:
                    base_amount = sum(
                        l.price_subtotal for l in order.order_line
                        if not l.display_type and not order._is_cash_handling_product(l.product_id) and not order._is_transfer_charge_product(l.product_id) and l.id != line.id
                    )
                    charge_type = line.ks_cash_handling_charge_type or order.company_id.ks_cash_handling_charge_type or 'percentage'
                    val = (
                        line.ks_cash_handling_charge_value
                        if line.ks_cash_handling_charge_type
                        else (order.company_id.ks_cash_handling_charge_value or order.company_id.ks_cash_handling_charge_pct or 0.0)
                    )

                    if charge_type == 'fixed':
                        charge_currency = line.ks_cash_handling_charge_currency_id or order.company_id.ks_cash_handling_charge_currency_id or order.company_id.currency_id
                        line_description, charge_amount = order._ks_prepare_flat_charge_values(
                            'cash_handling', val, charge_currency
                        )
                    else:
                        charge_amount = base_amount * (val / 100.0)
                        currency_name = so_currency.name if so_currency else ''
                        line_description = _("Cash Handling Charges (%(pct)g%% - %(currency)s)", pct=val, currency=currency_name)

                    line.write({
                        'name': line_description,
                        'price_unit': charge_amount,
                    })
                    line._compute_amount()


    def _prepare_invoice(self):
        """Copy ks_bank_id from sale order to invoice."""
        invoice_vals = super()._prepare_invoice()
        if self.ks_bank_id:
            invoice_vals['ks_bank_id'] = self.ks_bank_id.id
        return invoice_vals

    @api.depends(
        'amount_total',
        'total_invoice_payment_received',
        'ks_advance_payment_amount',
        'order_line.invoice_lines.move_id.state',
    )
    def _compute_payment_status(self):
        """Compute payment status from total payment received vs order amount_total.
        Total payment = total_invoice_payment_received (from ks_sale_advance_payment) + ks_advance_payment_amount.
        - no_invoice: no posted invoices and no payment received (invoice + advance = 0).
        - paid: total payment received >= order amount_total.
        - partial: some payment received but total < order amount_total.
        - unpaid: posted invoices exist but no payment received yet.
        """
        for order in self:
            invoice_paid = getattr(order, 'total_invoice_payment_received', None) or 0.0
            advance_paid = getattr(order, 'ks_advance_payment_amount', None) or 0.0
            paid_amount = invoice_paid + advance_paid
            order_total = order.amount_total or 0.0

            invoices = order.invoice_ids
            posted = invoices.filtered(lambda m: m.state == 'posted')

            if not posted and float_compare(paid_amount, 0.0, precision_digits=2) <= 0:
                order.payment_status = 'no_invoice'
            elif order_total <= 0:
                order.payment_status = 'paid' if float_compare(paid_amount, 0.0, precision_digits=2) > 0 else 'unpaid'
            elif float_compare(paid_amount, order_total, precision_digits=2) >= 0:
                order.payment_status = 'paid'
            elif float_compare(paid_amount, 0.0, precision_digits=2) > 0:
                order.payment_status = 'partial'
            else:
                order.payment_status = 'unpaid'

    # Fields to track PO creation and notifications
    ks_po_created_for_stock = fields.Boolean(
        string='PO Created for Stock',
        default=False,
        copy=False,
        help='Indicates if a Purchase Order was created for out-of-stock products'
    )
    ks_created_po_id = fields.Many2one(
        'purchase.order',
        string='Created Purchase Order',
        copy=False,
        readonly=True,
        help='Purchase Order created for out-of-stock products (if single PO)'
    )
    ks_created_po_ids = fields.One2many(
        'purchase.order',
        'ks_source_sale_order_id',
        string='Created Purchase Orders',
        readonly=True,
        help='All Purchase Orders created for out-of-stock products'
    )
    ks_created_po_count = fields.Integer(
        string='Purchase Orders Count',
        compute='_compute_ks_created_po_count',
        help='Number of Purchase Orders created for this Sale Order'
    )
    
    @api.depends('ks_created_po_ids')
    def _compute_ks_created_po_count(self):
        """Compute the count of created Purchase Orders"""
        for order in self:
            order.ks_created_po_count = len(order.ks_created_po_ids)
    
    def action_view_created_purchase_orders(self):
        """Open the created Purchase Orders"""
        self.ensure_one()
        if not self.ks_created_po_ids:
            return False
        
        if len(self.ks_created_po_ids) == 1:
            return {
                'name': 'Purchase Order',
                'type': 'ir.actions.act_window',
                'res_model': 'purchase.order',
                'view_mode': 'form',
                'res_id': self.ks_created_po_ids.id,
                'target': 'current',
            }
        else:
            return {
                'name': 'Purchase Orders',
                'type': 'ir.actions.act_window',
                'res_model': 'purchase.order',
                'view_mode': 'tree,form',
                'domain': [('id', 'in', self.ks_created_po_ids.ids)],
                'target': 'current',
            }
    ks_has_insufficient_stock = fields.Boolean(
        string='Has Insufficient Stock',
        compute='_compute_has_insufficient_stock',
        help='True if any product in the order has insufficient stock'
    )

    def _ks_validate_stock_for_confirmation(self):
        """Validate stock availability for all lines before confirming the order.
        
        Checks each order line's product quantity against available stock in the same company.
        - If stock is available in same company: allows confirmation silently (no warning/email/message)
        - If stock is NOT available in same company: blocks confirmation
          - If stock is available in other companies: shows message about other companies
          - Existing email/message notifications continue as before
        
        Raises:
            UserError: If any product has insufficient stock in the same company
        """
        self.ensure_one()
        
        insufficient_products = []
        products_available_in_other_companies = []
        
        for line in self.order_line:
            # Skip display type lines (sections, notes)
            if line.display_type:
                continue
            
            # Skip non-storable products
            if not line.product_id or not line.product_id.is_storable:
                continue
            
            # Check availability in same company - use Sale Order's warehouse if available
            is_available, available_qty = line._ks_check_product_availability(
                line.product_id, 
                line.product_uom_qty, 
                self.company_id,
                warehouse=self.warehouse_id if hasattr(self, 'warehouse_id') and self.warehouse_id else None
            )
            
            if not is_available:
                insufficient_products.append({
                    'product': line.product_id.display_name,
                    'product_id': line.product_id,
                    'requested': line.product_uom_qty,
                    'available': available_qty,
                })
                
                # Check if available in other companies
                other_companies = line._ks_check_product_availability_other_companies(
                    line.product_id,
                    line.product_uom_qty,
                    self.company_id
                )
                
                if other_companies:
                    products_available_in_other_companies.append({
                        'product': line.product_id.display_name,
                        'companies': other_companies,
                    })
        
        # If all products have stock in same company, allow confirmation silently
        if not insufficient_products:
            return
        
        # Stock is insufficient in same company - block confirmation
        # Build error message with all insufficient products
        error_lines = []
        for item in insufficient_products:
            error_lines.append(
                _("• %(product)s: Requested %(requested)s, Available %(available)s",
                  product=item['product'],
                  requested=item['requested'],
                  available=item['available'])
            )
        
        error_msg = _(
            "Cannot confirm order! Insufficient stock for the following products:\n\n"
            "%(products)s\n\n"
            "Company: %(company)s\n\n"
            "Please adjust the quantities or replenish stock before confirming this order.",
            products='\n'.join(error_lines),
            company=self.company_id.name,
        )
        
        # Post message about products available in other companies
        if products_available_in_other_companies:
            other_companies_msg_lines = []
            for item in products_available_in_other_companies:
                company_names = ', '.join([c['company'] for c in item['companies']])
                other_companies_msg_lines.append(
                    _("• %(product)s is available in: %(companies)s",
                      product=item['product'],
                      companies=company_names)
                )
            
            other_companies_msg = _(
                "Note: The following products are available in other companies:\n"
                "%(products)s\n\n"
                "However, stock must be available in %(company)s to confirm this order.",
                products='\n'.join(other_companies_msg_lines),
                company=self.company_id.name
            )
            
            # Post message in order history (chatter)
            self.message_post(
                body=other_companies_msg,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        
        # Raise error to block confirmation
        raise UserError(error_msg)

    @api.onchange('partner_id')
    def _onchange_partner_id_overseas_kyc(self):
        """
        Non-blocking warning shown immediately when a salesperson selects an
        overseas customer whose KYC is not yet approved.

        Vendor partners are skipped — their KYC blocking is handled separately
        and must remain unchanged.
        """
        if not self.partner_id:
            return
        # Skip partners that are vendors — existing vendor KYC logic handles them
        if self.partner_id.supplier_rank > 0 and not self.partner_id.customer_rank:
            return
        if self.partner_id._is_overseas_kyc_incomplete():
            return {
                'warning': {
                    'title': _('KYC Incomplete — Overseas Customer'),
                    'message': _(
                        'The customer "%s" is marked as an Overseas Customer but '
                        'their KYC verification has not been approved yet.\n\n'
                        'You may proceed with this order, but please ensure KYC '
                        'is completed before dispatching goods or processing payment.'
                    ) % self.partner_id.name,
                    'type': 'dialog',
                }
            }

    def _ks_get_overseas_kyc_incomplete_partners(self):
        """
        Return a recordset of orders (from self) whose partner has incomplete
        overseas KYC. Used by action_confirm to decide whether to surface a
        post-confirmation notification.
        """
        return self.filtered(lambda o: o.partner_id._is_overseas_kyc_incomplete())

    def action_confirm(self):
        """Override action_confirm to check stock availability and trigger alerts.

        Stock validation is performed AFTER confirmation:
        - First confirms the order (state changes to 'sale')
        - Then checks all order lines for insufficient stock
        - Sends email notifications to procurement team for all insufficient products
        - Shows alert message if any products have insufficient stock
        - Does NOT block confirmation (allows order to be confirmed)
        - Emails are ONLY sent when order is actually confirmed (state = 'sale')

        Additionally, a non-blocking KYC warning is shown after confirmation when
        the customer is an overseas partner with incomplete KYC. Vendor KYC logic
        is untouched.
        """
        # First, confirm the order (this changes state to 'sale')
        result = super().action_confirm()

        # After confirmation, check stock availability and send notifications
        # Only check orders that were just confirmed (state = 'sale')
        orders_to_check = self.filtered(lambda o: o.state == 'sale')

        # Check stock availability for all lines and send notifications
        for order in orders_to_check:
            order._ks_check_and_notify_stock_shortage_on_confirm()

        # Non-blocking KYC warning for overseas customers with incomplete KYC.
        # The order is already confirmed at this point — this is informational only.
        incomplete_kyc_orders = orders_to_check._ks_get_overseas_kyc_incomplete_partners()
        if incomplete_kyc_orders:
            partner_names = ', '.join(
                incomplete_kyc_orders.mapped('partner_id.name')
            )
            order_refs = ', '.join(incomplete_kyc_orders.mapped('name'))
            next_action = result if isinstance(result, dict) else {'type': 'ir.actions.act_window_close'}
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('KYC Warning — Overseas Customer(s)'),
                    'message': _(
                        'Order(s) %s confirmed successfully.\n'
                        'Note: Customer(s) %s are marked as Overseas but KYC '
                        'approval is pending. Please complete KYC before '
                        'dispatching goods or processing payment.'
                    ) % (order_refs, partner_names),
                    'type': 'warning',
                    'sticky': True,
                    'next': next_action,
                },
            }

        return result
    
    def _ks_check_and_notify_stock_shortage_on_confirm(self):
        """Check stock availability for all order lines and send notifications.
        
        This method is called AFTER Sale Order confirmation (state = 'sale') to:
        - Check all order lines for insufficient stock
        - Send email notifications to procurement team for each insufficient product
        - Post messages in chatter about stock shortages
        - Ensure no duplicate notifications are sent
        
        IMPORTANT: This method is ONLY called from action_confirm() AFTER the order
        is confirmed (state = 'sale'). Emails are NOT sent during draft/edit stages.
        """
        self.ensure_one()
        
        # Safety check: Only process confirmed orders (state = 'sale')
        if self.state != 'sale':
            return
        
        # Track which products we've already notified about to prevent duplicates
        notified_products = set()
        insufficient_products = []
        
        # Check all order lines
        for line in self.order_line:
            # Skip display type lines (sections, notes)
            if line.display_type:
                continue
            
            # Skip non-storable products
            if not line.product_id or not line.product_id.is_storable:
                continue
            
            # Skip if we've already notified for this product
            if line.product_id.id in notified_products:
                continue
            
            # CRITICAL: Only send email if delivery is actually blocked (red indicator in Delivered column)
            # The red indicator appears when stock moves cannot be assigned due to insufficient stock
            delivery_blocked = False
            available_qty = 0.0
            
            # Check if stock moves exist and are blocked
            if line.move_ids:
                # Check if any stock moves cannot be fully assigned due to insufficient stock
                for move in line.move_ids:
                    if move.state in ('confirmed', 'waiting', 'partially_available'):
                        # Move cannot be fully assigned - delivery is blocked
                        # In Odoo 18, use move.quantity (reserved qty from move lines) instead of reserved_availability
                        # move.quantity represents the reserved quantity from move_line_ids
                        reserved_qty = move.quantity or 0.0
                        if move.product_uom_qty > reserved_qty:
                            delivery_blocked = True
                            # Get available quantity for the move's source location
                            available_qty = self.env['stock.quant'].with_company(self.company_id.id)._get_available_quantity(
                                move.product_id, move.location_id, allow_negative=False
                            )
                            break
            else:
                # No stock moves created yet - check if stock is insufficient
                # This handles the case where moves haven't been created yet
                is_available, available_qty = line._ks_check_product_availability(
                    line.product_id,
                    line.product_uom_qty,
                    self.company_id,
                    warehouse=self.warehouse_id if hasattr(self, 'warehouse_id') and self.warehouse_id else None
                )
                if not is_available and available_qty < line.product_uom_qty:
                    delivery_blocked = True
            
            # Only send email if delivery is actually blocked (red indicator condition)
            if delivery_blocked:
                # Track this product to avoid duplicate notifications
                notified_products.add(line.product_id.id)
                
                # Collect product info for summary message
                insufficient_products.append({
                    'product': line.product_id.display_name,
                    'requested': line.product_uom_qty,
                    'available': available_qty,
                })
                
                # Send email notification to procurement team ONLY if stock is actually insufficient
                line._ks_send_procurement_notification(
                    line.product_id,
                    line.product_uom_qty,
                    self,
                    available_qty
                )
                
                # Check if available in other companies and post message
                other_companies = line._ks_check_product_availability_other_companies(
                    line.product_id,
                    line.product_uom_qty,
                    self.company_id
                )
                
                if other_companies:
                    company_names = ', '.join([c['company'] for c in other_companies])
                    other_companies_msg = _(
                        "Note: %(product)s is available in other company(ies): %(companies)s\n"
                        "However, stock must be available in %(current_company)s to fulfill this order.",
                        product=line.product_id.display_name,
                        companies=company_names,
                        current_company=self.company_id.name
                    )
                    
                    # Post message in order history (chatter)
                    self.message_post(
                        body=other_companies_msg,
                        message_type='notification',
                        subtype_xmlid='mail.mt_note',
                    )
        
        # Post summary message in chatter if any products have insufficient stock
        if insufficient_products:
            summary_lines = []
            for item in insufficient_products:
                summary_lines.append(
                    _("• %(product)s: Requested %(requested)s, Available %(available)s",
                      product=item['product'],
                      requested=item['requested'],
                      available=item['available'])
                )
            
            summary_msg = _(
                "⚠️ Stock Shortage Alert: The following products have insufficient stock:\n\n"
                "%(products)s\n\n"
                "Email notifications have been sent to the Procurement Team.",
                products='\n'.join(summary_lines)
            )
            
            self.message_post(
                body=summary_msg,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
    
    @api.depends('order_line.product_id', 'order_line.product_uom_qty', 'state')
    def _compute_has_insufficient_stock(self):
        """Compute if the sale order has any products with insufficient stock"""
        for order in self:
            if order.state in ('sale', 'done', 'cancel'):
                order.ks_has_insufficient_stock = False
                continue
            
            has_insufficient = False
            for line in order.order_line:
                # Skip display type lines (sections, notes)
                if line.display_type:
                    continue
                
                # Skip non-storable products
                if not line.product_id or not line.product_id.is_storable:
                    continue
                
                # Check availability - use Sale Order's warehouse if available
                is_available, available_qty = line._ks_check_product_availability(
                    line.product_id,
                    line.product_uom_qty,
                    order.company_id,
                    warehouse=order.warehouse_id if hasattr(order, 'warehouse_id') and order.warehouse_id else None
                )
                
                if not is_available:
                    has_insufficient = True
                    break
            
            order.ks_has_insufficient_stock = has_insufficient
    
    def _ks_get_out_of_stock_products(self):
        """Get list of products with insufficient stock and their details
        
        Returns:
            list: List of dicts with product, quantity, available_qty, vendor info
        """
        self.ensure_one()
        out_of_stock_products = []
        
        for line in self.order_line:
            # Skip display type lines (sections, notes)
            if line.display_type:
                continue
            
            # Skip non-storable products
            if not line.product_id or not line.product_id.is_storable:
                continue
            
            # Check availability - STRICTLY for this Sale Order's company only
            # This ensures we only check stock in the same company as the Sale Order
            # Use the Sale Order's warehouse if available
            is_available, available_qty = line._ks_check_product_availability(
                line.product_id,
                line.product_uom_qty,
                self.company_id,  # Explicitly use Sale Order's company_id
                warehouse=self.warehouse_id if hasattr(self, 'warehouse_id') and self.warehouse_id else None
            )
            
            if not is_available:
                # Get vendor for the product
                product = line.product_id.with_company(self.company_id)
                seller = product._select_seller(
                    quantity=line.product_uom_qty,
                    date=self.date_order and self.date_order.date() or fields.Date.today(),
                    uom_id=product.uom_po_id
                )
                
                vendor = seller.partner_id if seller else False
                
                out_of_stock_products.append({
                    'product_id': line.product_id,
                    'product_uom_qty': line.product_uom_qty,
                    'product_uom': line.product_uom,
                    'available_qty': available_qty,
                    'vendor': vendor,
                    'seller': seller,
                })
        
        return out_of_stock_products
    
    def _ks_check_and_notify_stock_availability(self):
        """Check if stock is now available and notify SO creator if all products have stock"""
        self.ensure_one()
        
        # Only check if PO was created for stock
        if not self.ks_po_created_for_stock:
            return
        
        # Check if all products now have sufficient stock
        all_available = True
        insufficient_products = []
        
        for line in self.order_line:
            # Skip display type lines (sections, notes)
            if line.display_type:
                continue
            
            # Skip non-storable products
            if not line.product_id or not line.product_id.is_storable:
                continue
            
            # Check availability - STRICTLY for this Sale Order's company only
            # This ensures we only check stock in the same company as the Sale Order
            # Use the Sale Order's warehouse if available
            is_available, available_qty = line._ks_check_product_availability(
                line.product_id,
                line.product_uom_qty,
                self.company_id,  # Explicitly use Sale Order's company_id
                warehouse=self.warehouse_id if hasattr(self, 'warehouse_id') and self.warehouse_id else None
            )
            
            if not is_available:
                all_available = False
                insufficient_products.append({
                    'product': line.product_id.display_name,
                    'requested': line.product_uom_qty,
                    'available': available_qty,
                })
        
        # If all products are now available, notify the SO user/salesperson
        if all_available:
            # Collect recipients: SO creator and salesperson
            recipients = []
            if self.create_uid and self.create_uid.partner_id:
                recipients.append(self.create_uid.partner_id)
            if self.user_id and self.user_id.partner_id and self.user_id.partner_id not in recipients:
                recipients.append(self.user_id.partner_id)
            
            if recipients:
                recipient_partners = [r for r in recipients if r]
                recipient_emails = [r.email for r in recipient_partners if r.email]
                
                # Post message in chatter
                self.message_post(
                    body=_("✅ Stock is now available for your Sale Order!      "
                           "All products now have sufficient stock. You can confirm the Sale Order now."),
                    message_type='notification',
                    subtype_xmlid='mail.mt_comment',
                    partner_ids=[r.id for r in recipient_partners],
                )
                
                # Send email notification to recipients
                if recipient_emails:
                    base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
                    so_url = f"{base_url}/web#id={self.id}&model=sale.order&view_type=form"
                    
                    # Create email body
                    recipient_names = ', '.join([r.name for r in recipient_partners])
                    email_body = _(
                        "<p>Hello %s,</p>"
                        "<p>Good news! Stock is now available for your Sale Order <strong>%s</strong>.</p>"
                        "<p>All products now have sufficient stock. You can confirm the Sale Order now.</p>"
                        "<p><a href='%s'>Click here to view the Sale Order</a></p>"
                        "<p>Best regards,<br/>Odoo System</p>"
                    ) % (recipient_names, self.name or f'SO-{self.id}', so_url)
                    
                    try:
                        mail_values = {
                            'subject': _('Stock Available: Sale Order %s') % (self.name or f'SO-{self.id}'),
                            'body_html': email_body,
                            'email_to': ','.join(recipient_emails),
                            'email_from': self.env.user.email or self.company_id.email or 'noreply@odoo.com',
                            'auto_delete': True,
                            'model': self._name,
                            'res_id': self.id,
                        }
                        mail = self.env['mail.mail'].sudo().create(mail_values)
                        mail.send()
                    except Exception as e:
                        # Log error but don't fail
                        import logging
                        _logger = logging.getLogger(__name__)
                        _logger.warning(
                            "KS Sale Order: Failed to send stock availability email to %s for SO %s: %s",
                            ', '.join(recipient_emails), self.name or f'SO-{self.id}', str(e)
                        )

