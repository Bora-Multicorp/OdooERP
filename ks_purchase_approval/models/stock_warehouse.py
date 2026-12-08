# -*- coding: utf-8 -*-
from odoo import api, models


class StockWarehouse(models.Model):
    _inherit = 'stock.warehouse'

    @api.model
    def _get_purchase_exec_user_ids(self):
        """Return user IDs of purchase users plus the current user."""
        purchase_group = self.env.ref('purchase.group_purchase_user', raise_if_not_found=False)
        purchase_users = purchase_group.users if purchase_group else self.env['res.users']
        return list(set(purchase_users.ids + ([self.env.uid] if self.env.uid else [])))

    @api.model
    def _ensure_bill_to_partner_access(self, partner, company, exec_user_ids=None):
        """Ensure a company or warehouse partner is readable in the target company."""
        if not partner or not company:
            return partner
        partner_sudo = partner.sudo()
        write_vals = {}
        if hasattr(partner_sudo, 'purchase_executive_ids') and exec_user_ids:
            missing_uids = [
                uid for uid in exec_user_ids
                if uid not in partner_sudo.purchase_executive_ids.ids
            ]
            if missing_uids:
                write_vals['purchase_executive_ids'] = [(4, uid) for uid in missing_uids]
        if (
            'company_ids' in partner_sudo._fields
            and partner_sudo.partner_share
            and not partner_sudo.user_ids
            and partner_sudo.company_ids
            and company.id not in partner_sudo.company_ids.ids
        ):
            write_vals['company_ids'] = [(4, company.id)]
        if write_vals:
            partner_sudo.write(write_vals)
        return partner

    def _ensure_dedicated_warehouse_partner(self, exec_user_ids=None):
        """Ensure this warehouse has a dedicated, accessible Bill To partner."""
        self.ensure_one()
        wh = self.sudo()
        company = wh.company_id
        if wh.partner_id and wh.partner_id != company.partner_id:
            return self._ensure_bill_to_partner_access(wh.partner_id, company, exec_user_ids)

        partner_vals = {
            'name': wh.name,
            'company_id': company.id,
            'type': 'contact',
        }
        if 'company_ids' in self.env['res.partner']._fields and company:
            partner_vals['company_ids'] = [(4, company.id)]
        if hasattr(self.env['res.partner'], 'purchase_executive_ids') and exec_user_ids:
            partner_vals['purchase_executive_ids'] = [(6, 0, exec_user_ids)]

        partner = self.env['res.partner'].sudo().create(partner_vals)
        wh.write({'partner_id': partner.id})
        return partner

    @api.model_create_multi
    def create(self, vals_list):
        warehouses = super().create(vals_list)
        exec_user_ids = self._get_purchase_exec_user_ids()
        for wh in warehouses:
            wh._ensure_dedicated_warehouse_partner(exec_user_ids)
        return warehouses
