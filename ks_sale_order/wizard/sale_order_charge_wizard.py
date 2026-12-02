# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class KsSaleOrderChargeWizard(models.TransientModel):
    _name = 'ks.sale.order.charge.wizard'
    _description = 'Add Cash Handling or Transfer Charges Wizard'

    sale_order_id = fields.Many2one(
        'sale.order',
        string='Sale Order',
        required=True,
        default=lambda self: self.env.context.get('active_id'),
    )
    company_id = fields.Many2one(
        'res.company',
        related='sale_order_id.company_id',
        readonly=True,
    )
    charge_mode = fields.Selection(
        selection=[
            ('cash_handling', 'Cash Handling'),
            ('transfer', 'Transfer Charges'),
        ],
        string='Charge Mode',
        required=True,
        default='cash_handling',
    )

    # Cash Handling fields (pre-populated from Company Settings)
    cash_handling_charge_type = fields.Selection(
        selection=[
            ('fixed', 'Fixed amount'),
            ('percentage', 'Percentage'),
        ],
        string='Cash Handling Charges Type',
    )
    cash_handling_charge_value = fields.Float(
        string='Cash Handling Charges Value',
    )
    cash_handling_charge_currency_id = fields.Many2one(
        'res.currency',
        string='Cash Handling Charge Currency',
    )

    # Transfer Charge fields (pre-populated from Company Settings)
    transfer_charge_amount = fields.Float(
        string='Transfer Charges Flat Amount',
    )
    transfer_charge_currency_id = fields.Many2one(
        'res.currency',
        string='Transfer Charge Currency',
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        order_id = (
            res.get('sale_order_id')
            or self.env.context.get('default_sale_order_id')
            or self.env.context.get('active_id')
        )
        if not order_id:
            return res

        order = self.env['sale.order'].browse(order_id)
        company = order.company_id
        if not company:
            return res

        if 'cash_handling_charge_type' in fields_list and not res.get('cash_handling_charge_type'):
            res['cash_handling_charge_type'] = company.ks_cash_handling_charge_type or 'percentage'
        if 'cash_handling_charge_value' in fields_list and 'cash_handling_charge_value' not in res:
            res['cash_handling_charge_value'] = (
                company.ks_cash_handling_charge_value or company.ks_cash_handling_charge_pct or 0.0
            )
        if 'cash_handling_charge_currency_id' in fields_list and not res.get('cash_handling_charge_currency_id'):
            res['cash_handling_charge_currency_id'] = (
                company.ks_cash_handling_charge_currency_id or company.currency_id
            ).id
        if 'transfer_charge_amount' in fields_list and 'transfer_charge_amount' not in res:
            res['transfer_charge_amount'] = company.ks_transfer_charge_amount or 0.0
        if 'transfer_charge_currency_id' in fields_list and not res.get('transfer_charge_currency_id'):
            res['transfer_charge_currency_id'] = (
                company.ks_transfer_charge_currency_id or company.currency_id
            ).id
        return res

    @api.onchange('cash_handling_charge_type')
    def _onchange_cash_handling_charge_type(self):
        if (
            self.cash_handling_charge_type == 'fixed'
            and not self.cash_handling_charge_currency_id
            and self.company_id
        ):
            self.cash_handling_charge_currency_id = (
                self.company_id.ks_cash_handling_charge_currency_id or self.company_id.currency_id
            )

    def _validate_charge_inputs(self):
        self.ensure_one()
        if self.charge_mode == 'cash_handling':
            if not self.cash_handling_charge_type:
                raise ValidationError(_("Please select a Cash Handling charge type."))
            if self.cash_handling_charge_type == 'percentage':
                if (
                    float_compare(self.cash_handling_charge_value, 0.0, precision_digits=4) <= 0
                    or float_compare(self.cash_handling_charge_value, 1.0, precision_digits=4) > 0
                ):
                    raise ValidationError(
                        _("Cash Handling percentage must be greater than 0 and at most 1 (e.g. 0.01 to 1.00%).")
                    )
            else:
                if float_compare(self.cash_handling_charge_value, 0.0, precision_digits=2) <= 0:
                    raise ValidationError(
                        _("Cash Handling fixed amount must be a positive value greater than 0.")
                    )
                if not self.cash_handling_charge_currency_id:
                    raise ValidationError(_("Please select a currency for Cash Handling fixed amount."))
        else:
            if float_compare(self.transfer_charge_amount, 0.0, precision_digits=2) <= 0:
                raise ValidationError(
                    _("Transfer Charges amount must be a positive value greater than 0.")
                )
            if not self.transfer_charge_currency_id:
                raise ValidationError(_("Please select a currency for Transfer Charges."))

    def action_confirm(self):
        self.ensure_one()
        self._validate_charge_inputs()
        order = self.sale_order_id
        if self.charge_mode == 'cash_handling':
            order._ks_add_cash_handling_charge_line(
                charge_type=self.cash_handling_charge_type,
                charge_value=self.cash_handling_charge_value,
                charge_currency=self.cash_handling_charge_currency_id,
            )
        else:
            order._ks_add_transfer_charge_line(
                flat_amount=self.transfer_charge_amount,
                charge_currency=self.transfer_charge_currency_id,
            )
        return {'type': 'ir.actions.act_window_close'}
