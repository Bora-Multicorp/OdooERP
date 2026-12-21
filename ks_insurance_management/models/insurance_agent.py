# -*- coding: utf-8 -*-

from odoo import fields, models


class InsuranceAgent(models.Model):
    _name = 'insurance.agent'
    _inherit = ['insurance.partner.mixin']
    _description = 'Insurance Agent'
    _order = 'name'

    partner_id = fields.Many2one(
        'res.partner',
        string='Agent Name',
        domain="[('category_id.name', '=ilike', 'Insurance Agent')]",
        help='Select the contact tagged as "Insurance Agent" for this agent.',
    )
    name = fields.Char(
        string='Agent Name',
        required=True,
        help='Full name of the insurance broker or agent who arranged the policy.',
    )
    license_no = fields.Char(
        string='License Number',
        help='IRDAI (Insurance Regulatory and Development Authority of India) '
             'license number of the insurance agent or broker.',
    )
    insurance_company_id = fields.Many2one(
        'insurance.company',
        string='Insurance Company',
        help='The insurance company this agent is primarily associated with or represents.',
    )
    policy_ids = fields.One2many(
        'insurance.policy',
        'agent_id',
        string='Policies',
        help='All insurance policies managed or arranged by this agent.',
    )
    policy_count = fields.Integer(
        compute='_compute_policy_count',
        string='Policy Count',
        help='Total number of active and expired policies linked to this agent.',
    )

    def _compute_policy_count(self):
        for rec in self:
            rec.policy_count = len(rec.policy_ids)
