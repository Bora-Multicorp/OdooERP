# -*- coding: utf-8 -*-

from odoo import api, models, _


class StockPicking(models.Model):
    _inherit = 'stock.picking'
    
    def _action_done(self):
        """Override to check if stock is now available for related Sale Orders"""
        result = super(StockPicking, self.with_context(skip_quant_so_availability_check=True))._action_done()

        # Only process incoming pickings (receipts) that are done
        incoming_pickings = self.filtered(
            lambda p: p.picking_type_id.code == 'incoming' and p.state == 'done'
        )

        if not incoming_pickings:
            return result

        # Check Sale Orders linked directly to validated Purchase Orders
        purchase_orders = incoming_pickings.mapped('purchase_id')
        notified_sos = self.env['sale.order']
        if purchase_orders:
            sale_orders = purchase_orders.mapped('ks_source_sale_order_id').filtered(
                lambda so: so and so.ks_po_created_for_stock and so.state not in ('sale', 'done', 'cancel')
            )
            for so in sale_orders:
                so._ks_check_and_notify_stock_availability()
                notified_sos |= so

        # Also check any other open ks_po_created_for_stock SOs matching received products (batched once per picking)
        received_products = incoming_pickings.mapped('move_ids').filtered(
            lambda m: m.state == 'done' and m.product_id and m.product_id.is_storable
        ).mapped('product_id')
        if received_products:
            extra_sos = self.env['sale.order'].search([
                ('ks_po_created_for_stock', '=', True),
                ('state', 'not in', ('sale', 'done', 'cancel')),
                ('order_line.product_id', 'in', received_products.ids),
                ('id', 'not in', notified_sos.ids),
            ])
            for so in extra_sos:
                so._ks_check_and_notify_stock_availability()

        return result
    
    def button_validate(self):
        """Override button_validate to check stock availability after validation"""
        result = super().button_validate()
        
        # Stock availability check is handled in _action_done
        return result

