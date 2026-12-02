# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class BankingApprovalConfig(models.Model):
    _name = 'banking.approval.config'
    _description = 'Banking Authorised Approvers'
    _rec_name = 'name'

    name = fields.Char(
        string='Configuration Name',
        default='Global Banking Approval Configuration',
        required=True,
        help='Name for this approval configuration.',
    )

    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=False,
        readonly=True,
        help='Legacy field kept for backward compatibility. Use Applicable Companies instead.',
    )

    company_ids = fields.Many2many(
        'res.company',
        'banking_approval_company_rel',
        'config_id',
        'company_id',
        string='Applicable Companies',
        help='Restrict this approval configuration to the selected companies. '
             'Leave empty to apply globally to all companies as fallback.',
    )

    # Approval Mode - Single or Two Level approval
    ks_approval_mode = fields.Selection([
        ('single', 'Single Level Approval'),
        ('two_way', 'Two Level Approval'),
    ], string='Approval Mode', required=True, default='single',
       help='Single Level: Only Level 1 approver approval is required.\n'
            'Two Level: Both Level 1 and Level 2 approvers must approve sequentially.')

    # Confirmation Approvers
    ks_approver_1_ids = fields.Many2many(
        'res.users',
        'banking_approval_approver_1_rel',
        'config_id',
        'user_id',
        string='Confirmation Approvers 1',
        required=True,
        domain="[('company_ids', 'in', company_ids), ('share', '=', False)] "
               "if company_ids else [('share', '=', False)]",
        help='Level 1 approvers for outbound payment confirmation/posting requests.',
    )
    ks_approver_2_ids = fields.Many2many(
        'res.users',
        'banking_approval_approver_2_rel',
        'config_id',
        'user_id',
        string='Confirmation Approvers 2',
        domain="[('company_ids', 'in', company_ids), ('share', '=', False)] "
               "if company_ids else [('share', '=', False)]",
        help='Level 2 approvers for outbound payment confirmation/posting requests (required for Two Level Approval).',
    )

    # Cancellation Approvers
    ks_cancel_approver_1_ids = fields.Many2many(
        'res.users',
        'banking_approval_cancel_approver_1_rel',
        'config_id',
        'user_id',
        string='Cancellation Approvers 1',
        required=True,
        domain="[('company_ids', 'in', company_ids), ('share', '=', False)] "
               "if company_ids else [('share', '=', False)]",
        help='Level 1 approvers for outbound payment cancellation requests.',
    )
    ks_cancel_approver_2_ids = fields.Many2many(
        'res.users',
        'banking_approval_cancel_approver_2_rel',
        'config_id',
        'user_id',
        string='Cancellation Approvers 2',
        domain="[('company_ids', 'in', company_ids), ('share', '=', False)] "
               "if company_ids else [('share', '=', False)]",
        help='Level 2 approvers for outbound payment cancellation requests (required for Two Level Approval).',
    )

    # Edit Approvers
    ks_edit_approver_1_ids = fields.Many2many(
        'res.users',
        'banking_approval_edit_approver_1_rel',
        'config_id',
        'user_id',
        string='Edit Approvers 1',
        required=True,
        domain="[('company_ids', 'in', company_ids), ('share', '=', False)] "
               "if company_ids else [('share', '=', False)]",
        help='Level 1 approvers for outbound payment edit requests.',
    )
    ks_edit_approver_2_ids = fields.Many2many(
        'res.users',
        'banking_approval_edit_approver_2_rel',
        'config_id',
        'user_id',
        string='Edit Approvers 2',
        domain="[('company_ids', 'in', company_ids), ('share', '=', False)] "
               "if company_ids else [('share', '=', False)]",
        help='Level 2 approvers for outbound payment edit requests (required for Two Level Approval).',
    )

    active = fields.Boolean(default=True)

    @api.constrains('active', 'company_ids')
    def _check_single_active_config(self):
        """Ensure only one active global config and no overlapping company configs."""
        for record in self:
            if not record.active:
                continue
            other_active = self.search([
                ('active', '=', True),
                ('id', '!=', record.id),
            ])
            if not record.company_ids:
                other_global = other_active.filtered(lambda c: not c.company_ids)
                if other_global:
                    raise ValidationError(_(
                        'Only one active global approval configuration is allowed! '
                        'Please deactivate the existing configuration "%s" (ID: %s) before activating this one.'
                    ) % (other_global[0].name or 'Unnamed', other_global[0].id))
            else:
                for other in other_active.filtered(lambda c: c.company_ids):
                    overlap = record.company_ids & other.company_ids
                    if overlap:
                        raise ValidationError(_(
                            'Active configuration "%s" already applies to company: %s.'
                        ) % (other.name or 'Unnamed', ', '.join(overlap.mapped('name'))))

    @api.constrains(
        'ks_approval_mode',
        'ks_approver_2_ids',
        'ks_cancel_approver_2_ids',
        'ks_edit_approver_2_ids',
    )
    def _check_two_way_approval_approvers(self):
        """Validate Level 2 approvers are set for Confirmation, Cancellation, and Edit when Two Level Approval is selected."""
        for record in self:
            if record.ks_approval_mode == 'two_way':
                if not record.ks_approver_2_ids:
                    raise ValidationError(_(
                        "Confirmation Approvers 2 are required when using Two Level Approval mode!"
                    ))
                if not record.ks_cancel_approver_2_ids:
                    raise ValidationError(_(
                        "Cancellation Approvers 2 are required when using Two Level Approval mode!"
                    ))
                if not record.ks_edit_approver_2_ids:
                    raise ValidationError(_(
                        "Edit Approvers 2 are required when using Two Level Approval mode!"
                    ))

    @api.model
    def get_config(self, company_id=None):
        """Return the best-matching active configuration for the given company.

        Lookup order:
          1. Active config explicitly listing the company in company_ids.
          2. Active config with no company_ids set (global fallback).
          3. Any active config fallback.
        """
        configs = self.sudo().search([('active', '=', True)])
        if not configs:
            return self.browse()

        target_company = False
        if isinstance(company_id, models.BaseModel):
            target_company = company_id
        elif company_id:
            target_company = self.env['res.company'].sudo().browse(company_id)
        else:
            target_company = self.env.company

        if target_company:
            specific = configs.filtered(lambda c: target_company in c.company_ids)
            if specific:
                return specific[0]

        global_cfg = configs.filtered(lambda c: not c.company_ids)
        if global_cfg:
            return global_cfg[0]

        return configs[0]

    def get_approvers_for_request(self, request_type='confirm', level=None):
        """Return configured approvers for a given request_type ('confirm'|'edit'|'cancel')
        and optional level (1 or 2).
        """
        self.ensure_one()
        field_map = {
            'confirm': (self.ks_approver_1_ids, self.ks_approver_2_ids),
            'cancel': (self.ks_cancel_approver_1_ids, self.ks_cancel_approver_2_ids),
            'edit': (self.ks_edit_approver_1_ids, self.ks_edit_approver_2_ids),
        }
        lvl1, lvl2 = field_map.get(request_type, (self.ks_approver_1_ids, self.ks_approver_2_ids))
        if level == 1:
            return lvl1
        if level == 2:
            return lvl2 if self.ks_approval_mode == 'two_way' else self.env['res.users']
        if self.ks_approval_mode == 'two_way':
            return lvl1 | lvl2
        return lvl1

    def get_all_approvers(self):
        """Return all approver users configured across Confirmation, Cancellation, and Edit."""
        self.ensure_one()
        users = self.ks_approver_1_ids | self.ks_cancel_approver_1_ids | self.ks_edit_approver_1_ids
        if self.ks_approval_mode == 'two_way':
            users |= self.ks_approver_2_ids | self.ks_cancel_approver_2_ids | self.ks_edit_approver_2_ids
        return users

    def get_approvers_by_level(self, approver_level, request_type='confirm'):
        """Get approvers for a specific level (approver1 / approver_1 or approver2 / approver_2)."""
        self.ensure_one()
        if approver_level in ('approver1', 'approver_1'):
            return self.get_approvers_for_request(request_type, level=1)
        elif approver_level in ('approver2', 'approver_2'):
            return self.get_approvers_for_request(request_type, level=2)
        return self.env['res.users']

    def is_two_way_approval(self):
        """Check if two-level approval mode is enabled."""
        self.ensure_one()
        return self.ks_approval_mode == 'two_way'

    @api.model
    def get_approval_mode(self, company_id=None):
        config = self.sudo().get_config(company_id=company_id)
        if config:
            return config.ks_approval_mode
        return 'single'
