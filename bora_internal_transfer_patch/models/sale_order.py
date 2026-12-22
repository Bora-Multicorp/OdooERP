# -*- coding: utf-8 -*-

from odoo import models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _prepare_purchase_order_data(self, company, company_partner):
        """Ensure target company has a valid inter-company warehouse and receipt picking type."""
        warehouse = company._ks_ensure_intercompany_warehouse()
        res = super()._prepare_purchase_order_data(company, company_partner)

        picking_type_id = res.get('picking_type_id')
        picking_type = self.env['stock.picking.type'].sudo().browse(picking_type_id) if picking_type_id else False
        if not picking_type or picking_type.company_id.id != company.id:
            fallback_type = False
            if warehouse:
                fallback_type = self.env['stock.picking.type'].sudo().search([
                    ('code', '=', 'incoming'),
                    ('warehouse_id', '=', warehouse.id),
                ], limit=1)
            if not fallback_type:
                fallback_type = self.env['stock.picking.type'].sudo().search([
                    ('code', '=', 'incoming'),
                    ('company_id', '=', company.id),
                ], limit=1)
            if fallback_type:
                res['picking_type_id'] = fallback_type.id

        res.update(company._ks_prepare_intercompany_commercial_vals(self, 'incoterm', 'incoterm_id'))
        return res


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _get_location_final(self):
        """Ensure inter-company sales lines also fall back if property_stock_customer is unset."""
        location = super()._get_location_final()
        if not location:
            location = self._ks_resolve_location_final_fallback()
        return location
