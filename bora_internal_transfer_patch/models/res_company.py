# -*- coding: utf-8 -*-

from odoo import api, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.depends('intercompany_generate_sales_orders', 'intercompany_generate_purchase_orders')
    def _compute_intercompany_stock_fields(self):
        """Ensure inter-company warehouse and receipt type belong to the company when enabled."""
        super()._compute_intercompany_stock_fields()
        for company in self:
            if not (company.intercompany_generate_sales_orders or company.intercompany_generate_purchase_orders):
                continue
            if not company.intercompany_warehouse_id or company.intercompany_warehouse_id.company_id != company:
                company.intercompany_warehouse_id = self.env['stock.warehouse'].sudo().search(
                    [('company_id', '=', company.id)], limit=1
                )
            if not company.intercompany_receipt_type_id or company.intercompany_receipt_type_id.company_id != company:
                domain = [('code', '=', 'incoming'), ('company_id', '=', company.id)]
                if company.intercompany_warehouse_id:
                    domain.append(('warehouse_id', '=', company.intercompany_warehouse_id.id))
                picking_type = self.env['stock.picking.type'].sudo().search(domain, limit=1)
                if not picking_type and company.intercompany_warehouse_id:
                    picking_type = self.env['stock.picking.type'].sudo().search(
                        [('code', '=', 'incoming'), ('company_id', '=', company.id)], limit=1
                    )
                company.intercompany_receipt_type_id = picking_type

    def _ks_ensure_intercompany_warehouse(self):
        """Return a valid intercompany warehouse for this company, repairing empty/mismatched config."""
        self.ensure_one()
        if self.intercompany_warehouse_id and self.intercompany_warehouse_id.company_id.id == self.id:
            return self.intercompany_warehouse_id

        warehouse = False
        receipt_type = self.intercompany_receipt_type_id
        if receipt_type and receipt_type.warehouse_id and receipt_type.warehouse_id.company_id.id == self.id:
            warehouse = receipt_type.warehouse_id

        if not warehouse:
            warehouse = self.env['stock.warehouse'].sudo().search(
                [('company_id', '=', self.id)], limit=1
            )

        if warehouse:
            self.sudo().write({'intercompany_warehouse_id': warehouse.id})

        return warehouse
