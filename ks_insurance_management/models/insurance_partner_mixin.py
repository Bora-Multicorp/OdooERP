# -*- coding: utf-8 -*-

from odoo import Command, api, fields, models


class InsurancePartnerMixin(models.AbstractModel):
    _name = 'insurance.partner.mixin'
    _description = 'Insurance Contact Link Mixin'

    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
        help='Leave empty to make this record available across all companies.',
    )
    company_ids = fields.Many2many(
        'res.company',
        string='Companies',
        readonly=True,
        help='Companies copied from the linked contact.',
    )
    phone = fields.Char(
        string='Phone',
        readonly=True,
        help='Phone number copied from the linked contact.',
    )
    email = fields.Char(
        string='Email',
        readonly=True,
        help='Email address copied from the linked contact.',
    )
    address = fields.Text(
        string='Address',
        readonly=True,
        help='Address copied from the linked contact.',
    )
    active = fields.Boolean(
        default=True,
        help='Uncheck to archive this record. Archived records will not appear in policy dropdowns.',
    )

    def _register_hook(self):
        res = super()._register_hook()
        if self._name == 'insurance.partner.mixin':
            desired_domain = (
                "['|', '&', ('company_ids', '=', False), "
                "('company_id', 'in', [False] + user.company_ids.ids), "
                "('company_ids', 'in', user.company_ids.ids)]"
            )
            for xmlid in (
                'ks_insurance_management.rule_insurance_company_company',
                'ks_insurance_management.rule_insurance_agent_company',
            ):
                rule = self.env.ref(xmlid, raise_if_not_found=False)
                if rule and 'company_ids' not in (rule.domain_force or ''):
                    rule.sudo().write({'domain_force': desired_domain})
        return res

    @api.model
    def _extract_partner_vals(self, partner):
        """Extract read-only contact details from a res.partner record."""
        partner = partner.sudo()
        raw_address = partner._display_address(without_company=True) or ''
        clean_address = '\n'.join(
            line.strip() for line in raw_address.splitlines() if line.strip()
        )
        if 'company_ids' in self.env['res.partner']._fields:
            partner_companies = partner.company_ids
        else:
            partner_companies = partner.company_id

        return {
            'name': partner.name or partner.display_name or '',
            'phone': partner.phone or partner.mobile or False,
            'email': partner.email or False,
            'address': clean_address or False,
            'company_ids': [Command.set(partner_companies.ids)],
            'company_id': partner_companies.id if len(partner_companies) == 1 else False,
        }

    @api.model
    def _cleared_partner_vals(self):
        """Return empty values when the linked contact is cleared."""
        return {
            'phone': False,
            'email': False,
            'address': False,
            'company_ids': [Command.clear()],
            'company_id': False,
        }

    @api.onchange('partner_id')
    def _onchange_partner_id(self):
        if self.partner_id:
            self.update(self._extract_partner_vals(self.partner_id))
        else:
            self.update(self._cleared_partner_vals())

    @api.model_create_multi
    def create(self, vals_list):
        Partner = self.env['res.partner']
        prepared_list = []
        for vals in vals_list:
            new_vals = dict(vals)
            partner_id = new_vals.get('partner_id')
            if partner_id:
                partner = Partner.browse(partner_id)
                new_vals.update(self._extract_partner_vals(partner))
            prepared_list.append(new_vals)
        return super().create(prepared_list)

    def write(self, vals):
        if 'partner_id' in vals:
            vals = dict(vals)
            if vals['partner_id']:
                partner = self.env['res.partner'].browse(vals['partner_id'])
                vals.update(self._extract_partner_vals(partner))
            else:
                vals.update(self._cleared_partner_vals())
        return super().write(vals)

    def _sync_from_partner(self):
        """Synchronize stored contact fields from the linked res.partner."""
        for rec in self:
            if rec.partner_id:
                rec.write(rec._extract_partner_vals(rec.partner_id))

    def get_formview_action(self, access_uid=None):
        """Redirect internal link click to the linked Contact (res.partner)."""
        self.ensure_one()
        if self.partner_id:
            return self.partner_id.get_formview_action(access_uid=access_uid)
        return super().get_formview_action(access_uid=access_uid)
