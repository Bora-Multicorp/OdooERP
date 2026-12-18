# -*- coding: utf-8 -*-
import re
from odoo import api, Command, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import float_compare, formatLang
from .bank_helpers import (
    extract_bank_info_dict,
    get_available_partner_banks,
    migrate_ks_bank_id_to_partner_bank,
)


class AccountMove(models.Model):
    _inherit = 'account.move'

    # Additional invoice information fields
    type_of_sale = fields.Selection(
        selection=[
            ('high_seas_sale', 'HIGH SEAS SALE'),
            ('igcr', 'IGCR'),
            ('direct', 'DIRECT'),
        ],
        string='Type of Sale',
        compute='_compute_type_of_sale',
        store=True,
        readonly=True,
        copy=False,
    )
    ks_delivery_note = fields.Char(string='Delivery Note')
    ks_supplier_reference = fields.Char(string="Supplier's Reference")
    ks_reference_no_date = fields.Char(string='Reference No. & Date')
    ks_despatch_document_no = fields.Char(string='Despatch Document No.')
    ks_delivery_note_date = fields.Date(string='Delivery Note Date')
    ks_despatched_through = fields.Char(string='Despatched Through')
    ks_vessel_flight_no = fields.Char(string='Vessel / Flight No.')
    ks_place_of_receipt_by_shipper = fields.Char(string='Place of Receipt by Shipper')
    ks_city_port_of_loading = fields.Char(string='City / Port of Loading')
    ks_city_port_of_discharge = fields.Char(string='City / Port of Discharge')
    ks_additional_terms_of_delivery = fields.Char(string='Additional Terms of Delivery')
    ks_export_invoice_pdf_report = fields.Selection(
        selection=[
            ('export_invoice_with_gst', 'Export Invoice With GST'),
            ('export_invoice_with_gst_inr', 'Export Invoice With GST INR'),
            ('export_invoice_without_gst', 'Export Invoice Without GST'),
            ('export_invoice_without_gst_inr', 'Export Invoice Without GST INR'),
        ],
        string='Export invoice pdf report',
    )
    ks_zone = fields.Char(string='Zone', compute='_compute_ks_zone', store=True)
    ks_is_company_indian = fields.Boolean(
        string='Is Company Indian',
        compute='_compute_ks_commercial_invoice_visibility',
        store=True
    )
    ks_is_customer_indian = fields.Boolean(
        string='Is Customer Indian',
        compute='_compute_ks_commercial_invoice_visibility',
        store=True
    )
    ks_show_commercial_invoice = fields.Boolean(
        string='Show Commercial Invoice',
        compute='_compute_ks_commercial_invoice_visibility',
        store=True
    )
    ks_show_domestic_tax_invoice = fields.Boolean(
        string='Show Domestic Tax Invoice',
        compute='_compute_ks_commercial_invoice_visibility',
        store=True
    )
    ks_apply_round_off = fields.Boolean(
        string='Round Off',
        default=False,
        help='If checked, the invoice/bill total is automatically rounded to the nearest integer. '
             'If unchecked, the total is kept as-is.',
    )
    ks_round_off = fields.Float(
        string='Round Off Amount',
        digits=(16, 2),
        compute='_compute_ks_round_off',
        store=True,
        help='Auto-calculated to round the total to the nearest integer when Round Off is checked.',
    )

    @api.depends('invoice_line_ids.sale_line_ids.order_id.type_of_sale')
    def _compute_type_of_sale(self):
        for move in self:
            sale_type = False
            for line in move.invoice_line_ids:
                for sale_line in line.sale_line_ids:
                    if sale_line.order_id.type_of_sale:
                        sale_type = sale_line.order_id.type_of_sale
                        break
                if sale_type:
                    break
            if sale_type:
                move.type_of_sale = sale_type

    def _is_target_type_of_sale_company(self, company_id=None):
        """Check if company is BORA TECHNOVATION PRIVATE LIMITED or Energy Sector."""
        if company_id:
            company = self.env['res.company'].browse(company_id)
        elif hasattr(self, 'company_id') and self.company_id:
            company = self.company_id
        else:
            company = self.env.company
        cname = (company.name or '').upper().strip()
        return (
            'BORA TECHNOVATION PRIVATE LIMITED-ENERGY SECTOR' in cname
            or 'BORA TECHNOVATION PRIVATE LIMITED' in cname
            or 'ENERGY SECTOR' in cname
        )

    def _get_invoice_sequence_next(self, sale_type, company_id=None, seq_date=None):
        company = self.env['res.company'].browse(company_id) if company_id else self.company_id
        if not company:
            company = self.env.company

        type_map = {
            'high_seas_sale': {
                'code': 'account.move.hss',
                'name': f"Customer Invoice (HSS)- {company.name}",
                'keywords': ['HSS', 'HIGH SEAS'],
                'prefix': 'BTPL/HSS/%(y)s/',
            },
            'igcr': {
                'code': 'account.move.igcr',
                'name': f"Customer Invoice (IGCR)- {company.name}",
                'keywords': ['IGCR'],
                'prefix': 'BTPL/IGCR/%(y)s/',
            },
            'direct': {
                'code': 'account.move.direct',
                'name': f"Customer Invoice (DIRECT)- {company.name}",
                'keywords': ['DIRECT'],
                'prefix': 'BTPL/DIRECT/%(y)s/',
            },
        }
        info = type_map.get(sale_type)
        if not info:
            return False

        Sequence = self.env['ir.sequence'].sudo()
        # 1. Search by specific code
        seq = Sequence.search([
            ('code', '=', info['code']),
            ('company_id', 'in', [company.id, False]),
        ], order='company_id desc', limit=1)

        # 2. Search by code 'account.move' matching keywords (must NOT contain PI in prefix)
        if not seq:
            domain = [
                ('code', 'in', ['account.move', 'account.invoice']),
                ('company_id', 'in', [company.id, False]),
                ('prefix', 'not ilike', 'PI'),
            ]
            for kw in info['keywords']:
                seq = Sequence.search(domain + ['|', ('name', 'ilike', kw), ('prefix', 'ilike', kw)], order='company_id desc', limit=1)
                if seq:
                    break

        # 3. Search by any sequence matching keywords for company (must NOT be sale sequence)
        if not seq:
            domain = [
                ('company_id', 'in', [company.id, False]),
                ('code', 'not ilike', 'sale'),
                ('prefix', 'not ilike', 'PI'),
                ('name', 'not ilike', 'Sale'),
            ]
            for kw in info['keywords']:
                seq = Sequence.search(domain + ['|', ('name', 'ilike', kw), ('prefix', 'ilike', kw)], order='company_id desc', limit=1)
                if seq:
                    break

        # 4. If sequence doesn't exist yet, auto-create it
        if not seq:
            seq = Sequence.create({
                'name': info['name'],
                'code': info['code'],
                'company_id': company.id,
                'prefix': info['prefix'],
                'padding': 4,
                'number_increment': 1,
                'number_next_actual': 1,
                'implementation': 'standard',
            })

        return seq.next_by_id(sequence_date=seq_date)

    @api.onchange('type_of_sale')
    def _onchange_type_of_sale(self):
        if self.state == 'draft' and self.type_of_sale and self.move_type in ('out_invoice', 'out_refund'):
            company_id = self.company_id.id or self.env.company.id
            if self._is_target_type_of_sale_company(company_id):
                target_tag = {
                    'high_seas_sale': 'HSS',
                    'igcr': 'IGCR',
                    'direct': 'DIRECT',
                }.get(self.type_of_sale)
                if not self.name or self.name in ('/', 'New') or (target_tag and f"/{target_tag}/" not in self.name):
                    seq_date = self.invoice_date or self.date
                    new_name = self._get_invoice_sequence_next(self.type_of_sale, company_id=company_id, seq_date=seq_date)
                    if new_name:
                        self.name = new_name

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('move_type') in ('out_invoice', 'out_refund'):
                company_id = vals.get('company_id') or self.env.company.id
                sale_type = vals.get('type_of_sale')
                if sale_type and self._is_target_type_of_sale_company(company_id):
                    target_tag = {
                        'high_seas_sale': 'HSS',
                        'igcr': 'IGCR',
                        'direct': 'DIRECT',
                    }.get(sale_type)
                    name = vals.get('name')
                    if not name or name in ('/', 'New') or (target_tag and f"/{target_tag}/" not in name):
                        seq_date = fields.Date.to_date(vals.get('invoice_date') or vals.get('date'))
                        new_name = self._get_invoice_sequence_next(sale_type, company_id=company_id, seq_date=seq_date)
                        if new_name:
                            vals['name'] = new_name
        return super().create(vals_list)

    def write(self, vals):
        if 'ks_apply_round_off' in vals and not self._context.get('skip_readonly_check'):
            for move in self:
                move_state = vals.get('state', move.state)
                if move_state == 'posted' and vals['ks_apply_round_off'] != move.ks_apply_round_off:
                    raise UserError(_("You cannot modify Round Off on a posted move."))
        res = super().write(vals)
        if 'type_of_sale' in vals and vals['type_of_sale']:
            for move in self:
                if move.state == 'draft' and move.move_type in ('out_invoice', 'out_refund'):
                    if move._is_target_type_of_sale_company(move.company_id.id):
                        target_tag = {
                            'high_seas_sale': 'HSS',
                            'igcr': 'IGCR',
                            'direct': 'DIRECT',
                        }.get(vals['type_of_sale'])
                        if not move.name or move.name in ('/', 'New') or (target_tag and f"/{target_tag}/" not in move.name):
                            seq_date = move.invoice_date or move.date
                            new_name = move._get_invoice_sequence_next(vals['type_of_sale'], company_id=move.company_id.id, seq_date=seq_date)
                            if new_name:
                                super(AccountMove, move).write({'name': new_name})
        return res

    def _post(self, soft=True):
        for move in self:
            if move.move_type in ('out_invoice', 'out_refund') and move.type_of_sale:
                if move._is_target_type_of_sale_company(move.company_id.id):
                    if not move.name or move.name in ('/', 'New'):
                        seq_date = move.invoice_date or move.date
                        new_name = move._get_invoice_sequence_next(move.type_of_sale, company_id=move.company_id.id, seq_date=seq_date)
                        if new_name:
                            move.name = new_name
        return super()._post(soft=soft)

    def _get_starting_sequence(self):
        self.ensure_one()
        if self.type_of_sale and self._is_target_type_of_sale_company(self.company_id.id):
            move_date = self.date or self.invoice_date or fields.Date.context_today(self)
            year_part = move_date.strftime('%y')
            if self.type_of_sale == 'high_seas_sale':
                return f"BTPL/HSS/{year_part}/0000"
            elif self.type_of_sale == 'igcr':
                return f"BTPL/IGCR/{year_part}/0000"
            elif self.type_of_sale == 'direct':
                return f"BTPL/DIRECT/{year_part}/0000"
        return super()._get_starting_sequence()

    def _get_last_sequence(self, relaxed=False, with_prefix=None):
        self.ensure_one()
        if self.type_of_sale and self._is_target_type_of_sale_company(self.company_id.id) and with_prefix is None:
            move_date = self.date or self.invoice_date or fields.Date.context_today(self)
            year_part = move_date.strftime('%y')
            prefix_map = {
                'high_seas_sale': f"BTPL/HSS/{year_part}/",
                'igcr': f"BTPL/IGCR/{year_part}/",
                'direct': f"BTPL/DIRECT/{year_part}/",
            }
            target_prefix = prefix_map.get(self.type_of_sale)
            if target_prefix:
                return super()._get_last_sequence(relaxed=relaxed, with_prefix=target_prefix)
        return super()._get_last_sequence(relaxed=relaxed, with_prefix=with_prefix)

    @api.depends(
        'invoice_line_ids.sale_line_ids.order_id.ks_zone',
        'company_id.country_id',
        'company_id.partner_id.country_id',
        'partner_id.country_id',
        'partner_id.commercial_partner_id.country_id',
        'partner_id.parent_id.country_id',
        'partner_shipping_id.country_id'
    )
    def _compute_ks_zone(self):
        for move in self:
            zone = ''
            try:
                for line in move.invoice_line_ids:
                    for sale_line in line.sale_line_ids:
                        if sale_line.order_id and getattr(sale_line.order_id, 'ks_zone', None):
                            zone = sale_line.order_id.ks_zone
                            break
                    if zone:
                        break
            except Exception:
                pass
            if not zone:
                comp_country = move.company_id.country_id or (move.company_id.partner_id and move.company_id.partner_id.country_id)
                cust_country = (move.partner_shipping_id and move.partner_shipping_id.country_id) or \
                               (move.partner_id and move.partner_id.country_id) or \
                               (move.partner_id and move.partner_id.commercial_partner_id and move.partner_id.commercial_partner_id.country_id) or \
                               (move.partner_id and move.partner_id.parent_id and move.partner_id.parent_id.country_id)
                if comp_country and comp_country.code == 'IN' and cust_country and cust_country.code == 'IN':
                    zone = 'india'
            move.ks_zone = zone

    @api.depends(
        'company_id.country_id',
        'company_id.partner_id.country_id',
        'partner_id.country_id',
        'partner_id.commercial_partner_id.country_id',
        'partner_id.parent_id.country_id',
        'partner_shipping_id.country_id'
    )
    def _compute_ks_commercial_invoice_visibility(self):
        for move in self:
            comp_country = move.company_id.country_id or (move.company_id.partner_id and move.company_id.partner_id.country_id)
            is_comp_indian = bool(comp_country and comp_country.code == 'IN')

            cust_country = (move.partner_shipping_id and move.partner_shipping_id.country_id) or \
                           (move.partner_id and move.partner_id.country_id) or \
                           (move.partner_id and move.partner_id.commercial_partner_id and move.partner_id.commercial_partner_id.country_id) or \
                           (move.partner_id and move.partner_id.parent_id and move.partner_id.parent_id.country_id)
            is_cust_indian = bool(cust_country and cust_country.code == 'IN')

            move.ks_is_company_indian = is_comp_indian
            move.ks_is_customer_indian = is_cust_indian
            move.ks_show_commercial_invoice = not (is_comp_indian and is_cust_indian)
            move.ks_show_domestic_tax_invoice = is_comp_indian and is_cust_indian

    def get_extra_print_items(self):
        """Override to remove standard Odoo 'PDF' extra print item from gear menu."""
        return []


    # Bank details for invoice (copied from sale order ks_bank_id when invoice is created from SO)
    ks_bank_id = fields.Many2one(
        'res.partner.bank',
        string='Bank Information',
        copy=False,
        check_company=False,
        domain="[('id', 'in', ks_available_bank_ids)]",
        help='Bank account details for this Invoice. Filled from Sale Order when invoice is created from SO.',
    )
    ks_available_bank_ids = fields.Many2many(
        'res.partner.bank',
        string='Available Bank Accounts',
        compute='_compute_ks_available_bank_ids',
    )

    def _auto_init(self):
        migrate_ks_bank_id_to_partner_bank(self.env.cr, self._table)
        return super()._auto_init()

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
        for move in self:
            move.ks_available_bank_ids = get_available_partner_banks(move)

    @api.onchange('company_id', 'partner_id', 'partner_shipping_id')
    def _onchange_clear_invalid_ks_bank_id(self):
        if self.ks_bank_id and self.ks_bank_id not in self.ks_available_bank_ids:
            self.ks_bank_id = False

    def get_amount_in_words_aed(self, amount):
        """Convert amount to words in AED currency in the format: UAE Dirham [amount in words] and [fils] fils Only"""
        self.ensure_one()
        try:
            from num2words import num2words
            
            # Split integer and decimal parts
            integral, _sep, fractional = f"{amount:.2f}".partition('.')
            integer_value = int(integral)
            fractional_value = int(fractional or 0)
            
            # Get language
            lang = self.env['res.lang']._lang_get(self.env.user.lang or 'en_US')
            lang_code = lang.iso_code if lang and hasattr(lang, 'iso_code') else 'en'
            
            # Convert to words
            if fractional_value == 0:
                words = num2words(integer_value, lang=lang_code).title()
                # Remove commas and replace "And" with "and" to match the format
                words = words.replace(",", "").replace(" And ", " and ").replace(" And", " and")
                return f"UAE Dirham {words} Only"
            else:
                words_integer = num2words(integer_value, lang=lang_code).title()
                words_fractional = num2words(fractional_value, lang=lang_code).title()
                # Remove commas and replace "And" with "and" to match the format
                words_integer = words_integer.replace(",", "").replace(" And ", " and ").replace(" And", " and")
                words_fractional = words_fractional.replace(",", "").replace(" And ", " and ").replace(" And", " and")
                # Format: UAE Dirham [amount] and [fils] fils Only (fils in lowercase, "and" lowercase)
                return f"UAE Dirham {words_integer} and {words_fractional} fils Only"
        except ImportError:
            # num2words not installed - try using currency's amount_to_text
            try:
                aed_currency = self.env['res.currency'].search([('name', '=', 'AED')], limit=1)
                if not aed_currency:
                    aed_currency = self.env['res.currency'].search([('symbol', '=', 'AED')], limit=1)
                
                if aed_currency:
                    result = aed_currency.amount_to_text(amount)
                    if result and result.strip():
                        # Format the result to match desired format
                        if "UAE Dirham" not in result:
                            result = result.replace("Dirham", "UAE Dirham", 1)
                        result = result.replace("Fils", "fils")
                        return result
            except Exception:
                pass
            
            # Final fallback - return formatted number
            integral, _sep, fractional = f"{amount:.2f}".partition('.')
            integer_value = int(integral)
            fractional_value = int(fractional or 0)
            if fractional_value == 0:
                return f"UAE Dirham {integer_value} Only"
            else:
                return f"UAE Dirham {integer_value} and {fractional_value} fils Only"
        except Exception:
            # Any other error - return formatted number
            integral, _sep, fractional = f"{amount:.2f}".partition('.')
            integer_value = int(integral)
            fractional_value = int(fractional or 0)
            if fractional_value == 0:
                return f"UAE Dirham {integer_value} Only"
            else:
                return f"UAE Dirham {integer_value} and {fractional_value} fils Only"

    def get_amount_in_words_currency(self, amount, currency):
        """Convert amount to words for any currency using res.currency.amount_to_text.

        INR must use the Indian numbering system (lakh/crore) rather than the
        international system (million), so it is routed to get_amount_in_words_inr.
        """
        self.ensure_one()
        if not currency or amount is None:
            return ''
        if currency.name == 'INR':
            return self.get_amount_in_words_inr(amount)
        if currency.name == 'AED':
            return self.get_amount_in_words_aed(amount)
        try:
            return currency.amount_to_text(amount) or ''
        except Exception:
            return ''

    def get_amount_in_words_inr(self, amount):
        """Convert amount to words in INR currency using the Indian numbering
        system (lakh/crore), independent of the user's UI language."""
        self.ensure_one()
        try:
            from num2words import num2words

            # Split integer and decimal parts
            integral, _sep, fractional = f"{amount:.2f}".partition('.')
            integer_value = int(integral)
            fractional_value = int(fractional or 0)

            # Indian currency always uses Indian numbering (lakh/crore), regardless of UI language
            lang_code = 'en_IN'

            # Convert to words
            if fractional_value == 0:
                words = num2words(integer_value, lang=lang_code).title()
                words = words.replace(",", "").replace(" And ", " and ").replace(" And", " and")
                return f"INR {words} Only"
            else:
                words_integer = num2words(integer_value, lang=lang_code).title()
                words_fractional = num2words(fractional_value, lang=lang_code).title()
                words_integer = words_integer.replace(",", "").replace(" And ", " and ").replace(" And", " and")
                words_fractional = words_fractional.replace(",", "").replace(" And ", " and ").replace(" And", " and")
                return f"INR {words_integer} and {words_fractional} Paise Only"
        except ImportError:
            # Fallback
            integral, _sep, fractional = f"{amount:.2f}".partition('.')
            integer_value = int(integral)
            fractional_value = int(fractional or 0)
            if fractional_value == 0:
                return f"INR {integer_value} Only"
            else:
                return f"INR {integer_value} and {fractional_value} Paise Only"
        except Exception:
            integral, _sep, fractional = f"{amount:.2f}".partition('.')
            integer_value = int(integral)
            fractional_value = int(fractional or 0)
            if fractional_value == 0:
                return f"INR {integer_value} Only"
            else:
                return f"INR {integer_value} and {fractional_value} Paise Only"

    def format_number(self, value, digits=2):
        """Format number with specified decimal places"""
        self.ensure_one()
        return formatLang(self.env, value, digits=digits)

    def format_rate(self, value):
        """Format a tax rate: show decimals only when needed (e.g. 2.5 → '2.5', 9.0 → '9')."""
        self.ensure_one()
        if value != int(value):
            return formatLang(self.env, value, digits=2).rstrip('0').rstrip('.')
        return formatLang(self.env, value, digits=0)

    def _get_tax_type(self, tax):
        """Return 'cgst', 'sgst', 'igst' or None for a tax record."""
        try:
            if hasattr(tax, 'l10n_in_tax_type') and tax.l10n_in_tax_type:
                return tax.l10n_in_tax_type
        except Exception:
            pass
        name = (tax.name or '').lower()
        if 'igst' in name:
            return 'igst'
        if 'cgst' in name:
            return 'cgst'
        if 'sgst' in name or 'utgst' in name:
            return 'sgst'
        return None

    def _resolve_invoice_tax_rates(self, taxes):
        """Return list of (tax_type, rate) tuples, respecting group tax parent type."""
        result = []
        for tax in taxes:
            if tax.amount_type == 'group' and tax.children_tax_ids:
                parent_type = self._get_tax_type(tax)
                if parent_type in ('cgst', 'sgst', 'igst'):
                    total_rate = sum(c.amount for c in tax.children_tax_ids)
                    result.append((parent_type, total_rate))
                else:
                    for child in tax.children_tax_ids:
                        child_type = self._get_tax_type(child)
                        if child_type:
                            result.append((child_type, child.amount))
            else:
                tax_type = self._get_tax_type(tax)
                if tax_type:
                    result.append((tax_type, tax.amount))
        return result

    def get_invoice_gst_tax_info(self):
        """Returns GST tax breakdown (CGST/SGST/IGST) for domestic India invoices.
        Same structure as sale_order.get_sale_gst_tax_info().
        Returns dict with 'groups' list and totals.
        """
        self.ensure_one()
        tax_groups = {}
        for line in self.get_printable_invoice_lines():
            cgst_rate = sgst_rate = igst_rate = 0.0
            for tax_type, rate in self._resolve_invoice_tax_rates(line.tax_ids):
                if tax_type == 'cgst':
                    cgst_rate += rate
                elif tax_type == 'sgst':
                    sgst_rate += rate
                elif tax_type == 'igst':
                    igst_rate += rate
            key = (cgst_rate, sgst_rate, igst_rate)
            if key not in tax_groups:
                tax_groups[key] = {
                    'taxable_amount': 0.0,
                    'cgst_rate': cgst_rate, 'cgst_amount': 0.0,
                    'sgst_rate': sgst_rate, 'sgst_amount': 0.0,
                    'igst_rate': igst_rate, 'igst_amount': 0.0,
                }
            subtotal = line.price_subtotal
            tax_groups[key]['taxable_amount'] += subtotal
            tax_groups[key]['cgst_amount'] += subtotal * cgst_rate / 100.0
            tax_groups[key]['sgst_amount'] += subtotal * sgst_rate / 100.0
            tax_groups[key]['igst_amount'] += subtotal * igst_rate / 100.0

        groups = list(tax_groups.values())
        return {
            'groups': groups,
            'total_taxable': sum(g['taxable_amount'] for g in groups),
            'total_cgst': sum(g['cgst_amount'] for g in groups),
            'total_sgst': sum(g['sgst_amount'] for g in groups),
            'total_igst': sum(g['igst_amount'] for g in groups),
        }

    def get_invoice_line_tax_rates(self, line):
        """Return (cgst_rate, sgst_rate, igst_rate) for an invoice line."""
        cgst_rate = sgst_rate = igst_rate = 0.0
        for tax_type, rate in self._resolve_invoice_tax_rates(line.tax_ids):
            if tax_type == 'cgst':
                cgst_rate += rate
            elif tax_type == 'sgst':
                sgst_rate += rate
            elif tax_type == 'igst':
                igst_rate += rate
        return cgst_rate, sgst_rate, igst_rate

    def _is_igst_tax(self, tax):
        """Check if tax is IGST type safely"""
        try:
            if hasattr(tax, 'l10n_in_tax_type') and tax.l10n_in_tax_type == 'igst':
                return True
        except:
            pass
        return False

    def get_igst_tax_info(self):
        """Get IGST tax information grouped by HSN code (or any tax if IGST not found)"""
        self.ensure_one()
        tax_info = {}

        # Build a map: invoice_line -> tax_amount from actual journal tax lines (posted invoices)
        # tax journal lines have display_type == 'tax' and are linked via tax_line_id
        # We match them back to invoice lines via tax_repartition_line_id -> invoice_line_ids
        line_tax_amounts = {}  # {invoice_line_id: total_tax_amount}

        tax_journal_lines = self.line_ids.filtered(
            lambda l: l.display_type == 'tax' and l.tax_line_id
        )
        for tl in tax_journal_lines:
            # amount_currency holds value in invoice currency; balance is in company currency
            tax_amt = abs(tl.amount_currency) if tl.amount_currency else abs(tl.balance)
            # Link back to the invoice line via move_id lines with same tax
            # Best proxy: distribute proportionally or just accumulate per tax
            # Store keyed by tax_line_id so we can match to invoice lines below
            tax_key = tl.tax_line_id.id
            if tax_key not in line_tax_amounts:
                line_tax_amounts[tax_key] = 0.0
            line_tax_amounts[tax_key] += tax_amt

        # Get all invoice lines with products
        for line in self.invoice_line_ids.filtered(
            lambda l: l.display_type not in ('line_section', 'line_note') and l.product_id
        ):
            hsn_code = self.get_line_hsn_code(line)

            # Prefer IGST taxes, fall back to any tax
            line_taxes = line.tax_ids.filtered(lambda t: self._is_igst_tax(t))
            if not line_taxes and line.tax_ids:
                line_taxes = line.tax_ids

            if line_taxes:
                tax_rate = line_taxes[0].amount
                taxable_amount = line.price_subtotal

                # Compute tax amount: use line.price_total - line.price_subtotal
                # which Odoo computes correctly for both draft and posted invoices
                line_tax_amount = line.price_total - line.price_subtotal

                key = f"{hsn_code}_{tax_rate}"
                if key not in tax_info:
                    tax_info[key] = {
                        'hsn_code': hsn_code,
                        'taxable_amount': 0.0,
                        'tax_rate': tax_rate,
                        'tax_amount': 0.0,
                    }
                tax_info[key]['taxable_amount'] += taxable_amount
                tax_info[key]['tax_amount'] += line_tax_amount
            else:
                if hsn_code:
                    key = f"{hsn_code}_0"
                    if key not in tax_info:
                        tax_info[key] = {
                            'hsn_code': hsn_code,
                            'taxable_amount': 0.0,
                            'tax_rate': 0.0,
                            'tax_amount': 0.0,
                        }
                    tax_info[key]['taxable_amount'] += line.price_subtotal

        # If price_total - price_subtotal gave 0 (can happen on some edge cases),
        # fall back to actual tax journal lines distributed by taxable ratio
        total_tax_from_lines = sum(d['tax_amount'] for d in tax_info.values())
        if total_tax_from_lines == 0.0 and tax_journal_lines:
            total_taxable = sum(d['taxable_amount'] for d in tax_info.values()) or 1.0
            total_journal_tax = sum(
                abs(tl.amount_currency) if tl.amount_currency else abs(tl.balance)
                for tl in tax_journal_lines
            )
            # Get rate from first tax journal line
            first_tax = tax_journal_lines[0].tax_line_id
            for key, data in tax_info.items():
                ratio = data['taxable_amount'] / total_taxable
                data['tax_amount'] = total_journal_tax * ratio
                if data['tax_rate'] == 0.0:
                    data['tax_rate'] = first_tax.amount

        # Group by HSN code (combine if same HSN, different rates)
        final_tax_info = {}
        for key, data in tax_info.items():
            hsn = data['hsn_code']
            if hsn not in final_tax_info:
                final_tax_info[hsn] = {
                    'taxable_amount': 0.0,
                    'tax_rate': data['tax_rate'],
                    'tax_amount': 0.0,
                }
            final_tax_info[hsn]['taxable_amount'] += data['taxable_amount']
            final_tax_info[hsn]['tax_amount'] += data['tax_amount']
            if data['tax_rate'] > final_tax_info[hsn]['tax_rate']:
                final_tax_info[hsn]['tax_rate'] = data['tax_rate']

        return final_tax_info

    def get_igst_tax_details(self):
        """Get IGST tax rate and amount from invoice tax lines (or any tax if IGST not found)"""
        self.ensure_one()
        igst_rate = 18.0  # Default rate
        igst_amount = 0.0
        
        # Get tax lines (use balance for credit/debit, or amount_currency for currency)
        tax_lines = self.line_ids.filtered(lambda l: l.display_type == 'tax' and l.tax_line_id)
        
        # First, try to find IGST tax lines
        igst_tax_lines = []
        other_tax_lines = []
        
        for tax_line in tax_lines:
            tax = tax_line.tax_line_id
            if self._is_igst_tax(tax):
                igst_tax_lines.append(tax_line)
            else:
                other_tax_lines.append(tax_line)
        
        # Use IGST if available, otherwise use any tax
        tax_lines_to_use = igst_tax_lines if igst_tax_lines else other_tax_lines
        
        for tax_line in tax_lines_to_use:
            tax = tax_line.tax_line_id
            # Use the tax rate from the tax definition
            igst_rate = tax.amount
            # Calculate tax amount: prefer amount_currency (in invoice currency) over balance
            if tax_line.amount_currency:
                # Use amount_currency which is in the invoice currency
                igst_amount += abs(tax_line.amount_currency)
            else:
                # Fallback to balance if amount_currency not available
                igst_amount += abs(tax_line.balance)
        
        # If no tax lines found, try to calculate from invoice lines
        if igst_amount == 0.0 and self.amount_tax > 0:
            # Get tax from invoice lines
            for line in self.invoice_line_ids.filtered(lambda l: l.display_type not in ('line_section', 'line_note') and l.tax_ids):
                # Prefer IGST, but use any tax if IGST not found
                line_taxes = line.tax_ids.filtered(lambda t: self._is_igst_tax(t))
                if not line_taxes:
                    line_taxes = line.tax_ids
                
                if line_taxes:
                    igst_rate = line_taxes[0].amount
                    break
            
            # Use total tax amount as fallback
            igst_amount = self.amount_tax
        
        return {
            'rate': igst_rate,
            'amount': igst_amount,
        }

    def get_sale_order_info(self):
        """Get sales order information from invoice — returns the first linked SO."""
        self.ensure_one()
        sale_orders = self.line_ids.mapped('sale_line_ids.order_id')
        if sale_orders:
            return sale_orders[0]
        # Fallback: try to get from invoice_origin
        if self.invoice_origin:
            sale_order = self.env['sale.order'].search([('name', '=', self.invoice_origin)], limit=1)
            if sale_order:
                return sale_order
        return False

    def get_all_sale_orders(self):
        """Return all sale orders linked to this invoice (deduplicated, ordered)."""
        self.ensure_one()
        sale_orders = self.line_ids.mapped('sale_line_ids.order_id')
        if not sale_orders and self.invoice_origin:
            origins = [o.strip() for o in self.invoice_origin.split(',')]
            sale_orders = self.env['sale.order'].search([('name', 'in', origins)])
        return sale_orders

    def get_all_sale_order_names(self):
        """Return comma-separated names of all sale orders linked to this invoice."""
        self.ensure_one()
        sale_orders = self.get_all_sale_orders()
        if not sale_orders:
            return ''
        return ', '.join(sale_orders.mapped('name'))

    def get_all_buyer_order_references(self):
        """Return comma-separated Customer Reference (client_order_ref) from linked
        sale orders, falling back to invoice Customer Reference (ref).
        """
        self.ensure_one()
        sale_orders = self.get_all_sale_orders()
        refs = list(dict.fromkeys(
            so.client_order_ref.strip()
            for so in sale_orders
            if so.client_order_ref and so.client_order_ref.strip()
        ))
        if refs:
            return ', '.join(refs)
        return (self.ref or '').strip()

    def get_purchase_order_info(self):
        """Get purchase order information from invoice — returns the first linked PO."""
        self.ensure_one()
        purchase_orders = self.line_ids.mapped('purchase_line_id.order_id')
        if purchase_orders:
            return purchase_orders[0]
        # Fallback: try to get from invoice_origin
        if self.invoice_origin:
            origins = [o.strip() for o in self.invoice_origin.split(',')]
            purchase_order = self.env['purchase.order'].search([('name', 'in', origins)], limit=1)
            if purchase_order:
                return purchase_order
        return False

    def get_all_purchase_orders(self):
        """Return all purchase orders linked to this invoice (deduplicated, ordered)."""
        self.ensure_one()
        purchase_orders = self.line_ids.mapped('purchase_line_id.order_id')
        if not purchase_orders and self.invoice_origin:
            origins = [o.strip() for o in self.invoice_origin.split(',')]
            purchase_orders = self.env['purchase.order'].search([('name', 'in', origins)])
        return purchase_orders

    def get_all_purchase_order_names(self):
        """Return comma-separated names of all purchase orders linked to this invoice."""
        self.ensure_one()
        pos = self.get_all_purchase_orders()
        if not pos:
            return ''
        return ', '.join(pos.mapped('name'))

    def get_terms_and_conditions(self):
        """Returns terms and conditions from linked Sale Order (note), linked Purchase Order (notes), or Invoice narration."""
        self.ensure_one()
        so = self.get_sale_order_info()
        if so and getattr(so, 'note', None):
            return so.note
        po = self.get_purchase_order_info()
        if po and getattr(po, 'notes', None):
            return po.notes
        if self.narration:
            return self.narration
        return False

    def get_payment_terms_name(self):
        """Returns payment term name from invoice, linked sale order, or linked purchase order."""
        self.ensure_one()
        if self.invoice_payment_term_id:
            return self.invoice_payment_term_id.name or ''
        so = self.get_sale_order_info()
        if so and so.payment_term_id:
            return so.payment_term_id.name or ''
        po = self.get_purchase_order_info()
        if po and po.payment_term_id:
            return po.payment_term_id.name or ''
        return ''

    def get_invoice_inr_rate(self):
        """Get INR conversion rate from linked sale order's rate field."""
        self.ensure_one()
        sale_order = self.get_sale_order_info()
        if sale_order:
            rate = getattr(sale_order, 'rate', 0.0) or getattr(sale_order, 'ks_exchange_rate', 0.0) or 0.0
            if rate > 0:
                return rate
        # fallback to system rate
        inr = self.env['res.currency'].search([('name', '=', 'INR')], limit=1)
        if inr and self.currency_id and self.currency_id != inr:
            try:
                from odoo import fields as ofields
                return self.env['res.currency']._get_conversion_rate(
                    self.currency_id, inr, self.company_id, ofields.Date.today()
                )
            except Exception:
                pass
        return 1.0

    def get_company_pan(self):
        """Get company PAN number (Indian localization field)"""
        self.ensure_one()
        try:
            return self.company_id.l10n_in_pan or ''
        except Exception:
            return ''

    def get_company_iec(self):
        """Get company IEC number"""
        self.ensure_one()
        try:
            return self.company_id.iec_no or ''
        except Exception:
            return ''

    def get_line_hsn_code(self, line):
        """Get HSN/SAC code from product template"""
        try:
            # Get HSN/SAC code from product template (primary source)
            if line.product_id and line.product_id.product_tmpl_id:
                if hasattr(line.product_id.product_tmpl_id, 'l10n_in_hsn_code') and line.product_id.product_tmpl_id.l10n_in_hsn_code:
                    return line.product_id.product_tmpl_id.l10n_in_hsn_code
        except:
            pass
        
        # Fallback: Try to get from invoice line (if overridden)
        try:
            if hasattr(line, 'l10n_in_hsn_code') and line.l10n_in_hsn_code:
                return line.l10n_in_hsn_code
        except:
            pass
        
        return ''

    def get_line_description(self, line):
        """Return the line description showing part_code in square brackets instead
        of default_code; if part_code is absent or null, show default_code in square brackets.
        If item is a variant and its template has part_code available, show part_code for variant item too,
        else show default_code of the variant.
        """
        line = line.sudo()
        name = (line.name or '').strip()
        product = line.product_id.sudo() if line.product_id else False
        if not product:
            return line.name or ''

        tmpl = product.product_tmpl_id.sudo() if (hasattr(product, 'product_tmpl_id') and product.product_tmpl_id) else False

        # 1. Check variant's part_code, then fallback to template's part_code
        part_code = (getattr(product, 'part_code', False) or '').strip()
        if not part_code and tmpl:
            part_code = (getattr(tmpl, 'part_code', False) or '').strip()

        # 2. Check variant's default_code, then fallback to template's default_code
        default_code = (getattr(product, 'default_code', False) or '').strip()
        if not default_code and tmpl:
            default_code = (getattr(tmpl, 'default_code', False) or '').strip()

        code = part_code or default_code
        if code.startswith('[') and code.endswith(']'):
            code = code[1:-1].strip()

        if not code:
            return name or getattr(product, 'display_name', False) or getattr(product, 'name', '') or ''

        code_prefix = f"[{code}]"
        if not name:
            prod_name = (getattr(product, 'display_name', False) or getattr(product, 'name', '') or '').strip()
            match = re.match(r'^\s*\[(.*?)\][ \t]*(.*)', prod_name, re.DOTALL)
            if match:
                prod_name = match.group(2).strip()
            return f"{code_prefix} {prod_name}" if prod_name else code_prefix

        match = re.match(r'^\s*\[(.*?)\][ \t]*(.*)', name, re.DOTALL)
        if match:
            rest = match.group(2)
            if rest.startswith('\n'):
                return f"{code_prefix}{rest}"
            elif rest:
                return f"{code_prefix} {rest}"
            else:
                return code_prefix
        else:
            return f"{code_prefix} {name}"

    def get_export_line_description(self, line, include_description=True):
        """Return export invoice line text with [part_code or default_code] placed
        immediately after the product name (first line) and before any product description.

        When include_description is False (Export Invoice Without GST), only the
        product name with its trailing [code] is returned without subsequent description lines.
        """
        line = line.sudo()
        raw_name = (line.name or '').strip()
        product = line.product_id.sudo() if line.product_id else False

        if not product:
            if not include_description and '\n' in raw_name:
                return raw_name.split('\n', 1)[0].strip()
            return raw_name

        tmpl = product.product_tmpl_id.sudo() if (hasattr(product, 'product_tmpl_id') and product.product_tmpl_id) else False

        # 1. Check variant's part_code, then fallback to template's part_code
        part_code = (getattr(product, 'part_code', False) or '').strip()
        if not part_code and tmpl:
            part_code = (getattr(tmpl, 'part_code', False) or '').strip()

        # 2. Check variant's default_code, then fallback to template's default_code
        default_code = (getattr(product, 'default_code', False) or '').strip()
        if not default_code and tmpl:
            default_code = (getattr(tmpl, 'default_code', False) or '').strip()

        code = part_code or default_code
        if code.startswith('[') and code.endswith(']'):
            code = code[1:-1].strip()

        if not raw_name:
            prod_name = (getattr(product, 'display_name', False) or getattr(product, 'name', '') or '').strip()
            first_line = prod_name.split('\n', 1)[0].strip()
            rest = ''
        else:
            parts = raw_name.split('\n', 1)
            first_line = parts[0].strip()
            rest = parts[1].strip() if len(parts) > 1 else ''

        match = re.match(r'^\s*\[(.*?)\][ \t]*(.*)', first_line)
        if match:
            leading_code = match.group(1).strip()
            first_line = match.group(2).strip()
            if not code:
                code = leading_code

        if code:
            code_suffix = f"[{code}]"
            if first_line and not first_line.endswith(code_suffix):
                header = f"{first_line}{code_suffix}"
            elif first_line:
                header = first_line
            else:
                header = code_suffix
        else:
            header = first_line

        if include_description and rest:
            return f"{header}\n{rest}" if header else rest
        return header



    def get_printable_amount_untaxed(self):
        """Return sum of price_subtotal for printable lines (excludes advance/downpayment lines)."""
        self.ensure_one()
        return sum(self.get_printable_invoice_lines().mapped('price_subtotal'))

    def get_printable_amount_total(self):
        """Return the total amount for printable lines (excluding advance/downpayment lines)."""
        self.ensure_one()
        total = sum(line.price_total for line in self.get_printable_invoice_lines())
        round_off = getattr(self, 'ks_round_off', 0.0) or 0.0
        return total - round_off

    @api.depends(
        'ks_apply_round_off',
        'invoice_cash_rounding_id',
        'move_type',
        'currency_id',
        'company_id',
        'invoice_line_ids.price_subtotal',
        'invoice_line_ids.price_total',
        'invoice_line_ids.tax_ids',
        'invoice_line_ids.display_type',
        'line_ids.amount_currency',
        'line_ids.balance',
        'line_ids.tax_repartition_line_id',
    )
    def _compute_ks_round_off(self):
        AccountTax = self.env['account.tax']
        for move in self:
            if not move.ks_apply_round_off or not move.is_invoice(include_receipts=True) or move.invoice_cash_rounding_id:
                move.ks_round_off = 0.0
                continue
            currency = move.currency_id or move.company_id.currency_id
            company = move.company_id or self.env.company
            if not currency or not company:
                move.ks_round_off = 0.0
                continue
            base_lines, _tax_lines = move._get_rounded_base_and_tax_lines()
            non_rounding_base_lines = [
                bl for bl in base_lines if bl.get('special_type') != 'cash_rounding'
            ]
            summary = AccountTax._get_tax_totals_summary(
                base_lines=non_rounding_base_lines,
                currency=currency,
                company=company,
                cash_rounding=None,
            )
            raw_total = summary['base_amount_currency'] + summary['tax_amount_currency']
            move.ks_round_off = currency.round(raw_total - round(raw_total))

    @api.depends('ks_round_off', 'ks_apply_round_off', 'invoice_cash_rounding_id')
    def _compute_tax_totals(self):
        super()._compute_tax_totals()
        for move in self:
            if not move.tax_totals or not move.is_invoice(include_receipts=True) or move.invoice_cash_rounding_id:
                continue
            tax_totals = dict(move.tax_totals)
            round_off = move.ks_round_off or 0.0
            currency = move.currency_id or move.company_id.currency_id
            company_currency = move.company_id.currency_id
            if move.ks_apply_round_off and round_off and currency and not currency.is_zero(round_off):
                desired_cr = -round_off
                if currency == company_currency or not company_currency:
                    desired_cr_company = desired_cr
                elif move.invoice_currency_rate:
                    desired_cr_company = company_currency.round(desired_cr / move.invoice_currency_rate)
                else:
                    desired_cr_company = currency._convert(
                        desired_cr,
                        company_currency,
                        move.company_id,
                        move.invoice_date or move.date or fields.Date.context_today(move),
                    )
                tax_totals['cash_rounding_base_amount_currency'] = desired_cr
                tax_totals['cash_rounding_base_amount'] = desired_cr_company
                tax_totals['total_amount_currency'] = (
                    tax_totals['base_amount_currency'] + tax_totals['tax_amount_currency'] + desired_cr
                )
                tax_totals['total_amount'] = (
                    tax_totals['base_amount'] + tax_totals['tax_amount'] + desired_cr_company
                )
            else:
                tax_totals.pop('cash_rounding_base_amount_currency', None)
                tax_totals.pop('cash_rounding_base_amount', None)
                tax_totals['total_amount_currency'] = (
                    tax_totals['base_amount_currency'] + tax_totals['tax_amount_currency']
                )
                tax_totals['total_amount'] = (
                    tax_totals['base_amount'] + tax_totals['tax_amount']
                )
            move.tax_totals = tax_totals

    def _get_ks_round_off_account(self, is_loss):
        """Resolve the profit or loss account for invoice/bill Round Off journal items."""
        self.ensure_one()
        company = self.company_id or self.env.company
        Account = self.env['account.account']
        company_domain = [('company_ids', 'parent_of', company.id), ('deprecated', '=', False)]

        # 1. Prefer configured cash rounding accounts (e.g. l10n_in Half Up)
        l10n_in_cr = self.env.ref('l10n_in.cash_rounding_in_half_up', raise_if_not_found=False)
        cash_roundings = (l10n_in_cr if l10n_in_cr else self.env['account.cash.rounding']) | self.env['account.cash.rounding'].search([
            ('strategy', '=', 'add_invoice_line'),
        ])
        for cr in cash_roundings:
            cr_comp = cr.with_company(company)
            acc = cr_comp.loss_account_id if is_loss else cr_comp.profit_account_id
            if acc and not acc.deprecated and acc.account_type not in ('asset_receivable', 'liability_payable', 'off_balance'):
                return acc

        # 2. Search for dedicated Round Off account in company COA
        target_types = ('expense', 'expense_direct_cost', 'expense_depreciation') if is_loss else ('income', 'income_other')
        round_acc = Account.search(company_domain + [
            ('name', 'ilike', 'round'),
            ('account_type', 'in', target_types),
        ], limit=1)
        if not round_acc:
            round_acc = Account.search(company_domain + [
                ('name', 'ilike', 'round'),
                ('account_type', 'not in', ('asset_receivable', 'liability_payable', 'off_balance')),
            ], limit=1)
        if round_acc:
            return round_acc

        # 3. Fallback to company exchange/EPD accounts, generic income/expense, or product line account
        if is_loss:
            acc = company.expense_currency_exchange_account_id or company.account_journal_early_pay_discount_loss_account_id
        else:
            acc = company.income_currency_exchange_account_id or company.account_journal_early_pay_discount_gain_account_id
        if acc and not acc.deprecated:
            return acc

        generic_acc = Account.search(company_domain + [('account_type', 'in', target_types)], limit=1)
        if generic_acc:
            return generic_acc

        product_line = self.line_ids.filtered(
            lambda l: l.display_type == 'product' and l.account_id and l.account_id.account_type not in ('asset_receivable', 'liability_payable', 'off_balance')
        )[:1]
        return product_line.account_id if product_line else Account

    def _recompute_cash_rounding_lines(self):
        self.ensure_one()
        if self.invoice_cash_rounding_id:
            return super()._recompute_cash_rounding_lines()

        existing_cash_rounding_line = self.line_ids.filtered(lambda line: line.display_type == 'rounding')
        if not self.ks_apply_round_off or not self.is_invoice(include_receipts=True):
            if existing_cash_rounding_line:
                existing_cash_rounding_line.unlink()
            return

        # If switching away from a tax-repartition rounding line, drop it cleanly
        if existing_cash_rounding_line and existing_cash_rounding_line.tax_repartition_line_id:
            existing_cash_rounding_line.unlink()
            existing_cash_rounding_line = self.env['account.move.line']

        currency = self.currency_id or self.company_id.currency_id
        company_currency = self.company_id.currency_id
        if not currency or not company_currency:
            return

        others_lines = self.line_ids.filtered(
            lambda line: line.account_id.account_type not in ('asset_receivable', 'liability_payable')
        ) - existing_cash_rounding_line
        total_amount_currency = sum(others_lines.mapped('amount_currency'))
        sign = self.direction_sign
        raw_total = sign * total_amount_currency
        expected_total = round(raw_total)
        diff_amount_currency = currency.round((sign * expected_total) - total_amount_currency)

        if currency == company_currency:
            diff_balance = diff_amount_currency
        elif self.invoice_currency_rate:
            diff_balance = company_currency.round(diff_amount_currency / self.invoice_currency_rate)
        else:
            diff_balance = currency._convert(
                diff_amount_currency,
                company_currency,
                self.company_id,
                self.invoice_date or self.date or fields.Date.context_today(self),
            )

        if currency.is_zero(diff_amount_currency) and company_currency.is_zero(diff_balance):
            existing_cash_rounding_line.unlink()
            return

        if (
            existing_cash_rounding_line
            and float_compare(existing_cash_rounding_line.balance, diff_balance, precision_rounding=company_currency.rounding) == 0
            and float_compare(existing_cash_rounding_line.amount_currency, diff_amount_currency, precision_rounding=currency.rounding) == 0
        ):
            return

        account = self._get_ks_round_off_account(is_loss=(diff_balance > 0.0))
        if not account:
            return

        rounding_line_vals = {
            'name': _('Round Off'),
            'balance': diff_balance,
            'amount_currency': diff_amount_currency,
            'partner_id': self.commercial_partner_id.id,
            'move_id': self.id,
            'currency_id': currency.id,
            'company_id': self.company_id.id,
            'company_currency_id': company_currency.id,
            'display_type': 'rounding',
            'account_id': account.id,
            'tax_ids': [Command.clear()],
        }
        if existing_cash_rounding_line:
            existing_cash_rounding_line.write(rounding_line_vals)
        else:
            self.env['account.move.line'].create(rounding_line_vals)

    def get_printable_invoice_lines(self):
        """Return invoice lines for printing, excluding advance/downpayment lines."""
        self.ensure_one()
        downpayment_product_ids = set()
        try:
            dp_product = self.company_id.sale_down_payment_product_id
            if dp_product:
                downpayment_product_ids.add(dp_product.id)
        except Exception:
            pass
        try:
            dp_id = self.env['ir.config_parameter'].sudo().get_param('sale.default_deposit_product_id')
            if dp_id:
                downpayment_product_ids.add(int(dp_id))
        except Exception:
            pass

        def is_printable(line):
            if line.display_type in ('line_section', 'line_note'):
                return False
            if line.product_id and line.product_id.product_tmpl_id.is_advance_payment_product:
                return False
            if line.product_id and line.product_id.id in downpayment_product_ids:
                return False
            # Check linked sale line is_downpayment
            if line.sale_line_ids and line.sale_line_ids[0].is_downpayment:
                return False
            return True

        return self.invoice_line_ids.filtered(is_printable)

    def get_company_bank_info(self):
        """Get bank info from invoice ks_bank_id or linked sale order's ks_bank_id."""
        self.ensure_one()
        try:
            bank_rec = getattr(self, 'ks_bank_id', None)
            if not bank_rec:
                sale_order = self.get_sale_order_info()
                bank_rec = getattr(sale_order, 'ks_bank_id', None) if sale_order else False
            if bank_rec:
                return extract_bank_info_dict(bank_rec)
        except Exception:
            pass
        return extract_bank_info_dict(False)

    def get_company_iban(self):
        """Get company IBAN safely"""
        self.ensure_one()
        try:
            company_bank = self.company_id.partner_id.bank_ids[:1] if self.company_id.partner_id.bank_ids else False
            if company_bank:
                # Try sanitized_acc_number first (for IBAN)
                if hasattr(company_bank, 'sanitized_acc_number') and company_bank.sanitized_acc_number:
                    return company_bank.sanitized_acc_number
                # Fallback to acc_number
                if hasattr(company_bank, 'acc_number') and company_bank.acc_number:
                    return company_bank.acc_number
        except Exception:
            pass
        return ''

    def get_payment_bank_info(self):
        """Get bank information from payment if payment has been received in a bank account"""
        self.ensure_one()
        bank_info = {
            'ad_code': '',
            'bank_name': '',
            'acc_number': '',
            'ifsc_code': '',
            'branch': '',
            'swift_code': '',
            'city': '',
            'has_payment': False,
        }
        
        try:
            # Only check for customer invoices (out_invoice) where payment is received
            if self.move_type != 'out_invoice':
                return bank_info
            
            # Get all payments linked to this invoice
            # Try multiple methods to find payments
            all_payments = self.env['account.payment']
            
            # Method 1: Use reconciled_payment_ids (computed field)
            if self.reconciled_payment_ids:
                all_payments |= self.reconciled_payment_ids
            
            # Method 2: Use matched_payment_ids
            if self.matched_payment_ids:
                all_payments |= self.matched_payment_ids
            
            # Method 3: Search through move lines for reconciled payments
            if not all_payments:
                receivable_lines = self.line_ids.filtered(
                    lambda l: l.account_id.account_type == 'asset_receivable' and l.reconciled
                )
                if receivable_lines:
                    # Get reconciled move lines
                    reconciled_debit_lines = receivable_lines.mapped('matched_debit_ids.debit_move_id')
                    reconciled_credit_lines = receivable_lines.mapped('matched_credit_ids.credit_move_id')
                    all_reconciled_lines = reconciled_debit_lines | reconciled_credit_lines
                    
                    # Get payment moves from reconciled lines
                    payment_moves = all_reconciled_lines.mapped('move_id').filtered(
                        lambda m: m.payment_id
                    )
                    if payment_moves:
                        all_payments = payment_moves.mapped('payment_id')
            
            if not all_payments:
                return bank_info
            
            # Filter for payments that have a bank journal
            # First try: payments with posted moves and bank journal type
            bank_payments = all_payments.filtered(
                lambda p: p.journal_id and 
                p.journal_id.type == 'bank' and
                p.move_id and 
                p.move_id.state == 'posted'
            )
            
            # If no bank payments found, try any payment with bank account
            if not bank_payments:
                bank_payments = all_payments.filtered(
                    lambda p: p.journal_id and 
                    p.journal_id.bank_account_id and
                    p.move_id and 
                    p.move_id.state == 'posted'
                )
            
            # Last resort: get any payment with a journal that has bank_account_id
            if not bank_payments:
                bank_payments = all_payments.filtered(
                    lambda p: p.journal_id and 
                    (p.journal_id.type == 'bank' or p.journal_id.bank_account_id)
                )
            
            if not bank_payments:
                return bank_info
            
            # Get the first bank payment
            payment = bank_payments[0]
            
            bank_info['has_payment'] = True
            
            # Get bank account from journal
            bank_account = payment.journal_id.bank_account_id
            
            # If no bank_account_id, try to get from journal's linked bank accounts
            if not bank_account and payment.journal_id:
                # Try to find bank account from company's bank accounts that match this journal
                company_banks = self.company_id.partner_id.bank_ids
                if company_banks:
                    # Try to match by journal
                    matching_bank = company_banks.filtered(
                        lambda b: b.journal_id == payment.journal_id
                    )
                    if matching_bank:
                        bank_account = matching_bank[0]
                    else:
                        # Use first bank account as fallback
                        bank_account = company_banks[0]
            
            # Get bank information
            if bank_account:
                # Get bank name from bank_id
                if bank_account.bank_id:
                    bank_info['bank_name'] = bank_account.bank_id.name or ''
                
                # Get account number
                bank_info['acc_number'] = bank_account.acc_number or ''
                
                # Get SWIFT Code from bank_id.bic
                if bank_account.bank_id and bank_account.bank_id.bic:
                    bank_info['swift_code'] = bank_account.bank_id.bic
                
                # Get City from bank_id
                if bank_account.bank_id and bank_account.bank_id.city:
                    bank_info['city'] = bank_account.bank_id.city
                
                # Get custom fields (AD Code, IFSC, Branch) from bank_account
                try:
                    if hasattr(bank_account, 'ad_code') and bank_account.ad_code:
                        bank_info['ad_code'] = bank_account.ad_code
                except:
                    pass
                
                try:
                    if hasattr(bank_account, 'ifsc_code') and bank_account.ifsc_code:
                        bank_info['ifsc_code'] = bank_account.ifsc_code
                except:
                    pass
                
                try:
                    if hasattr(bank_account, 'branch') and bank_account.branch:
                        bank_info['branch'] = bank_account.branch
                except:
                    pass
            
            # Fallback: Get info from journal if bank_account not found or missing data
            if payment.journal_id:
                # Use journal name if bank name not found
                if not bank_info['bank_name']:
                    bank_info['bank_name'] = payment.journal_id.name or ''
                
                # Get SWIFT Code from journal code field
                if not bank_info['swift_code'] and payment.journal_id.code:
                    bank_info['swift_code'] = payment.journal_id.code
                
                # Get custom fields from journal
                try:
                    if not bank_info['ad_code'] and hasattr(payment.journal_id, 'ad_code') and payment.journal_id.ad_code:
                        bank_info['ad_code'] = payment.journal_id.ad_code
                except:
                    pass
                
                try:
                    if not bank_info['ifsc_code'] and hasattr(payment.journal_id, 'ifsc_code') and payment.journal_id.ifsc_code:
                        bank_info['ifsc_code'] = payment.journal_id.ifsc_code
                except:
                    pass
                
                try:
                    if not bank_info['branch'] and hasattr(payment.journal_id, 'branch') and payment.journal_id.branch:
                        bank_info['branch'] = payment.journal_id.branch
                except:
                    pass
                
        except Exception:
            pass
        
        return bank_info

    def is_dubai_or_hk_company(self):
        """Return True if company country is Dubai (AE) or Hong Kong (HK)."""
        if not self:
            comp = self.env.company
        else:
            comp = self[0].company_id or self.env.company
        country = comp.country_id or (comp.partner_id and comp.partner_id.country_id) if comp else False
        code = (country.code or getattr(comp, 'country_code', '') or '').strip().upper() if country or comp else ''
        name = (country.name or '').strip().lower() if country else ''
        if code in ('AE', 'HK'):
            return True
        if any(k in name for k in ('dubai', 'emirates', 'hong kong', 'hongkong', 'uae')):
            return True
        state_name = (comp.partner_id.state_id.name or '').strip().lower() if comp and comp.partner_id and comp.partner_id.state_id else ''
        if 'dubai' in state_name or 'hong kong' in state_name or 'hongkong' in state_name:
            return True
        return False

    is_dubai_or_hongkong_company = is_dubai_or_hk_company

    def is_dubai_or_hk_customer(self):
        """Return True if customer country/state/city is Dubai/UAE (AE) or Hong Kong (HK)."""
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
        if getattr(self, 'sale_order_id', None) and self.sale_order_id.partner_id:
            partners.extend([
                self.sale_order_id.partner_id,
                self.sale_order_id.partner_id.commercial_partner_id,
                getattr(self.sale_order_id, 'partner_shipping_id', None),
            ])

        for partner in filter(None, partners):
            country = partner.country_id
            code = (country.code or '').strip().upper() if country else ''
            name = (country.name or '').strip().lower() if country else ''
            if code in ('AE', 'HK'):
                return True
            if any(k in name for k in ('dubai', 'emirates', 'hong kong', 'hongkong', 'uae')):
                return True
            state_name = (partner.state_id.name or '').strip().lower() if partner.state_id else ''
            if 'dubai' in state_name or 'hong kong' in state_name or 'hongkong' in state_name:
                return True
            city_name = (partner.city or '').strip().lower()
            if 'dubai' in city_name or 'hong kong' in city_name or 'hongkong' in city_name:
                return True
        return False

    def should_show_aed_conversion(self):
        """Return True only when AED conversion should be displayed on the invoice PDF:
        customer is in Dubai/HK, invoice currency is not already AED, and either the
        company currency is AED or the linked sale order explicitly converts to AED.
        """
        self.ensure_one()
        if not self.currency_id or self.currency_id.name == 'AED':
            return False
        if not self.is_dubai_or_hk_customer():
            return False
        company_currency = self.company_id.currency_id
        if company_currency and company_currency.name == 'AED':
            return True
        sale_order = self.get_sale_order_info()
        if (
            sale_order
            and getattr(sale_order, 'is_exchange', False)
            and getattr(sale_order, 'ks_exchange_currency_id', False)
            and sale_order.ks_exchange_currency_id.name == 'AED'
        ):
            return True
        return False

    def get_aed_conversion_info(self):
        """Calculate AED conversion info for Commercial Invoice when customer is from Dubai or Hong Kong."""
        self.ensure_one()
        aed_currency = self.env['res.currency'].search([('name', '=', 'AED')], limit=1)
        if not aed_currency:
            aed_currency = self.env['res.currency'].search([('symbol', '=', 'AED')], limit=1)

        total_amount = self.get_printable_amount_total()
        inv_currency = self.currency_id

        # 1. Resolve exchange rate to AED
        rate = 0.0
        # Check move's own rate
        if getattr(self, 'rate', 0.0) and self.rate > 0:
            rate = self.rate
        # Check linked sale order's rate
        elif getattr(self, 'sale_order_id', None) and getattr(self.sale_order_id, 'rate', 0.0) and self.sale_order_id.rate > 0:
            rate = self.sale_order_id.rate
        # Check ks_exchange_rate
        elif getattr(self, 'ks_exchange_rate', 0.0) and self.ks_exchange_rate > 0:
            rate = self.ks_exchange_rate
        elif getattr(self, 'sale_order_id', None) and getattr(self.sale_order_id, 'ks_exchange_rate', 0.0) and self.sale_order_id.ks_exchange_rate > 0:
            rate = self.sale_order_id.ks_exchange_rate

        # If rate not found or is 0, check currency conversion rate
        if (not rate or rate <= 0) and inv_currency and aed_currency:
            if inv_currency == aed_currency:
                rate = 1.0
            else:
                conversion_date = self.invoice_date or self.date or fields.Date.today()
                try:
                    c_rate = self.env['res.currency']._get_conversion_rate(
                        from_currency=inv_currency,
                        to_currency=aed_currency,
                        company=self.company_id,
                        date=conversion_date,
                    )
                    if c_rate and c_rate > 0 and c_rate != 1.0:
                        rate = c_rate
                except Exception:
                    pass

        # Fallback to standard 3.67 for USD if still not set
        if (not rate or rate <= 0) and (not inv_currency or inv_currency.name == 'USD'):
            rate = 3.67

        # 2. Compute AED amount
        if inv_currency == aed_currency:
            aed_amount = total_amount
        else:
            aed_amount = round(total_amount * rate, 2)

        # 3. Format rate nicely (e.g. 3.67 or 3.674)
        if round(rate, 2) == round(rate, 4):
            rate_formatted = self.format_number(rate, digits=2)
        else:
            rate_formatted = formatLang(self.env, rate, digits=4).rstrip('0').rstrip('.')

        # 4. Amount in words in AED
        aed_amount_words = self.get_amount_in_words_aed(aed_amount)

        return {
            'aed_currency': aed_currency,
            'rate': rate,
            'rate_formatted': rate_formatted,
            'aed_amount': aed_amount,
            'aed_amount_words': aed_amount_words,
        }

    def is_transfer_or_cash_handling_charge(self, line):
        """Check if invoice line is Transfer Charges or Cash Handling Charges."""
        if not line:
            return False
        if hasattr(line, 'is_transfer_or_cash_handling_charge'):
            return line.is_transfer_or_cash_handling_charge()
        if hasattr(line, 'sale_line_ids') and line.sale_line_ids:
            for sl in line.sale_line_ids:
                if getattr(sl, 'is_cash_handling_charge', False) or getattr(sl, 'is_transfer_charge', False):
                    return True
        product = getattr(line, 'product_id', False)
        if product:
            code = (getattr(product, 'default_code', '') or '').strip().upper()
            if code in ('CASH-HANDLING', 'TRANSFER-CHARGES', 'TRANSFER-CHARGE') or 'CASH-HANDLING' in code or 'TRANSFER-CHARGES' in code or 'TRANSFER-CHARGE' in code:
                return True
            pname = (getattr(product, 'name', '') or '').strip().upper()
            if 'CASH HANDLING' in pname or 'TRANSFER CHARGE' in pname or 'TRANSFER CHARGES' in pname:
                return True
            tmpl = getattr(product, 'product_tmpl_id', False)
            if tmpl:
                tname = (getattr(tmpl, 'name', '') or '').strip().upper()
                if 'CASH HANDLING' in tname or 'TRANSFER CHARGE' in tname or 'TRANSFER CHARGES' in tname:
                    return True
        lname = (getattr(line, 'name', '') or '').strip().upper()
        if 'CASH HANDLING' in lname or 'TRANSFER CHARGE' in lname or 'TRANSFER CHARGES' in lname:
            return True
        return False

    def get_printable_total_qty(self):
        """Return total quantity of printable invoice lines, excluding Transfer and Cash Handling Charges."""
        self.ensure_one()
        return sum(
            line.quantity for line in self.get_printable_invoice_lines()
            if not self.is_transfer_or_cash_handling_charge(line)
        )


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def get_line_description(self):
        if self.move_id:
            return self.move_id.get_line_description(self)
        return self.name or ''

    def is_transfer_or_cash_handling_charge(self):
        """Check if this invoice line is Transfer Charges or Cash Handling Charges."""
        self.ensure_one()
        if hasattr(self, 'sale_line_ids') and self.sale_line_ids:
            for sl in self.sale_line_ids:
                if getattr(sl, 'is_cash_handling_charge', False) or getattr(sl, 'is_transfer_charge', False):
                    return True
        product = self.product_id
        if product:
            code = (product.default_code or '').strip().upper()
            if code in ('CASH-HANDLING', 'TRANSFER-CHARGES', 'TRANSFER-CHARGE') or 'CASH-HANDLING' in code or 'TRANSFER-CHARGES' in code or 'TRANSFER-CHARGE' in code:
                return True
            pname = (product.name or '').strip().upper()
            if 'CASH HANDLING' in pname or 'TRANSFER CHARGE' in pname or 'TRANSFER CHARGES' in pname:
                return True
            tmpl = getattr(product, 'product_tmpl_id', False)
            if tmpl:
                tname = (tmpl.name or '').strip().upper()
                if 'CASH HANDLING' in tname or 'TRANSFER CHARGE' in tname or 'TRANSFER CHARGES' in tname:
                    return True
        lname = (self.name or '').strip().upper()
        if 'CASH HANDLING' in lname or 'TRANSFER CHARGE' in lname or 'TRANSFER CHARGES' in lname:
            return True
        return False


