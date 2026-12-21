# -*- coding: utf-8 -*-

from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    _INSURANCE_SYNC_FIELDS = frozenset({
        'name',
        'phone',
        'mobile',
        'email',
        'street',
        'street2',
        'city',
        'state_id',
        'zip',
        'country_id',
        'company_id',
        'company_ids',
    })

    def write(self, vals):
        res = super().write(vals)
        if self._INSURANCE_SYNC_FIELDS & set(vals):
            for model_name in ('insurance.company', 'insurance.agent'):
                linked_records = self.env[model_name].sudo().search([
                    ('partner_id', 'in', self.ids),
                ])
                if linked_records:
                    linked_records._sync_from_partner()
        return res
