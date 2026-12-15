# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import UserError


class BulkDeclarationWizard(models.TransientModel):
    _name = 'bulk.declaration.wizard'
    _description = 'Bulk Declaration Download Wizard'

    date_from = fields.Date(
        string='Date From',
        required=True,
        help='Start date of the declaration period. '
             'For Marine declarations: all posted customer invoices from this date are included.',
    )
    date_to = fields.Date(
        string='Date To',
        required=True,
        help='End date of the declaration period. '
             'The declaration letter will show this as the "Date of Declaration".',
    )
    declaration_type = fields.Selection([
        ('marine', 'Marine'),
    ], string='Declaration Type', required=True, default='marine',
        help='Marine: generates declarations based on sales turnover for each active marine policy.',
    )
    company_ids = fields.Many2many(
        'res.company',
        string='Companies',
        default=lambda self: self.env.company,
        help='Select one or more companies for which declarations should be generated. '
             'A separate declaration is created for each company–policy combination.',
    )

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for rec in self:
            if rec.date_from and rec.date_to and rec.date_from > rec.date_to:
                raise UserError("Date From must be before Date To.")

    def action_generate_declarations(self):
        self.ensure_one()
        created = self.env['insurance.declaration']
        for company in self.company_ids:
            domain = [
                '|',
                ('company_id', '=', company.id),
                ('additional_company_ids', 'in', [company.id]),
                ('state', '=', 'active'),
                ('is_category_marine', '=', True),
            ]
            policies = self.env['insurance.policy'].search(domain)
            for policy in policies:
                existing = self.env['insurance.declaration'].search([
                    ('policy_id', '=', policy.id),
                    ('company_id', '=', company.id),
                    ('date_from', '=', self.date_from),
                    ('date_to', '=', self.date_to),
                    ('declaration_type', '=', 'marine'),
                ], limit=1)
                if not existing:
                    decl = self.env['insurance.declaration'].create({
                        'policy_id': policy.id,
                        'company_id': company.id,
                        'declaration_type': 'marine',
                        'date_from': self.date_from,
                        'date_to': self.date_to,
                    })
                    decl._compute_marine_sales()
                    created |= decl
                else:
                    created |= existing
        if not created:
            raise UserError("No active policies found for the selected criteria.")
        report = self.env['ir.actions.report'].search(
            [('report_name', '=', 'ks_insurance_management.report_declaration_letter_template')],
            limit=1,
        )
        if not report:
            raise UserError(
                "Declaration Letter report not found. Please upgrade the Insurance Management module."
            )
        return report.report_action(created)
