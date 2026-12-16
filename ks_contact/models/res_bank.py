# -*- coding: utf-8 -*-
from odoo import api, models, _
from odoo.exceptions import AccessError


class ResBank(models.Model):
    _inherit = 'res.bank'

    @api.depends('bic', 'ifsc_code', 'name')
    def _compute_display_name(self):
        for bank in self:
            code = bank.bic or bank.ifsc_code
            bank.display_name = (bank.name or '') + (code and (' - ' + code) or '')

    @api.model
    def _search_display_name(self, operator, value):
        if operator in ('ilike', 'not ilike') and value:
            domain = [
                '|', '|',
                ('ifsc_code', 'ilike', value),
                ('bic', '=ilike', value + '%'),
                ('name', 'ilike', value),
            ]
            if operator == 'not ilike':
                domain = ['!', *domain]
            return domain
        return super()._search_display_name(operator, value)

    @api.model
    def _user_can_create_bank(self):
        """Return True when current user may create res.bank (Bank & IFSC) records."""
        user = self.env.user
        return (
            user.has_group('base.group_system')
            or user.has_group('ks_contact.group_allow_add_bank_ifsc')
        )

    @api.model
    def name_create(self, name):
        if not self.env.su and not self._user_can_create_bank():
            raise AccessError(_("Only authorised users can create new Banks."))
        return super().name_create(name)

    @api.model_create_multi
    def create(self, vals_list):
        if (
            not self.env.su
            and not self.env.context.get('install_mode')
            and not self._user_can_create_bank()
        ):
            raise AccessError(_("Only authorised users can create new Banks."))
        return super().create(vals_list)
