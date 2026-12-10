# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class BankingPaymentApprovalWizard(models.TransientModel):
    _name = 'banking.payment.approval.wizard'
    _description = 'Banking Payment Approval Request Wizard'

    payment_id = fields.Many2one(
        'account.payment',
        string='Payment',
        required=True,
    )
    request_type = fields.Selection([
        ('confirm', 'Confirmation'),
        ('edit', 'Edit'),
        ('cancel', 'Cancel'),
    ], string='Request Type', required=True, default='confirm')
    is_update_mode = fields.Boolean(string='Is Update Mode', default=False)
    pm1_already_approved = fields.Boolean(string='Level 1 Already Approved', default=False)

    ks_approval_mode = fields.Selection([
        ('single', 'Single Level Approval'),
        ('two_way', 'Two Level Approval'),
    ], string='Approval Mode', compute='_compute_config_info')

    available_approver_1_ids = fields.Many2many(
        'res.users',
        'banking_wiz_avail_app1_rel',
        'wizard_id', 'user_id',
        string='Available Level 1 Approvers',
        compute='_compute_config_info',
    )
    available_approver_2_ids = fields.Many2many(
        'res.users',
        'banking_wiz_avail_app2_rel',
        'wizard_id', 'user_id',
        string='Available Level 2 Approvers',
        compute='_compute_config_info',
    )
    filtered_approver_1_ids = fields.Many2many(
        'res.users',
        'banking_wiz_filt_app1_rel',
        'wizard_id', 'user_id',
        string='Filtered Level 1 Approvers',
        compute='_compute_filtered_approvers',
    )
    filtered_approver_2_ids = fields.Many2many(
        'res.users',
        'banking_wiz_filt_app2_rel',
        'wizard_id', 'user_id',
        string='Filtered Level 2 Approvers',
        compute='_compute_filtered_approvers',
    )

    approver_1_selection = fields.Selection([
        ('specific', 'Specific User'),
        ('all', 'All'),
    ], string='Level 1 Selection', required=True, default='specific')
    bypass_approver_1 = fields.Selection([
        ('true', 'True'),
        ('false', 'False'),
    ], string='By pass approver level 1', required=True, default='true')
    approver_1_id = fields.Many2one(
        'res.users',
        string='Level 1 Approver',
        domain="[('id', 'in', filtered_approver_1_ids), ('share', '=', False)]",
    )

    approver_2_selection = fields.Selection([
        ('specific', 'Specific User'),
        ('all', 'All'),
    ], string='Level 2 Selection', required=True, default='specific')
    approver_2_id = fields.Many2one(
        'res.users',
        string='Level 2 Approver',
        domain="[('id', 'in', filtered_approver_2_ids), ('share', '=', False)]",
    )

    reason = fields.Text(string='Reason')
    approval_info = fields.Html(
        string='Approval Information',
        compute='_compute_approval_info',
        readonly=True,
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        payment_id = res.get('payment_id') or self.env.context.get('default_payment_id') or self.env.context.get('active_id')
        request_type = res.get('request_type') or self.env.context.get('default_request_type') or 'confirm'
        is_update = bool(res.get('is_update_mode') or self.env.context.get('default_is_update_mode'))

        if not payment_id:
            return res

        payment = self.env['account.payment'].browse(payment_id)
        if not payment.exists():
            return res

        res['payment_id'] = payment.id
        res['request_type'] = request_type
        res['is_update_mode'] = is_update

        config = self.env['banking.approval.config'].sudo().get_config(company_id=payment.company_id)
        if not config:
            return res

        lvl1_users = config.get_approvers_for_request(request_type, level=1)
        lvl2_users = config.get_approvers_for_request(request_type, level=2)

        if is_update:
            current_lines = payment.approval_line_ids.filtered(lambda l: l.is_current)
            lvl1_approved = current_lines.filtered(lambda l: l.approver_type == 'approver1' and l.state == 'approved')
            lvl1_lines = current_lines.filtered(lambda l: l.approver_type == 'approver1' and l.state in ('pending', 'approved'))
            lvl2_lines = current_lines.filtered(lambda l: l.approver_type == 'approver2' and l.state in ('pending', 'approved'))

            if lvl1_approved:
                res['pm1_already_approved'] = True
                if len(lvl1_approved) == 1:
                    res['approver_1_selection'] = 'specific'
                    res['approver_1_id'] = lvl1_approved[0].user_id.id
                else:
                    res['approver_1_selection'] = 'all'
            elif len(lvl1_lines) > 1:
                res['approver_1_selection'] = 'all'
            elif len(lvl1_lines) == 1:
                res['approver_1_selection'] = 'specific'
                res['approver_1_id'] = lvl1_lines[0].user_id.id

            if config.is_two_way_approval():
                res['bypass_approver_1'] = 'false' if lvl1_lines else 'true'
                if len(lvl2_lines) > 1:
                    res['approver_2_selection'] = 'all'
                elif len(lvl2_lines) == 1:
                    res['approver_2_selection'] = 'specific'
                    res['approver_2_id'] = lvl2_lines[0].user_id.id
            else:
                res['bypass_approver_1'] = 'false'

            if request_type == 'edit' and payment.ks_edit_request_reason:
                res['reason'] = payment.ks_edit_request_reason
            elif request_type == 'cancel' and payment.ks_cancel_request_reason:
                res['reason'] = payment.ks_cancel_request_reason
        else:
            if config.is_two_way_approval():
                res['bypass_approver_1'] = 'true'
                if len(lvl2_users) == 1:
                    res['approver_2_selection'] = 'specific'
                    res['approver_2_id'] = lvl2_users[0].id
            else:
                res['bypass_approver_1'] = 'false'
                if len(lvl1_users) == 1:
                    res['approver_1_selection'] = 'specific'
                    res['approver_1_id'] = lvl1_users[0].id

        return res

    @api.depends('payment_id', 'request_type')
    def _compute_config_info(self):
        for wiz in self:
            company = wiz.payment_id.company_id if wiz.payment_id else self.env.company
            config = self.env['banking.approval.config'].sudo().get_config(company_id=company)
            if config:
                wiz.ks_approval_mode = config.ks_approval_mode
                wiz.available_approver_1_ids = config.get_approvers_for_request(wiz.request_type, level=1)
                wiz.available_approver_2_ids = config.get_approvers_for_request(wiz.request_type, level=2)
            else:
                wiz.ks_approval_mode = 'single'
                wiz.available_approver_1_ids = self.env['res.users']
                wiz.available_approver_2_ids = self.env['res.users']

    @api.depends(
        'available_approver_1_ids', 'available_approver_2_ids',
        'approver_1_selection', 'approver_1_id',
        'approver_2_selection', 'approver_2_id',
        'pm1_already_approved', 'ks_approval_mode', 'bypass_approver_1',
    )
    def _compute_filtered_approvers(self):
        for wiz in self:
            bypass_lvl1 = wiz.ks_approval_mode == 'two_way' and wiz.bypass_approver_1 == 'true'
            avail1 = wiz.available_approver_1_ids
            if (
                not bypass_lvl1
                and not wiz.pm1_already_approved
                and wiz.approver_2_selection == 'specific'
                and wiz.approver_2_id
                and len(avail1 - wiz.approver_2_id) > 0
            ):
                wiz.filtered_approver_1_ids = avail1 - wiz.approver_2_id
            else:
                wiz.filtered_approver_1_ids = avail1

            avail2 = wiz.available_approver_2_ids
            if (
                not bypass_lvl1
                and wiz.approver_1_selection == 'specific'
                and wiz.approver_1_id
                and len(avail2 - wiz.approver_1_id) > 0
            ):
                wiz.filtered_approver_2_ids = avail2 - wiz.approver_1_id
            else:
                wiz.filtered_approver_2_ids = avail2

    @api.depends(
        'payment_id', 'request_type', 'ks_approval_mode',
        'is_update_mode', 'pm1_already_approved', 'bypass_approver_1',
    )
    def _compute_approval_info(self):
        titles = {
            'confirm': _('Banking Payment Confirmation Approval'),
            'edit': _('Banking Payment Edit Approval'),
            'cancel': _('Banking Payment Cancellation Approval'),
        }
        descriptions = {
            'confirm': _('Once approved, this outbound payment voucher will be posted automatically.'),
            'edit': _('Once approved, this payment will be reset to Draft so you can edit it and re-submit for posting approval.'),
            'cancel': _('Once approved, this outbound payment voucher will be cancelled automatically.'),
        }
        for wiz in self:
            html = ''
            if wiz.is_update_mode and wiz.pm1_already_approved:
                html += _(
                    '<div class="alert alert-success" role="alert">'
                    '<strong>Level 1 has already approved this request.</strong> '
                    'Their approval will be preserved; only Level 2 approver(s) will be updated.'
                    '</div>'
                )
            title = titles.get(wiz.request_type, _('Banking Payment Approval'))
            desc = descriptions.get(wiz.request_type, '')
            if wiz.ks_approval_mode == 'two_way':
                if wiz.bypass_approver_1 == 'true':
                    mode_note = _('Two Level Approval (Level 1 Bypassed): Only Level 2 approval is required.')
                else:
                    mode_note = _('Two Level Approval: Level 1 must approve before Level 2 is notified.')
            else:
                mode_note = _('Single Level Approval: Only Level 1 approval is required.')
            html += (
                '<div class="alert alert-info mb-2" role="alert">'
                '<h6 class="mb-1"><strong>%s</strong></h6>'
                '<p class="mb-1">%s</p>'
                '<p class="mb-0"><strong>%s</strong><br/>'
                '%s</p>'
                '</div>'
            ) % (
                title,
                desc,
                mode_note,
                _('Select a specific approver from the list or choose "All" to notify everyone in that level.'),
            )
            wiz.approval_info = html

    @api.onchange('bypass_approver_1')
    def _onchange_bypass_approver_1(self):
        if self.bypass_approver_1 == 'true':
            self.approver_1_id = False
            if (
                self.approver_2_selection == 'specific'
                and not self.approver_2_id
                and len(self.filtered_approver_2_ids) == 1
            ):
                self.approver_2_id = self.filtered_approver_2_ids[0]
        else:
            if (
                self.approver_1_selection == 'specific'
                and not self.approver_1_id
                and len(self.filtered_approver_1_ids) == 1
            ):
                self.approver_1_id = self.filtered_approver_1_ids[0]
            if (
                self.approver_1_selection == 'specific'
                and self.approver_1_id
                and self.approver_2_id == self.approver_1_id
                and len(self.available_approver_2_ids - self.approver_1_id) > 0
            ):
                self.approver_2_id = False

    @api.onchange('approver_1_selection')
    def _onchange_approver_1_selection(self):
        if self.approver_1_selection == 'all':
            self.approver_1_id = False
        elif not self.approver_1_id and len(self.filtered_approver_1_ids) == 1:
            self.approver_1_id = self.filtered_approver_1_ids[0]

    @api.onchange('approver_2_selection')
    def _onchange_approver_2_selection(self):
        if self.approver_2_selection == 'all':
            self.approver_2_id = False
        elif not self.approver_2_id and len(self.filtered_approver_2_ids) == 1:
            self.approver_2_id = self.filtered_approver_2_ids[0]

    @api.onchange('approver_1_id')
    def _onchange_approver_1_id(self):
        if self.approver_1_id and self.approver_2_id == self.approver_1_id:
            if len(self.available_approver_2_ids - self.approver_1_id) > 0:
                self.approver_2_id = False

    @api.onchange('approver_2_id')
    def _onchange_approver_2_id(self):
        if self.approver_2_id and self.approver_1_id == self.approver_2_id and not self.pm1_already_approved:
            if len(self.available_approver_1_ids - self.approver_2_id) > 0:
                self.approver_1_id = False

    def action_submit(self):
        self.ensure_one()
        payment = self.payment_id
        if not payment:
            raise UserError(_('No payment specified.'))
        if payment.payment_type != 'outbound':
            raise UserError(_('Banking Authorised Approver applies only to outbound payments.'))

        config = self.env['banking.approval.config'].sudo().get_config(company_id=payment.company_id)
        if not config:
            raise UserError(_(
                'No active Banking Authorised Approvers configuration found.\n'
                'Please configure approvers in Accounting > Configuration > Banking Authorised Approvers.'
            ))

        if self.request_type in ('edit', 'cancel') and not (self.reason or '').strip():
            raise UserError(_('Reason is required for %s approval requests.') % self.request_type)

        bypass_lvl1 = (
            config.is_two_way_approval()
            and self.bypass_approver_1 == 'true'
            and not self.pm1_already_approved
        )

        # Resolve Level 1 approvers (unless bypassed in Two Level mode)
        approver1_users = self.env['res.users']
        if not bypass_lvl1:
            avail_1 = config.get_approvers_for_request(self.request_type, level=1)
            if not avail_1:
                raise UserError(_(
                    'No Level 1 approvers configured for %s requests in Banking Authorised Approvers.'
                ) % self.request_type)

            if self.approver_1_selection == 'all':
                approver1_users = avail_1
            else:
                if not self.approver_1_id:
                    raise UserError(_('Please select a Level 1 Approver or choose "All".'))
                if self.approver_1_id not in avail_1:
                    raise UserError(_('Selected Level 1 Approver is not in the configured approver list.'))
                approver1_users = self.approver_1_id

        # Resolve Level 2 approvers (if Two Level mode)
        approver2_users = self.env['res.users']
        if config.is_two_way_approval():
            avail_2 = config.get_approvers_for_request(self.request_type, level=2)
            if not avail_2:
                raise UserError(_(
                    'No Level 2 approvers configured for %s requests in Banking Authorised Approvers.'
                ) % self.request_type)
            if self.approver_2_selection == 'all':
                approver2_users = avail_2
            else:
                if not self.approver_2_id:
                    raise UserError(_('Please select a Level 2 Approver or choose "All".'))
                if self.approver_2_id not in avail_2:
                    raise UserError(_('Selected Level 2 Approver is not in the configured approver list.'))
                if (
                    not bypass_lvl1
                    and self.approver_1_selection == 'specific'
                    and self.approver_1_id == self.approver_2_id
                    and len(avail_2 - self.approver_1_id) > 0
                ):
                    raise UserError(_('Level 1 Approver and Level 2 Approver must be different users.'))
                approver2_users = self.approver_2_id

        if self.is_update_mode:
            payment._update_banking_approval_request(
                request_type=self.request_type,
                approver1_users=approver1_users,
                approver2_users=approver2_users,
                reason=self.reason,
                preserve_pm1=self.pm1_already_approved,
            )
        else:
            payment._submit_banking_approval_request(
                request_type=self.request_type,
                approver1_users=approver1_users,
                approver2_users=approver2_users,
                reason=self.reason,
            )

        return {'type': 'ir.actions.act_window_close'}
