# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    ks_is_advance_line = fields.Boolean(
        string='Is Advance Deduction Line',
        compute='_compute_ks_is_advance_line',
        store=True,
    )
    ks_price_unit_incl = fields.Float(
        string='Unit Price (Incl. Tax)',
        digits='Product Price',
        compute='_compute_ks_price_unit_incl',
    )

    @api.depends('product_id', 'product_id.product_tmpl_id.is_advance_payment_product')
    def _compute_ks_is_advance_line(self):
        for line in self:
            line.ks_is_advance_line = bool(
                line.product_id and line.product_id.product_tmpl_id.is_advance_payment_product
            )

    @api.depends('price_unit', 'taxes_id', 'product_id', 'order_id.partner_id', 'order_id.currency_id')
    def _compute_ks_price_unit_incl(self):
        for line in self:
            if 'price_unit_incl' in line._fields and line.price_unit_incl:
                line.ks_price_unit_incl = line.price_unit_incl
                continue
            taxes = line.taxes_id
            currency = line.currency_id
            if not taxes:
                line.ks_price_unit_incl = line.price_unit
            else:
                result = taxes.compute_all(
                    line.price_unit,
                    currency=currency,
                    quantity=1.0,
                    product=line.product_id,
                    partner=line.order_id.partner_id,
                )
                line.ks_price_unit_incl = result['total_included']

    def write(self, vals):
        if self.env.context.get('ks_check_advance_line'):
            editable_fields = {'sequence', 'display_type', 'name'}
            restricted = set(vals.keys()) - editable_fields
            if restricted:
                for line in self:
                    if line.ks_is_advance_line:
                        raise UserError(_(
                            'Advance payment deduction lines cannot be edited.'
                        ))
        return super().write(vals)
