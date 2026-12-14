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

    def _ks_resolve_intercompany_payment_term(self, source_payment_term):
        """Return a payment term compatible with this company for inter-company sync."""
        self.ensure_one()
        if not source_payment_term:
            return False
        PaymentTerm = self.env['account.payment.term'].sudo()
        term_sudo = source_payment_term.sudo()
        company_domain = PaymentTerm._check_company_domain(self)
        if PaymentTerm.search_count([('id', '=', term_sudo.id)] + company_domain):
            return term_sudo
        return (
            PaymentTerm.search([('name', '=', term_sudo.name), ('company_id', '=', self.id)], limit=1)
            or PaymentTerm.search([('name', '=', term_sudo.name)] + company_domain, limit=1)
        )

    def _ks_prepare_intercompany_commercial_vals(self, source_order, incoterm_source_field, incoterm_target_field):
        """Prepare incoterm, incoterm location, and payment term values from an inter-company source order."""
        self.ensure_one()
        source_sudo = source_order.sudo()
        vals = {}
        incoterm = source_sudo[incoterm_source_field]
        if incoterm:
            vals[incoterm_target_field] = incoterm.id
        if source_sudo.incoterm_location:
            vals['incoterm_location'] = source_sudo.incoterm_location
        payment_term = self._ks_resolve_intercompany_payment_term(source_sudo.payment_term_id)
        if payment_term:
            vals['payment_term_id'] = payment_term.id
        return vals
