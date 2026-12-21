# -*- coding: utf-8 -*-

from odoo import fields, models


class InsuranceCompany(models.Model):
    _name = 'insurance.company'
    _inherit = ['insurance.partner.mixin']
    _description = 'Insurance Company'
    _order = 'name'

    partner_id = fields.Many2one(
        'res.partner',
        string='Insurance Company Name',
        domain="[('category_id.name', '=ilike', 'Insurer')]",
        help='Select the contact tagged as "Insurer" for this insurance company.',
    )
    name = fields.Char(
        string='Insurance Company Name',
        required=True,
        help='Full legal name of the insurance provider '
             '(e.g. New India Assurance Co. Ltd., United India Insurance Co. Ltd.).',
    )
    contact_person = fields.Char(
        string='Contact Person',
        help='Name of the primary point of contact at the insurance company '
             '(e.g. relationship manager or servicing officer).',
    )
