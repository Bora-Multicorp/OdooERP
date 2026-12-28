# -*- coding: utf-8 -*-

from odoo import api, models


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    def _ks_notify_matching_sale_orders(self, products):
        """Check open ks_po_created_for_stock sale orders matching affected products."""
        if not products:
            return
        sale_orders = self.env['sale.order'].search([
            ('ks_po_created_for_stock', '=', True),
            ('state', 'not in', ('sale', 'done', 'cancel')),
            ('order_line.product_id', 'in', products.ids),
        ])
        for so in sale_orders:
            so._ks_check_and_notify_stock_availability()

    def write(self, vals):
        """Override to check stock availability when quantity changes"""
        result = super().write(vals)

        if self.env.context.get('skip_quant_so_availability_check'):
            return result

        # Only check if quantity is being updated and positive
        if 'quantity' in vals:
            positive_quants = self.filtered(lambda q: q.quantity > 0)
            if positive_quants:
                self._ks_notify_matching_sale_orders(positive_quants.mapped('product_id'))

        return result

    @api.model_create_multi
    def create(self, vals_list):
        """Override to check stock availability when new quants are created"""
        result = super().create(vals_list)

        if self.env.context.get('skip_quant_so_availability_check'):
            return result

        positive_quants = result.filtered(lambda q: q.quantity > 0)
        if positive_quants:
            self._ks_notify_matching_sale_orders(positive_quants.mapped('product_id'))

        return result

