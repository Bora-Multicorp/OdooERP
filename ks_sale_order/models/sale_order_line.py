# -*- coding: utf-8 -*-

import logging
from odoo import api, fields, models, _
from odoo.tools import float_compare

_logger = logging.getLogger(__name__)


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    is_cash_handling_charge = fields.Boolean(
        string="Is Cash Handling Charge",
        compute="_compute_charge_flags",
        store=False,
    )
    is_transfer_charge = fields.Boolean(
        string="Is Transfer Charge",
        compute="_compute_charge_flags",
        store=False,
    )
    is_cash_handling_rate_deviation = fields.Boolean(
        string="Cash Handling Rate Changed",
        default=False,
    )
    ks_enable_shipping_cash_charges = fields.Boolean(
        related='order_id.ks_enable_shipping_cash_charges',
        string="Enable Cash Handling & Transfer Charges",
    )
    has_cash_handling_charge = fields.Boolean(
        related='order_id.has_cash_handling_charge',
        string="Has Cash Handling Charge",
    )
    has_transfer_charge = fields.Boolean(
        related='order_id.has_transfer_charge',
        string="Has Transfer Charge",
    )
    ks_cash_handling_charge_type = fields.Selection(
        selection=[
            ('fixed', 'Fixed amount'),
            ('percentage', 'Percentage'),
        ],
        string="Cash Handling Charges Type",
        copy=False,
    )
    ks_cash_handling_charge_value = fields.Float(
        string="Cash Handling Charges Value",
        copy=False,
    )
    ks_cash_handling_charge_currency_id = fields.Many2one(
        'res.currency',
        string="Cash Handling Charge Currency",
        copy=False,
    )
    ks_transfer_charge_amount = fields.Float(
        string="Transfer Charges Amount",
        copy=False,
    )
    ks_transfer_charge_currency_id = fields.Many2one(
        'res.currency',
        string="Transfer Charge Currency",
        copy=False,
    )


    def action_add_cash_handling_charge(self):
        orders = self.mapped('order_id')
        if not orders and self.env.context.get('active_id'):
            orders = self.env['sale.order'].browse(self.env.context.get('active_id'))
        if orders:
            return orders[:1].action_add_cash_handling_charge()
        return

    def action_add_transfer_charge(self):
        orders = self.mapped('order_id')
        if not orders and self.env.context.get('active_id'):
            orders = self.env['sale.order'].browse(self.env.context.get('active_id'))
        if orders:
            return orders[:1].action_add_transfer_charge()
        return



    @api.depends('product_id')
    def _compute_charge_flags(self):
        cash_template = self.env.ref(
            'ks_sale_order.product_template_cash_handling_charges',
            raise_if_not_found=False
        )
        transfer_template = self.env.ref(
            'ks_sale_order.product_template_transfer_charges',
            raise_if_not_found=False
        )
        cash_product = cash_template.product_variant_ids[:1] if cash_template else self.env['product.product']
        transfer_product = transfer_template.product_variant_ids[:1] if transfer_template else self.env['product.product']

        for line in self:
            is_cash = bool(
                line.product_id and (
                    (cash_template and line.product_id.product_tmpl_id == cash_template) or
                    (cash_product and line.product_id == cash_product) or
                    (line.product_id.default_code == 'CASH-HANDLING') or
                    ('CASH HANDLING' in (line.product_id.name or '').upper())
                )
            )
            is_transfer = bool(
                line.product_id and (
                    (transfer_template and line.product_id.product_tmpl_id == transfer_template) or
                    (transfer_product and line.product_id == transfer_product) or
                    (line.product_id.default_code == 'TRANSFER-CHARGES') or
                    ('TRANSFER' in (line.product_id.name or '').upper())
                )
            )
            line.is_cash_handling_charge = is_cash
            line.is_transfer_charge = is_transfer

    @api.depends(
        'product_id', 'product_uom', 'product_uom_qty',
        'ks_transfer_charge_currency_id', 'ks_cash_handling_charge_type', 'ks_cash_handling_charge_currency_id',
        'order_id.pricelist_id', 'order_id.currency_id', 'order_id.rate', 'order_id.is_exchange',
    )
    def _compute_price_unit(self):
        super()._compute_price_unit()
        for line in self:
            if not line.product_id or not line.order_id:
                continue
            if line.is_transfer_charge:
                line._ks_set_transfer_charge_price()
            elif line.is_cash_handling_charge:
                line._ks_set_cash_handling_charge_price()

    @api.onchange('product_id')
    def _onchange_product_id_charge_price(self):
        if self.is_transfer_charge:
            self._ks_set_transfer_charge_price()
        elif self.is_cash_handling_charge:
            self._ks_set_cash_handling_charge_price()

    def _ks_sync_flat_charge_from_price_unit(self, charge_mode, stored_amount, charge_currency):
        """Sync flat charge amount and description when price_unit is edited in SO currency."""
        self.ensure_one()
        order = self.order_id
        so_currency = order._ks_get_so_currency()
        entered_price = self.price_unit or 0.0

        if charge_currency and so_currency and charge_currency != so_currency:
            expected_so_price = order._ks_convert_charge_amount(
                stored_amount or 0.0,
                charge_currency,
                so_currency,
                order,
            )
            precision = so_currency.rounding or 0.01
            if float_compare(entered_price, expected_so_price, precision_rounding=precision) == 0:
                return None, None
            flat_amount = order._ks_convert_charge_amount(
                entered_price,
                so_currency,
                charge_currency,
                order,
            )
        else:
            flat_amount = entered_price

        line_description, _converted = order._ks_prepare_flat_charge_values(
            charge_mode, flat_amount, charge_currency
        )
        return flat_amount, line_description

    @api.onchange('price_unit')
    def _onchange_price_unit_update_charge_description(self):
        for line in self:
            company = line.company_id or (line.order_id and line.order_id.company_id)
            if not line.product_id or not line.order_id or not company or not company.ks_enable_shipping_cash_charges:
                continue
            if line.is_transfer_charge:
                charge_currency = (
                    line.ks_transfer_charge_currency_id
                    or company.ks_transfer_charge_currency_id
                    or company.currency_id
                )
                stored_amount = line.ks_transfer_charge_amount or company.ks_transfer_charge_amount or 0.0
                flat_amount, line_description = line._ks_sync_flat_charge_from_price_unit(
                    'transfer', stored_amount, charge_currency
                )
                if flat_amount is not None:
                    line.ks_transfer_charge_amount = flat_amount
                    line.name = line_description
            elif line.is_cash_handling_charge:
                charge_type = line.ks_cash_handling_charge_type or company.ks_cash_handling_charge_type or 'percentage'
                if charge_type == 'fixed':
                    charge_currency = (
                        line.ks_cash_handling_charge_currency_id
                        or company.ks_cash_handling_charge_currency_id
                        or company.currency_id
                    )
                    stored_amount = (
                        line.ks_cash_handling_charge_value
                        if line.ks_cash_handling_charge_type
                        else (company.ks_cash_handling_charge_value or company.ks_cash_handling_charge_pct or 0.0)
                    )
                    val, line_description = line._ks_sync_flat_charge_from_price_unit(
                        'cash_handling', stored_amount, charge_currency
                    )
                    if val is not None:
                        line.ks_cash_handling_charge_value = val
                        line.name = line_description

    def _ks_set_transfer_charge_price(self):
        self.ensure_one()
        order = self.order_id
        company = self.company_id or order.company_id
        if not company or not company.ks_enable_shipping_cash_charges:
            return

        flat_amount = (
            self.ks_transfer_charge_amount
            if self.ks_transfer_charge_amount
            else (company.ks_transfer_charge_amount or 0.0)
        )
        charge_currency = (
            self.ks_transfer_charge_currency_id
            or company.ks_transfer_charge_currency_id
            or company.currency_id
        )
        line_description, converted_price_unit = order._ks_prepare_flat_charge_values(
            'transfer', flat_amount, charge_currency
        )

        self.price_unit = converted_price_unit
        self.name = line_description

    def _ks_set_cash_handling_charge_price(self):
        self.ensure_one()
        order = self.order_id
        company = self.company_id or order.company_id
        if not company or not company.ks_enable_shipping_cash_charges:
            return

        charge_type = self.ks_cash_handling_charge_type or company.ks_cash_handling_charge_type or 'percentage'
        val = (
            self.ks_cash_handling_charge_value
            if self.ks_cash_handling_charge_type
            else (company.ks_cash_handling_charge_value or company.ks_cash_handling_charge_pct or 0.0)
        )

        if charge_type == 'fixed':
            charge_currency = (
                self.ks_cash_handling_charge_currency_id
                or company.ks_cash_handling_charge_currency_id
                or company.currency_id
            )
            line_description, charge_amount = order._ks_prepare_flat_charge_values(
                'cash_handling', val, charge_currency
            )
        else:
            base_amount = sum(
                l.price_subtotal for l in order.order_line
                if not l.display_type and not order._is_cash_handling_product(l.product_id) and not order._is_transfer_charge_product(l.product_id) and l.id != self.id
            )
            charge_amount = base_amount * (val / 100.0)
            so_currency = order._ks_get_so_currency()
            currency_name = so_currency.name if so_currency else ''
            line_description = _("Cash Handling Charges (%(pct)g%% - %(currency)s)", pct=val, currency=currency_name)

        self.price_unit = charge_amount
        self.name = line_description

    @api.depends(
        'product_uom_qty', 'discount', 'price_unit', 'tax_id',
        'ks_cash_handling_charge_type', 'ks_cash_handling_charge_currency_id',
        'ks_transfer_charge_currency_id',
        'order_id.pricelist_id', 'order_id.currency_id', 'order_id.rate', 'order_id.is_exchange',
    )
    def _compute_amount(self):
        # price_unit is already converted to the SO currency for flat charges.
        super()._compute_amount()


    def _ks_get_stock_location_for_company(self, company, warehouse=None):
        """Get the stock location for a company.
        
        Returns the stock location of the specified warehouse or the main warehouse 
        for the given company. Ensures the location belongs to the specified company.
        
        Args:
            company: res.company record
            warehouse: stock.warehouse record (optional) - if provided, uses this warehouse
            
        Returns:
            stock.location record or False
        """
        if not company:
            return False
        
        # If warehouse is provided and belongs to the company, use it
        if warehouse and warehouse.company_id.id == company.id:
            location = warehouse.lot_stock_id
            if location:
                return location
        
        # Otherwise, search for warehouse with explicit company filter
        warehouse = self.env['stock.warehouse'].search([
            ('company_id', '=', company.id)
        ], limit=1, order='id')
        
        if not warehouse:
            return False
        
        location = warehouse.lot_stock_id
        
        # Double-check: Ensure location belongs to the same company
        # Locations should have company_id directly or inherit from warehouse
        location_company = location.company_id or (location.warehouse_id and location.warehouse_id.company_id)
        if location_company and location_company.id != company.id:
            # Location company doesn't match - this shouldn't happen but safeguard
            _logger.warning(
                "KS Sale Order: Location %s (ID: %s) company (%s) doesn't match requested company %s (ID: %s). "
                "Skipping stock check.",
                location.name, location.id, location_company.name, company.name, company.id
            )
            return False
        
        return location

    def _ks_check_product_availability(self, product, quantity, company, warehouse=None):
        """Check if the requested quantity is available in stock.
        
        Checks the physically available quantity for the product in the 
        company's warehouse stock location. This check is STRICTLY 
        company-specific and only considers stock in the specified company.
        
        Args:
            product: product.product record
            quantity: float, requested quantity
            company: res.company record (must match Sale Order's company)
            warehouse: stock.warehouse record (optional) - if provided, uses this warehouse's location
            
        Returns:
            tuple: (is_available, available_qty) - bool and float
        """
        if not product or not product.is_storable:
            # Non-storable products (services, etc.) don't need stock check
            return True, 0.0
        
        if not company:
            # No company specified - cannot check stock
            _logger.warning(
                "KS Sale Order: No company specified for stock check. Product: %s, Quantity: %s",
                product.display_name if product else 'Unknown', quantity
            )
            return True, 0.0
        
        # Get location for the SPECIFIC company only (use warehouse if provided)
        location = self._ks_get_stock_location_for_company(company, warehouse=warehouse)
        if not location:
            # If no warehouse/location found for this company, log and don't trigger alert
            _logger.info(
                "KS Sale Order: No warehouse/location found for company '%s' (ID: %s). "
                "Product: %s. Skipping stock check.",
                company.name, company.id, product.display_name if product else 'Unknown'
            )
            return True, 0.0
        
        # Get the available quantity using product's qty_available with warehouse context
        # This matches what the user sees in the UI ("On Hand") and includes child locations
        # The location is already company-specific (from warehouse with company_id filter)
        try:
            # Use with_company to ensure we're in the correct company context
            product_with_company = product.with_company(company.id)
            
            # Use warehouse context to get qty_available for the specific warehouse
            # This ensures we get stock in the warehouse's location and all its child locations
            # This matches what users see in the product form ("On Hand")
            if warehouse:
                # Use warehouse context to get stock for this specific warehouse
                product_with_warehouse = product_with_company.with_context(warehouse_id=warehouse.id)
            else:
                # No warehouse specified, use location context
                product_with_warehouse = product_with_company.with_context(location=location.id)
            
            # Get qty_available which includes child locations (matches UI "On Hand")
            # This is company-specific because we used with_company(company.id)
            # Force recomputation to ensure we get the latest stock value
            product_with_warehouse.invalidate_recordset(['qty_available'])
            available_qty = product_with_warehouse.qty_available
            
            _logger.info(
                "KS Sale Order: Stock check - Product: %s (ID: %s), Company: %s (ID: %s), "
                "Location: %s (ID: %s), Warehouse: %s, Requested: %s, Available (qty_available): %s",
                product.display_name, product.id, company.name, company.id,
                location.name, location.id,
                warehouse.name if warehouse else 'Default',
                quantity, available_qty
            )
        except Exception as e:
            _logger.error(
                "KS Sale Order: Error checking stock availability for product %s (ID: %s) "
                "in company %s (ID: %s), location %s (ID: %s): %s",
                product.display_name if product else 'Unknown',
                product.id if product else 'N/A',
                company.name, company.id,
                location.name if location else 'N/A',
                location.id if location else 'N/A',
                str(e)
            )
            # On error, don't trigger alert - assume available
            return True, 0.0
        
        # Check if available quantity is sufficient
        # Only consider it insufficient if available_qty is actually less than requested
        is_available = available_qty >= quantity
        
        return is_available, available_qty

    def _ks_check_product_availability_other_companies(self, product, quantity, exclude_company):
        """Check if the requested quantity is available in other companies.
        
        Checks the physically available quantity for the product in all companies
        except the excluded company.
        
        Args:
            product: product.product record
            quantity: float, requested quantity
            exclude_company: res.company record to exclude from check
            
        Returns:
            list: List of dicts with company name and available quantity
        """
        if not product or not product.is_storable:
            return []
        
        available_in_companies = []
        
        # Get all companies except the excluded one
        all_companies = self.env['res.company'].search([
            ('id', '!=', exclude_company.id)
        ])
        
        for company in all_companies:
            location = self._ks_get_stock_location_for_company(company)
            if location:
                available_qty = self.env['stock.quant']._get_available_quantity(
                    product, location, allow_negative=False
                )
                if available_qty >= quantity:
                    available_in_companies.append({
                        'company': company.name,
                        'available_qty': available_qty,
                    })
        
        return available_in_companies

    def _ks_send_procurement_notification(self, product, quantity, order, available_qty):
        """Send email notification to procurement team about insufficient stock.
        
        Sends an email to all users in the procurement team for the order's company.
        The email includes product details, quantities, order info, and a direct link.
        
        Args:
            product: product.product record
            quantity: float, requested quantity
            order: sale.order record
            available_qty: float, available quantity in stock
        """
        company = order.company_id
        procurement_team = company.ks_sale_procurement_team_user_ids
        
        if not procurement_team:
            _logger.info(
                "KS Sale Order: No procurement team configured for company '%s'. "
                "Skipping stock notification email for order '%s'.",
                company.name, order.name or 'Draft'
            )
            return
        
        # Get the email template
        template = self.env.ref(
            'ks_sale_order.email_template_ks_stock_insufficient_notification',
            raise_if_not_found=False
        )
        
        if not template:
            _logger.warning(
                "KS Sale Order: Email template 'ks_sale_order.email_template_ks_stock_insufficient_notification' "
                "not found. Cannot send stock notification email."
            )
            return
        
        # Get the base URL for the order link
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        order_url = f"{base_url}/web#id={order.id}&model=sale.order&view_type=form"
        
        # Collect recipient emails from procurement team
        recipient_emails = ','.join(
            user.email for user in procurement_team if user.email
        )
        
        if not recipient_emails:
            _logger.warning(
                "KS Sale Order: Procurement team users have no email addresses configured. "
                "Cannot send stock notification email for order '%s'.",
                order.name or 'Draft'
            )
            return
        
        try:
            # Check if product is available in other companies
            other_companies = self._ks_check_product_availability_other_companies(
                product, quantity, company
            )
            
            # Prepare alternate company information for email
            alternate_company_info = None
            if other_companies:
                # Get the first available company (or all if multiple)
                company_names = [c['company'] for c in other_companies]
                if len(company_names) == 1:
                    alternate_company_info = company_names[0]
                else:
                    # Multiple companies: format as "Company1, Company2, and Company3"
                    if len(company_names) == 2:
                        alternate_company_info = f"{company_names[0]} and {company_names[1]}"
                    else:
                        alternate_company_info = f"{', '.join(company_names[:-1])}, and {company_names[-1]}"
            
            # Prepare context values for the email template
            template_ctx = template.with_context(
                product_name=product.display_name,
                requested_qty=quantity,
                available_qty=available_qty,
                order_name=order.name or 'Draft',
                company_name=company.name,
                order_url=order_url,
                alternate_company_name=alternate_company_info,
                has_alternate_company=bool(alternate_company_info),
            )
            
            # Send the email
            template_ctx.send_mail(
                order.id,
                force_send=True,
                email_values={
                    'email_to': recipient_emails,
                }
            )
            
            _logger.info(
                "KS Sale Order: Stock notification email sent to %s for order '%s' "
                "(Product: %s, Requested: %s, Available: %s)",
                recipient_emails, order.name or 'Draft', 
                product.display_name, quantity, available_qty
            )
        except Exception as e:
            _logger.error(
                "KS Sale Order: Failed to send stock notification email for order '%s': %s",
                order.name or 'Draft', str(e)
            )

    # NOTE: _ks_check_and_notify_stock_availability() method has been removed.
    # Stock shortage email notifications are now only sent during Sale Order confirmation
    # via sale_order.action_confirm() -> _ks_check_and_notify_stock_shortage_on_confirm()

    @api.model_create_multi
    def create(self, vals_list):
        filtered_vals_list = []
        for vals in vals_list:
            order_id = vals.get('order_id')
            product_id = vals.get('product_id')
            if order_id and product_id:
                product = self.env['product.product'].browse(product_id)
                order = self.env['sale.order'].browse(order_id)

                is_cash = order._is_cash_handling_product(product)
                is_transfer = order._is_transfer_charge_product(product)

                if is_cash:
                    existing = order.order_line.filtered(lambda l: order._is_cash_handling_product(l.product_id) or l.is_cash_handling_charge)
                    if not existing:
                        existing = self.search([
                            ('order_id', '=', order_id),
                            '|', ('product_id', '=', product.id),
                            '|', ('product_id.default_code', '=', 'CASH-HANDLING'),
                            ('product_id.name', 'ilike', 'CASH HANDLING')
                        ], limit=1)
                    if existing:
                        continue  # Silently skip duplicate Cash Handling Charge line

                if is_transfer:
                    existing = order.order_line.filtered(lambda l: order._is_transfer_charge_product(l.product_id) or l.is_transfer_charge)
                    if not existing:
                        existing = self.search([
                            ('order_id', '=', order_id),
                            '|', ('product_id', '=', product.id),
                            '|', ('product_id.default_code', '=', 'TRANSFER-CHARGES'),
                            ('product_id.name', 'ilike', 'TRANSFER CHARGE')
                        ], limit=1)
                    if existing:
                        continue  # Silently skip duplicate Transfer Charge line

            filtered_vals_list.append(vals)

        if not filtered_vals_list:
            return self.browse()

        return super().create(filtered_vals_list)

    def write(self, values):
        """Override write - stock check removed.
        
        Stock validation has been moved to Sale Order confirmation step.
        Users can now freely modify products/quantities without stock availability checks.
        """
        return super().write(values)

    def _ks_resolve_location_final_fallback(self):
        """Resolve a safe destination location when property_stock_customer is unset."""
        self.ensure_one()
        order = self.order_id
        company = order.company_id or self.env.company
        partner_company = self.env['res.company'].sudo()._find_company_from_partner(order.partner_id.id)
        if partner_company and partner_company != company:
            inter_company_loc = self.env.ref('stock.stock_location_inter_company', raise_if_not_found=False)
            if inter_company_loc and inter_company_loc.active:
                _logger.warning(
                    "Falling back to Inter-company transit location for SO %s (company %s): "
                    "partner %s has empty property_stock_customer.",
                    order.name,
                    company.display_name,
                    order.partner_id.display_name,
                )
                return inter_company_loc

        customer_loc = order.partner_id.with_company(company).property_stock_customer
        if not customer_loc:
            customer_loc = self.env.ref('stock.stock_location_customers', raise_if_not_found=False)
        _logger.warning(
            "Falling back to %s for SO %s (company %s): shipping partner %s has empty property_stock_customer.",
            customer_loc.display_name if customer_loc else False,
            order.name,
            company.display_name,
            order.partner_shipping_id.display_name if order.partner_shipping_id else False,
        )
        return customer_loc

    def _get_location_final(self):
        """Ensure a valid customer location is returned for stock procurements."""
        location = super()._get_location_final()
        if not location:
            location = self._ks_resolve_location_final_fallback()
        return location
