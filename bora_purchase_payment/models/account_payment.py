# -*- coding: utf-8 -*-

import logging
from datetime import timedelta

from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

_PENDING_APPROVAL_STATES = ('pending_approval', 'edit_pending', 'cancel_pending')
_PROTECTED_FINANCIAL_FIELDS = (
    'amount',
    'partner_id',
    'date',
    'journal_id',
    'currency_id',
    'payment_method_line_id',
    'payment_type',
    'partner_type',
)


def _get_partner_company_ids(partner):
    """Return company IDs configured on ``partner`` / its commercial partner via ``company_ids``."""
    ids_set = set()
    if not partner:
        return ids_set
    partner_sudo = partner.sudo()
    if 'company_ids' in partner_sudo._fields:
        ids_set |= set(partner_sudo.company_ids.ids)
        if partner_sudo.commercial_partner_id:
            ids_set |= set(partner_sudo.commercial_partner_id.company_ids.ids)
    elif partner_sudo.company_id:
        ids_set.add(partner_sudo.company_id.id)
    return ids_set


def _get_allowed_partner_bank_company_ids(partner, company):
    """Return allowed bank company IDs for a partner, including multi-company ``company_ids``."""
    allowed = {False}
    if company:
        allowed.add(company.id)
        if 'parent_ids' in company._fields:
            allowed |= set(company.parent_ids.ids)
    allowed |= _get_partner_company_ids(partner)
    return allowed


class VendorPaymentApprovalLine(models.Model):
    _inherit = 'vendor.payment.approval.line'

    request_type = fields.Selection([
        ('confirm', 'Confirmation'),
        ('edit', 'Edit'),
        ('cancel', 'Cancel'),
    ], string='Request Type', default='confirm', required=True)
    is_current = fields.Boolean(string='Current Request', default=True, index=True)


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    state = fields.Selection(
        selection_add=[
            ('edit_pending', 'Edit Approval Pending'),
            ('cancel_pending', 'Cancel Pending'),
        ],
        ondelete={
            'edit_pending': 'set default',
            'cancel_pending': 'set default',
        },
    )

    payment_approval_request_id = fields.Many2one(
        comodel_name='vendor.payment.approval.request',
        string='Payment Approval Request',
        copy=False,
        help='The Payment Approval Request linked to this payment',
        index=True,
    )
    ks_payment_done_notified = fields.Boolean(
        string='Payment Done Notification Sent',
        default=False,
        copy=False,
        help='Technical field to prevent duplicate activity notifications upon payment completion.',
    )
    ks_in_process_datetime = fields.Datetime(
        string='In Process Datetime',
        copy=False,
        help='Technical field recording when payment state changed to in_process/paid.',
    )
    ks_memo_updated = fields.Boolean(
        string='Memo Updated',
        default=False,
        copy=False,
        help='Technical field indicating memo has been updated.',
    )
    ks_memo_updated_datetime = fields.Datetime(
        string='Memo Updated Datetime',
        copy=False,
        help='Technical field recording when memo was updated while state is in_process.',
    )
    ks_cust_notified_invoice_ids = fields.Many2many(
        comodel_name='account.move',
        relation='bora_payment_cust_notified_invoice_rel',
        column1='payment_id',
        column2='move_id',
        string='Customer Payment Notified Invoices',
        copy=False,
        help='Technical field tracking customer invoices for which Processed notifications have already been sent.',
    )

    # ── Banking Approval Lifecycle Fields (Confirm / Edit / Cancel) ───────────
    ks_pre_approval_state = fields.Char(
        string='Pre-Approval State',
        copy=False,
    )
    ks_active_request_type = fields.Selection([
        ('confirm', 'Confirmation'),
        ('edit', 'Edit'),
        ('cancel', 'Cancel'),
    ], string='Active Approval Request Type', copy=False)

    ks_edit_approved = fields.Boolean(
        string='Edit Approved',
        default=False,
        copy=False,
        tracking=True,
    )
    ks_edit_request_reason = fields.Text(string='Edit Request Reason', readonly=True, copy=False)
    ks_edit_request_user_id = fields.Many2one('res.users', string='Edit Requested By', readonly=True, copy=False)
    ks_edit_request_date = fields.Datetime(string='Edit Request Date', readonly=True, copy=False)

    ks_cancel_request_reason = fields.Text(string='Cancel Request Reason', readonly=True, copy=False)
    ks_cancel_request_user_id = fields.Many2one('res.users', string='Cancel Requested By', readonly=True, copy=False)
    ks_cancel_request_date = fields.Datetime(string='Cancel Request Date', readonly=True, copy=False)

    ks_is_two_level_approval = fields.Boolean(
        string='Two Level Approval Active',
        compute='_compute_ks_approval_stage_flags',
    )
    ks_has_lvl1_approval = fields.Boolean(
        string='Has Level 1 Approval',
        compute='_compute_ks_approval_stage_flags',
    )
    ks_lvl1_approved = fields.Boolean(
        string='Level 1 Approved',
        compute='_compute_ks_approval_stage_flags',
    )
    ks_lvl2_approved = fields.Boolean(
        string='Level 2 Approved',
        compute='_compute_ks_approval_stage_flags',
    )

    partner_bank_id = fields.Many2one(
        'res.partner.bank',
        string="Recipient Bank Account",
        readonly=False,
        store=True,
        tracking=True,
        compute='_compute_partner_bank_id',
        domain="[('id', 'in', available_partner_bank_ids)]",
        check_company=False,
        ondelete='restrict',
    )

    def _register_hook(self):
        res = super()._register_hook()
        try:
            if 'company_ids' in self.env['res.partner']._fields:
                rule = self.env.ref('base.res_partner_bank_rule', raise_if_not_found=False)
                if rule and 'partner_id.company_ids' not in (rule.domain_force or ''):
                    rule.sudo().write({
                        'domain_force': (
                            "['|', '|', ('company_id', 'parent_of', company_ids), "
                            "('company_id', '=', False), "
                            "('partner_id.company_ids', 'in', company_ids)]"
                        ),
                    })
        except Exception as e:
            _logger.warning("Could not update res_partner_bank_rule: %s", e)
        return res

    @api.depends(
        'partner_id',
        'partner_id.bank_ids.allow_out_payment',
        'partner_id.bank_ids.company_id',
        'company_id',
        'payment_type',
        'journal_id.bank_account_id',
    )
    def _compute_available_partner_bank_ids(self):
        for pay in self:
            if pay.payment_type == 'inbound':
                pay.available_partner_bank_ids = pay.journal_id.bank_account_id
            else:
                partner = pay.partner_id
                if not partner:
                    pay.available_partner_bank_ids = self.env['res.partner.bank']
                    continue
                allowed_company_ids = _get_allowed_partner_bank_company_ids(partner, pay.company_id)
                pay.available_partner_bank_ids = partner.bank_ids.sudo().filtered(
                    lambda x: x.allow_out_payment and x.company_id.id in allowed_company_ids
                )._origin

    @api.depends('available_partner_bank_ids', 'journal_id')
    def _compute_partner_bank_id(self):
        ''' The default partner_bank_id will be the first available trusted bank on the partner. '''
        for pay in self:
            if pay.state != 'draft' and pay.partner_bank_id:
                continue
            if pay.partner_bank_id not in pay.available_partner_bank_ids:
                pay.partner_bank_id = pay.available_partner_bank_ids[:1]._origin

    @api.constrains('state', 'move_id')
    def _check_move_id(self):
        for payment in self:
            if (
                payment.state not in ('draft', 'canceled', 'pending_approval', 'edit_pending', 'cancel_pending', 'rejected')
                and not payment.move_id
                and payment.outstanding_account_id
            ):
                raise ValidationError(_("A payment with an outstanding account cannot be confirmed without having a journal entry."))

    def action_view_payment_approval_request(self):
        """Open the linked payment approval request."""
        self.ensure_one()
        if not self.payment_approval_request_id:
            raise UserError(_('No payment approval request is linked to this payment.'))
        action = {
            'name': _('Payment Approval Request'),
            'type': 'ir.actions.act_window',
            'res_model': 'vendor.payment.approval.request',
            'view_mode': 'form',
            'res_id': self.payment_approval_request_id.id,
            'target': 'current',
        }
        form_view_id = self.env.ref(
            'ks_purchase_advance_payment.view_vendor_payment_approval_request_form',
            raise_if_not_found=False,
        )
        if form_view_id:
            action['views'] = [(form_view_id.id, 'form')]
        return action

    @api.depends('journal_id')
    def _compute_currency_id(self):
        for pay in self:
            pay.currency_id = pay.journal_id.currency_id or pay.journal_id.company_id.sudo().currency_id

    @api.model
    def _find_default_payment_journal(self, company_id, currency=None, fallback_env_company=False, fallback_any_type=False):
        """Find a bank/cash journal compatible with company_id (including parent companies for branches)."""
        Journal = self.env['account.journal']
        searches = []
        if currency:
            searches.extend([
                (True, [('company_id', '=', company_id), ('type', '=', 'bank'), ('currency_id', '=', currency.id)]),
                (True, [*Journal._check_company_domain(company_id), ('type', '=', 'bank'), ('currency_id', '=', currency.id)]),
            ])
        searches.extend([
            (True, [('company_id', '=', company_id), ('type', 'in', ('bank', 'cash'))]),
            (True, [*Journal._check_company_domain(company_id), ('type', 'in', ('bank', 'cash'))]),
        ])
        if fallback_env_company and self.env.company.id != company_id:
            searches.append((True, [('company_id', '=', self.env.company.id), ('type', 'in', ('bank', 'cash'))]))
        searches.append((False, [('type', 'in', ('bank', 'cash'))]))
        if fallback_any_type:
            searches.extend([
                (True, [*Journal._check_company_domain(company_id)]),
                (False, []),
            ])
        for use_sudo, domain in searches:
            journal = (Journal.sudo() if use_sudo else Journal).search(domain, limit=1)
            if journal:
                return journal
        return Journal.browse()

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        po_id = res.get('ks_purchase_order_id') or self.env.context.get('default_ks_purchase_order_id')
        req_id = res.get('payment_approval_request_id') or self.env.context.get('default_payment_approval_request_id')
        if not po_id and req_id:
            req = self.env['vendor.payment.approval.request'].browse(req_id)
            if req.exists() and req.purchase_order_id:
                po_id = req.purchase_order_id.id
                res['ks_purchase_order_id'] = po_id
        if po_id:
            po = self.env['purchase.order'].browse(po_id)
            if po.exists() and (not res.get('memo') or 'advance' in (res.get('memo') or '').lower()):
                res['memo'] = _('Payment for purchase order %s') % (po.name or '')
        if 'journal_id' in fields_list and not res.get('journal_id'):
            company_id = res.get('company_id') or self.env.company.id
            journal = self._find_default_payment_journal(company_id)
            if journal:
                res['journal_id'] = journal.id
        return res

    @api.onchange('payment_approval_request_id')
    def _onchange_payment_approval_request_id(self):
        if self.payment_approval_request_id:
            req = self.payment_approval_request_id
            if req.purchase_order_id:
                self.ks_purchase_order_id = req.purchase_order_id.id
                if not self.memo or 'payment' in (self.memo or '').lower():
                    self.memo = _('Payment for purchase order %s') % (req.purchase_order_id.name or '')
            if req.partner_id:
                self.partner_id = req.partner_id.id
            if req.amount_for_approval:
                self.amount = req.amount_for_approval
            if req.currency_id:
                self.currency_id = req.currency_id.id
            self.payment_type = 'outbound'
            self.partner_type = 'supplier'

    @api.onchange('ks_purchase_order_id')
    def _onchange_ks_purchase_order_id(self):
        if self.ks_purchase_order_id:
            po = self.ks_purchase_order_id
            if not self.partner_id and po.partner_id:
                self.partner_id = po.partner_id.id
            if not self.currency_id and po.currency_id:
                self.currency_id = po.currency_id.id
            if not self.memo or 'payment' in (self.memo or '').lower():
                self.memo = _('Payment for purchase order %s') % (po.name or '')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            req_id = vals.get('payment_approval_request_id')
            po_id = vals.get('ks_purchase_order_id')
            if req_id and not po_id:
                req = self.env['vendor.payment.approval.request'].browse(req_id)
                if req.exists() and req.purchase_order_id:
                    po_id = req.purchase_order_id.id
                    vals['ks_purchase_order_id'] = po_id
            if po_id and (not vals.get('memo') or 'advance' in (vals.get('memo') or '').lower()):
                po = self.env['purchase.order'].browse(po_id)
                if po.exists():
                    vals['memo'] = _('Payment for purchase order %s') % (po.name or '')
            if not vals.get('journal_id'):
                company_id = vals.get('company_id') or self.env.company.id
                journal = self._find_default_payment_journal(company_id, fallback_any_type=True)
                if journal:
                    vals['journal_id'] = journal.id
                    if not vals.get('payment_method_line_id'):
                        outbound = journal.outbound_payment_method_line_ids
                        if outbound:
                            vals['payment_method_line_id'] = outbound[0].id
        return super().create(vals_list)

    def write(self, vals):
        if (
            not self.env.su
            and not self.env.context.get('skip_payment_edit_approval')
            and 'state' not in vals
            and any(f in vals for f in _PROTECTED_FINANCIAL_FIELDS)
        ):
            for payment in self:
                if (
                    payment.payment_type == 'outbound'
                    and payment.state in ('in_process', 'paid', 'pending_approval', 'edit_pending', 'cancel_pending')
                ):
                    raise UserError(_(
                        'Outbound payments cannot be modified directly in the current state. '
                        'Please request Edit Approval first.'
                    ))

        check_memo = 'memo' in vals
        check_state = vals.get('state') in ('in_process', 'paid')
        check_invoices = 'invoice_ids' in vals
        pre_info = {}
        if check_memo or check_state:
            for payment in self:
                pre_info[payment.id] = {
                    'state': payment.state,
                    'memo': (payment.memo or '').strip(),
                    'ks_memo_updated': payment.ks_memo_updated,
                    'ks_in_process_datetime': payment.ks_in_process_datetime,
                    'ks_payment_done_notified': payment.ks_payment_done_notified,
                }

        res = super().write(vals)

        if check_memo or check_state or check_invoices:
            now = fields.Datetime.now()
            new_memo_val = (vals.get('memo') or '').strip() if check_memo else None
            for payment in self:
                post_vals = {}
                if check_invoices and payment.payment_type == 'inbound' and payment.ks_payment_done_notified:
                    post_vals['ks_payment_done_notified'] = False

                if payment.id in pre_info:
                    info = pre_info[payment.id]
                    target_state = payment.state
                    is_inbound = payment.payment_type == 'inbound'

                    if check_memo:
                        if is_inbound:
                            if new_memo_val and new_memo_val != info['memo']:
                                post_vals['ks_memo_updated'] = True
                                if target_state in ('in_process', 'paid'):
                                    post_vals['ks_memo_updated_datetime'] = now
                        elif target_state in ('in_process', 'paid') and not info['ks_payment_done_notified']:
                            post_vals['ks_memo_updated'] = True
                            post_vals['ks_memo_updated_datetime'] = now

                    if target_state in ('in_process', 'paid'):
                        if not info['ks_in_process_datetime'] and not payment.ks_in_process_datetime:
                            post_vals['ks_in_process_datetime'] = now
                        memo_was_updated = post_vals.get('ks_memo_updated') or info['ks_memo_updated']
                        if is_inbound:
                            if memo_was_updated and not post_vals.get('ks_memo_updated_datetime') and (
                                info['state'] not in ('in_process', 'paid') or not payment.ks_memo_updated_datetime
                            ):
                                post_vals['ks_memo_updated_datetime'] = now
                        elif (info['ks_memo_updated'] or check_memo) and not info['ks_payment_done_notified']:
                            post_vals['ks_memo_updated_datetime'] = now

                if post_vals:
                    super(AccountPayment, payment.sudo().with_context(skip_payment_edit_approval=True)).write(post_vals)
        return res

    # ── Approval Helper Methods ───────────────────────────────────────────────

    def _get_banking_approval_config(self):
        self.ensure_one()
        config = self.env['banking.approval.config'].sudo().get_config(company_id=self.company_id)
        if not config:
            raise UserError(_(
                'No active Banking Authorised Approvers configuration found.\n'
                'Please configure approvers in Accounting > Configuration > Banking Authorised Approvers.'
            ))
        return config

    def _get_active_approval_lines(self):
        """Return pending approval lines for the lowest pending sequence (active stage)."""
        self.ensure_one()
        current_pending = self.approval_line_ids.filtered(
            lambda l: l.is_current and l.state == 'pending'
        )
        if not current_pending:
            return self.env['vendor.payment.approval.line']
        min_seq = min(current_pending.mapped('sequence'))
        return current_pending.filtered(lambda l: l.sequence == min_seq)

    @api.depends(
        'state', 'payment_type', 'approval_line_ids.state',
        'approval_line_ids.user_id', 'approval_line_ids.approver_type',
        'approval_line_ids.is_current', 'approval_line_ids.sequence',
    )
    @api.depends_context('uid')
    def _compute_ks_can_approve(self):
        current_user = self.env.user
        for rec in self:
            if rec.state not in _PENDING_APPROVAL_STATES or rec.payment_type != 'outbound':
                rec.ks_can_approve = False
                continue
            active_lines = rec._get_active_approval_lines()
            rec.ks_can_approve = bool(active_lines.filtered(lambda l: l.user_id == current_user))

    @api.depends('state', 'request_user_id', 'ks_edit_request_user_id', 'ks_cancel_request_user_id')
    @api.depends_context('uid')
    def _compute_ks_is_requester(self):
        current_user = self.env.user
        for rec in self:
            if rec.state == 'edit_pending':
                rec.ks_is_requester = rec.ks_edit_request_user_id == current_user
            elif rec.state == 'cancel_pending':
                rec.ks_is_requester = rec.ks_cancel_request_user_id == current_user
            else:
                rec.ks_is_requester = rec.request_user_id == current_user

    @api.depends(
        'state', 'approval_line_ids.state', 'approval_line_ids.approver_type',
        'approval_line_ids.is_current',
    )
    def _compute_ks_approval_stage_flags(self):
        for rec in self:
            current_lines = rec.approval_line_ids.filtered(lambda l: l.is_current)
            lvl1_lines = current_lines.filtered(lambda l: l.approver_type == 'approver1')
            lvl2_lines = current_lines.filtered(lambda l: l.approver_type == 'approver2')
            rec.ks_is_two_level_approval = bool(lvl2_lines)
            rec.ks_has_lvl1_approval = bool(lvl1_lines)
            rec.ks_lvl1_approved = bool(lvl1_lines.filtered(lambda l: l.state == 'approved'))
            rec.ks_lvl2_approved = bool(lvl2_lines.filtered(lambda l: l.state == 'approved'))

    # ── Open Approval Wizards (Confirm / Edit / Cancel / Update) ──────────────

    def _open_banking_approval_wizard(self, request_type, is_update=False):
        self.ensure_one()
        config = self._get_banking_approval_config()
        lvl1_users = config.get_approvers_for_request(request_type, level=1)
        if not lvl1_users:
            raise UserError(_(
                'No Level 1 approvers configured for %s requests.\n'
                'Please configure them in Accounting > Configuration > Banking Authorised Approvers.'
            ) % request_type)
        if config.is_two_way_approval() and not config.get_approvers_for_request(request_type, level=2):
            raise UserError(_(
                'No Level 2 approvers configured for %s requests.\n'
                'Please configure them in Accounting > Configuration > Banking Authorised Approvers.'
            ) % request_type)

        titles = {
            'confirm': _('Submit Payment for Approval'),
            'edit': _('Request Edit Approval'),
            'cancel': _('Request Cancellation Approval'),
        }
        title = _('Update Approvers') if is_update else titles.get(request_type, _('Banking Approval'))
        view_id = self.env.ref('bora_purchase_payment.view_banking_payment_approval_wizard_form', raise_if_not_found=False)
        action = {
            'name': title,
            'type': 'ir.actions.act_window',
            'res_model': 'banking.payment.approval.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_id': self.id,
                'default_payment_id': self.id,
                'default_request_type': request_type,
                'default_is_update_mode': is_update,
            },
        }
        if view_id:
            action['views'] = [(view_id.id, 'form')]
        return action

    def action_submit_and_open_wizard(self):
        """Open Banking Approval wizard to select Level 1 / Level 2 approvers (specific or All)."""
        self.ensure_one()
        if self.payment_type != 'outbound':
            raise UserError(_('Banking Authorised Approver applies only to outbound payments.'))
        if self.state != 'draft':
            raise UserError(_('Only draft payments can be submitted for approval.'))
        if self.amount <= 0:
            raise UserError(_('Payment amount should be greater than 0.'))
        return self._open_banking_approval_wizard('confirm', is_update=False)

    def action_request_edit_wizard(self):
        """Open Banking Approval wizard to request Edit approval for a posted outbound payment."""
        self.ensure_one()
        if self.payment_type != 'outbound':
            raise UserError(_('Banking Authorised Approver applies only to outbound payments.'))
        if self.state not in ('in_process', 'paid'):
            raise UserError(_('Only posted payments can be requested for edit approval.'))
        return self._open_banking_approval_wizard('edit', is_update=False)

    def action_request_cancel_wizard(self):
        """Open Banking Approval wizard to request Cancellation approval for a posted outbound payment."""
        self.ensure_one()
        if self.payment_type != 'outbound':
            raise UserError(_('Banking Authorised Approver applies only to outbound payments.'))
        if self.state not in ('in_process', 'paid'):
            raise UserError(_('Only posted payments can be requested for cancellation approval.'))
        return self._open_banking_approval_wizard('cancel', is_update=False)

    def action_update_approvals(self):
        """Allow requester to update approvers while request is pending."""
        self.ensure_one()
        if self.state not in _PENDING_APPROVAL_STATES:
            raise UserError(_('Update Approvals is only available for pending approval requests.'))
        if not self.ks_is_requester:
            raise UserError(_('Only the user who requested this approval can update the approvers.'))
        req_type = self.ks_active_request_type or (
            'edit' if self.state == 'edit_pending' else
            'cancel' if self.state == 'cancel_pending' else
            'confirm'
        )
        return self._open_banking_approval_wizard(req_type, is_update=True)

    def action_withdraw_approval_request(self):
        """Allow requester to withdraw a pending edit or cancel approval request."""
        for rec in self:
            if rec.state not in ('edit_pending', 'cancel_pending'):
                raise UserError(_('Only pending edit or cancel requests can be withdrawn.'))
            if not rec.ks_is_requester:
                raise UserError(_('Only the original requester can withdraw this request.'))
            rec._cancel_other_payment_approval_activities()
            rec.approval_line_ids.filtered(lambda l: l.is_current and l.state == 'pending').write({
                'state': 'cancelled',
                'remark': _('Withdrawn by %s') % self.env.user.name,
                'action_date': fields.Datetime.now(),
            })
            restore_state = rec.ks_pre_approval_state or 'in_process'
            rec.with_context(skip_payment_edit_approval=True).write({
                'state': restore_state,
                'ks_pre_approval_state': False,
                'ks_active_request_type': False,
            })
            rec.message_post(
                body=_('Approval request withdrawn by <b>%s</b>.') % self.env.user.name,
                subject=_('Approval Request Withdrawn'),
            )
        return True

    # ── Submit & Update Execution (called from wizard) ────────────────────────

    def _build_approval_line_commands(self, request_type, approver1_users, approver2_users):
        commands = []
        for user in approver1_users:
            commands.append((0, 0, {
                'user_id': user.id,
                'approver_type': 'approver1',
                'request_type': request_type,
                'sequence': 10,
                'state': 'pending',
                'is_current': True,
            }))
        for user in approver2_users:
            commands.append((0, 0, {
                'user_id': user.id,
                'approver_type': 'approver2',
                'request_type': request_type,
                'sequence': 20,
                'state': 'pending',
                'is_current': True,
            }))
        return commands

    def _submit_banking_approval_request(self, request_type, approver1_users, approver2_users=None, reason=''):
        self.ensure_one()
        approver2_users = approver2_users or self.env['res.users']

        if request_type == 'confirm' and self.state != 'draft':
            raise UserError(_('Only draft payments can be submitted for confirmation approval.'))
        if request_type in ('edit', 'cancel') and self.state not in ('in_process', 'paid'):
            raise UserError(_('Only posted payments can be submitted for %s approval.') % request_type)

        # Archive any prior approval lines so full audit history is kept
        old_current = self.approval_line_ids.filtered(lambda l: l.is_current)
        if old_current:
            old_current.filtered(lambda l: l.state == 'pending').write({'state': 'cancelled'})
            old_current.write({'is_current': False})

        line_cmds = self._build_approval_line_commands(request_type, approver1_users, approver2_users)

        now = fields.Datetime.now()
        write_vals = {
            'approval_line_ids': line_cmds,
            'ks_active_request_type': request_type,
            'approve_reason': False,
            'reject_reason': False,
            'reject_user_id': False,
            'reject_date': False,
        }

        if request_type == 'confirm':
            write_vals.update({
                'state': 'pending_approval',
                'ks_pre_approval_state': 'draft',
                'request_user_id': self.env.user.id,
                'request_date': now,
                'ks_payment_approved': False,
            })
        elif request_type == 'edit':
            write_vals.update({
                'state': 'edit_pending',
                'ks_pre_approval_state': self.state,
                'ks_edit_request_user_id': self.env.user.id,
                'ks_edit_request_date': now,
                'ks_edit_request_reason': reason or '',
                'ks_edit_approved': False,
            })
        elif request_type == 'cancel':
            write_vals.update({
                'state': 'cancel_pending',
                'ks_pre_approval_state': self.state,
                'ks_cancel_request_user_id': self.env.user.id,
                'ks_cancel_request_date': now,
                'ks_cancel_request_reason': reason or '',
            })

        self.with_context(skip_payment_edit_approval=True).write(write_vals)

        req_label = dict(self._fields['ks_active_request_type'].selection).get(request_type, request_type)
        if approver1_users:
            lvl1_names = ', '.join(approver1_users.mapped('name'))
            msg = _('Payment <b>%s</b> request submitted by <b>%s</b>. Level 1 Approver(s): <b>%s</b>.') % (
                req_label, self.env.user.name, lvl1_names
            )
            if approver2_users:
                msg += _(' Level 2 Approver(s): <b>%s</b>.') % ', '.join(approver2_users.mapped('name'))
        else:
            lvl2_names = ', '.join(approver2_users.mapped('name'))
            msg = _('Payment <b>%s</b> request submitted by <b>%s</b> (Level 1 bypassed). Level 2 Approver(s): <b>%s</b>.') % (
                req_label, self.env.user.name, lvl2_names
            )
        if reason:
            msg += _('<br/>Reason: %s') % reason
        self.message_post(
            body=msg,
            subject=_('Banking Payment %s Approval Requested') % req_label,
        )

        # Notify ONLY Level 1 approvers now; Level 2 is notified after Level 1 approves
        self._notify_next_approver()
        return True

    def _update_banking_approval_request(self, request_type, approver1_users, approver2_users=None, reason='', preserve_pm1=False):
        self.ensure_one()
        approver2_users = approver2_users or self.env['res.users']
        if self.state not in _PENDING_APPROVAL_STATES:
            raise UserError(_('Only pending approval requests can be updated.'))

        self._cancel_other_payment_approval_activities()

        current_lines = self.approval_line_ids.filtered(lambda l: l.is_current)
        if preserve_pm1:
            lvl2_lines = current_lines.filtered(lambda l: l.approver_type == 'approver2')
            if lvl2_lines:
                lvl2_lines.filtered(lambda l: l.state == 'pending').write({
                    'state': 'cancelled',
                    'remark': _('Approver updated by %s') % self.env.user.name,
                })
                lvl2_lines.write({'is_current': False})
            cmds = self._build_approval_line_commands(request_type, self.env['res.users'], approver2_users)
        else:
            current_lines.filtered(lambda l: l.state == 'pending').write({
                'state': 'cancelled',
                'remark': _('Approver updated by %s') % self.env.user.name,
            })
            current_lines.write({'is_current': False})
            cmds = self._build_approval_line_commands(request_type, approver1_users, approver2_users)

        write_vals = {'approval_line_ids': cmds}
        if request_type == 'edit' and reason is not None:
            write_vals['ks_edit_request_reason'] = reason or ''
        elif request_type == 'cancel' and reason is not None:
            write_vals['ks_cancel_request_reason'] = reason or ''

        self.with_context(skip_payment_edit_approval=True).write(write_vals)
        self.message_post(
            body=_('Approval request updated by <b>%s</b>.') % self.env.user.name,
            subject=_('Approval Request Updated'),
        )
        self._notify_next_approver()
        return True

    # ── Notification Helpers ──────────────────────────────────────────────────

    def _get_approval_activity_summary(self, request_type):
        self.ensure_one()
        display_ref = self.name or (self.ks_purchase_order_id and self.ks_purchase_order_id.name) or _('Draft Payment')
        if request_type == 'edit':
            return _('Banking Payment Edit Approval: %s') % display_ref
        if request_type == 'cancel':
            return _('Banking Payment Cancel Approval: %s') % display_ref
        return _('Banking Payment Approval: %s') % display_ref

    def _notify_next_approver(self):
        """Notify ONLY the users in the current active approval level (Level 1 first, then Level 2)."""
        self.ensure_one()
        active_lines = self._get_active_approval_lines()
        if not active_lines:
            return
        approvers = active_lines.mapped('user_id').filtered(lambda u: u.active and not u.share)
        if not approvers:
            return

        request_type = self.ks_active_request_type or (
            'edit' if self.state == 'edit_pending' else
            'cancel' if self.state == 'cancel_pending' else
            'confirm'
        )
        stage_label = _('Level 2') if active_lines[0].approver_type == 'approver2' else _('Level 1')
        req_title_map = {
            'confirm': _('Payment Confirmation Approval Request'),
            'edit': _('Payment Edit Approval Request'),
            'cancel': _('Payment Cancellation Approval Request'),
        }
        req_title = req_title_map.get(request_type, _('Payment Approval Request'))
        requester = (
            self.ks_edit_request_user_id if request_type == 'edit' else
            self.ks_cancel_request_user_id if request_type == 'cancel' else
            self.request_user_id
        ) or self.env.user
        reason = (
            self.ks_edit_request_reason if request_type == 'edit' else
            self.ks_cancel_request_reason if request_type == 'cancel' else
            ''
        )

        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        activity_type_id = todo_type.id if todo_type else False

        currency_symbol = self.currency_id.symbol or self.currency_id.name or ''
        formatted_amount = f"{currency_symbol} {self.amount:,.2f}".strip()
        display_ref = self.name or (self.ks_purchase_order_id and self.ks_purchase_order_id.name) or _('Draft Payment')
        vendor_name = self.partner_id.display_name or _('N/A')
        memo = self.memo or _('N/A')
        date_str = str(self.date or fields.Date.context_today(self))

        summary = self._get_approval_activity_summary(request_type)
        reason_html = f"<li><strong>Reason:</strong> {reason}</li>" if reason else ""
        note = _(
            "<p><strong>%(title)s (%(stage)s)</strong></p>"
            "<ul>"
            "<li><strong>Payment:</strong> %(ref)s</li>"
            "<li><strong>Partner / Vendor:</strong> %(vendor)s</li>"
            "<li><strong>Amount:</strong> %(amount)s</li>"
            "<li><strong>Memo:</strong> %(memo)s</li>"
            "<li><strong>Date:</strong> %(date)s</li>"
            "<li><strong>Requested By:</strong> %(requester)s</li>"
            "%(reason)s"
            "</ul>"
        ) % {
            'title': req_title,
            'stage': stage_label,
            'ref': display_ref,
            'vendor': vendor_name,
            'amount': formatted_amount,
            'memo': memo,
            'date': date_str,
            'requester': requester.name,
            'reason': reason_html,
        }

        for user in approvers:
            existing = self.activity_ids.filtered(
                lambda a: a.user_id == user and 'Approval' in (a.summary or '') and 'Banking Payment' in (a.summary or '')
            )
            if not existing:
                try:
                    self.activity_schedule(
                        act_type_xmlid='mail.mail_activity_data_todo',
                        activity_type_id=activity_type_id,
                        user_id=user.id,
                        summary=summary,
                        note=note,
                    )
                except Exception as e:
                    _logger.warning("Failed to schedule approval activity on payment %s for user %s: %s", self.id, user.id, e)

            try:
                self.env['bus.bus']._sendone(
                    user.partner_id,
                    'simple_notification',
                    {
                        'type': 'info',
                        'title': summary,
                        'message': _('%s (%s) — %s (%s)') % (req_title, stage_label, display_ref, formatted_amount),
                        'sticky': False,
                    },
                )
            except Exception as e:
                _logger.warning("Failed to send bus notification to user %s: %s", user.id, e)

        try:
            self.message_post(
                body=note,
                subject=summary,
                partner_ids=approvers.mapped('partner_id').ids,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        except Exception as e:
            _logger.warning("Failed to post targeted notification on payment %s: %s", self.id, e)

    def _create_banking_approval_activities(self, approvers):
        """Backward-compatible wrapper that delegates to active-stage notification."""
        self.ensure_one()
        return self._notify_next_approver()

    def _is_approval_activity(self, activity):
        summary = activity.summary or ''
        return (
            ('Banking Payment' in summary and 'Approval' in summary)
            or 'Payment Approval' in summary
        )

    def _mark_payment_approval_activity_done(self, user, feedback=''):
        """Mark the approval to-do activity for the given user as done."""
        activities = self.env['mail.activity'].sudo().search([
            ('res_model', '=', 'account.payment'),
            ('res_id', '=', self.id),
            ('user_id', '=', user.id),
        ]).filtered(self._is_approval_activity)
        for act in activities:
            try:
                act.with_context(skip_activity_approval_hook=True).action_feedback(feedback=feedback)
            except Exception as e:
                _logger.warning("Could not mark activity %s done: %s", act.id, e)
                try:
                    act.unlink()
                except Exception:
                    pass

    def _cancel_other_payment_approval_activities(self, excluded_user=None):
        """Cancel (unlink) approval to-do activities on this payment for other users."""
        domain = [
            ('res_model', '=', 'account.payment'),
            ('res_id', '=', self.id),
        ]
        if excluded_user:
            domain.append(('user_id', '!=', excluded_user.id))
        activities = self.env['mail.activity'].sudo().search(domain).filtered(self._is_approval_activity)
        if activities:
            try:
                activities.unlink()
            except Exception as e:
                _logger.warning("Failed to unlink approval activities on payment %s: %s", self.id, e)

    # ── Approve / Reject / Standard Actions ───────────────────────────────────

    def action_post(self):
        outbound_unapproved = self.filtered(
            lambda p: p.payment_type == 'outbound'
            and (p.state in _PENDING_APPROVAL_STATES or (p.state == 'draft' and not p.ks_payment_approved))
        )
        if outbound_unapproved and not self.env.context.get('skip_payment_approval'):
            if len(self) == 1:
                payment = self[0]
                if payment.state in _PENDING_APPROVAL_STATES:
                    raise UserError(_('This payment has a pending approval request and cannot be posted yet.'))
                if payment.state == 'draft' and not payment.ks_payment_approved:
                    return payment.action_submit_and_open_wizard()
            else:
                for payment in outbound_unapproved:
                    if payment.state in _PENDING_APPROVAL_STATES:
                        raise UserError(_('Payment %s has a pending approval request and cannot be posted yet.') % (payment.name or payment.id))
                raise UserError(_(
                    'Outbound payments require Banking Authorised Approval before posting. '
                    'Please open each payment and click "Submit for Approval".'
                ))

        res = super(AccountPayment, self.with_context(skip_payment_approval=True)).action_post()
        now = fields.Datetime.now()
        for payment in self:
            vals_to_write = {}
            if payment.ks_edit_approved:
                vals_to_write['ks_edit_approved'] = False
            if payment.state in ('in_process', 'paid'):
                if not payment.ks_in_process_datetime:
                    vals_to_write['ks_in_process_datetime'] = now
                if payment.payment_type == 'inbound' and payment.ks_memo_updated and not payment.ks_memo_updated_datetime:
                    vals_to_write['ks_memo_updated_datetime'] = now
            if vals_to_write:
                payment.with_context(skip_payment_edit_approval=True).write(vals_to_write)
        return res

    def _do_approve(self, reason):
        """Approve current active level for Confirm, Edit, or Cancel request."""
        self.ensure_one()
        if self.state not in _PENDING_APPROVAL_STATES:
            raise UserError(_('Only pending approval payments can be approved.'))

        current_user = self.env.user
        active_lines = self._get_active_approval_lines()
        my_line = active_lines.filtered(lambda l: l.user_id == current_user)[:1]
        if not my_line:
            raise UserError(_(
                'You are not an authorised approver for the current level of this payment, '
                'or it has already been processed.'
            ))

        if my_line.approver_type == 'approver2':
            has_lvl1_lines = self.approval_line_ids.filtered(
                lambda l: l.is_current and l.approver_type == 'approver1' and l.state != 'cancelled'
            )
            if has_lvl1_lines:
                approver1_done = has_lvl1_lines.filtered(lambda l: l.state == 'approved')
                if not approver1_done:
                    raise UserError(_('Level 1 Approver must approve before Level 2 Approver can approve.'))

        now = fields.Datetime.now()
        my_line.write({
            'state': 'approved',
            'remark': reason or '',
            'action_date': now,
        })

        # Cancel other pending lines at the same level (when "All" was selected)
        other_same_level = active_lines.filtered(lambda l: l.id != my_line.id and l.state == 'pending')
        if other_same_level:
            other_same_level.write({
                'state': 'cancelled',
                'remark': _('Approval no longer required (approved by %s)') % current_user.name,
                'action_date': now,
            })

        self._mark_payment_approval_activity_done(
            current_user,
            feedback=_('Approved: %s') % (reason or _('Approved')),
        )
        # Cancel activities of other approvers at this completed level
        for other_user in other_same_level.mapped('user_id'):
            acts = self.env['mail.activity'].sudo().search([
                ('res_model', '=', 'account.payment'),
                ('res_id', '=', self.id),
                ('user_id', '=', other_user.id),
            ]).filtered(self._is_approval_activity)
            if acts:
                acts.unlink()

        stage_label = _('Level 2') if my_line.approver_type == 'approver2' else _('Level 1')
        request_type = self.ks_active_request_type or (
            'edit' if self.state == 'edit_pending' else
            'cancel' if self.state == 'cancel_pending' else
            'confirm'
        )

        # Check if another approval level remains (e.g. Level 2 in Two Level mode)
        next_pending = self._get_active_approval_lines()
        if next_pending:
            self.message_post(
                body=_(
                    '%(stage)s approved by <b>%(user)s</b>. Reason: %(reason)s<br/>'
                    'Forwarding to Level 2 Approver(s).'
                ) % {
                    'stage': stage_label,
                    'user': current_user.name,
                    'reason': reason or _('None'),
                },
                subject=_('Level 1 Approved'),
            )
            self._notify_next_approver()
            return True

        # All required levels approved — execute final action
        self._cancel_other_payment_approval_activities(excluded_user=current_user)

        if request_type == 'confirm':
            self.with_context(skip_payment_edit_approval=True).write({
                'ks_payment_approved': True,
                'ks_edit_approved': False,
                'approve_reason': reason or '',
                'state': 'draft',
                'ks_active_request_type': False,
                'ks_pre_approval_state': False,
            })
            self.message_post(
                body=_('Payment approved by <b>%s</b> (%s). Posting payment voucher. Reason: %s') % (
                    current_user.name, stage_label, reason or _('None')
                ),
                subject=_('Payment Approved & Posted'),
            )
            res = super(AccountPayment, self.with_context(skip_payment_approval=True)).action_post()
            for payment in self:
                if payment.state in ('in_process', 'paid') and not payment.ks_in_process_datetime:
                    payment.ks_in_process_datetime = fields.Datetime.now()
            return res

        elif request_type == 'edit':
            restore_state = self.ks_pre_approval_state or 'in_process'
            self.with_context(skip_payment_edit_approval=True).write({
                'state': restore_state,
                'approve_reason': reason or '',
                'ks_edit_approved': True,
                'ks_payment_approved': False,
                'ks_active_request_type': False,
                'ks_pre_approval_state': False,
            })
            super(AccountPayment, self.with_context(skip_payment_edit_approval=True)).action_draft()
            self.with_context(skip_payment_edit_approval=True).write({
                'ks_edit_approved': True,
                'ks_payment_approved': False,
            })
            self.message_post(
                body=_(
                    'Edit request approved by <b>%s</b> (%s). Payment reset to Draft for editing. '
                    'Reason: %s'
                ) % (current_user.name, stage_label, reason or _('None')),
                subject=_('Payment Edit Approved'),
            )
            if self.ks_edit_request_user_id:
                self.env['bus.bus']._sendone(
                    self.ks_edit_request_user_id.partner_id,
                    'simple_notification',
                    {
                        'type': 'success',
                        'title': _('Payment Edit Approved'),
                        'message': _('Your edit request for %s has been approved.') % (self.name or _('Payment')),
                        'sticky': True,
                    },
                )
            return True

        elif request_type == 'cancel':
            restore_state = self.ks_pre_approval_state or 'in_process'
            self.with_context(skip_payment_edit_approval=True).write({
                'state': restore_state,
                'approve_reason': reason or '',
                'ks_active_request_type': False,
                'ks_pre_approval_state': False,
            })
            res = super(AccountPayment, self.with_context(skip_payment_cancel_approval=True)).action_cancel()
            self.message_post(
                body=_(
                    'Cancellation request approved by <b>%s</b> (%s). Payment cancelled. '
                    'Reason: %s'
                ) % (current_user.name, stage_label, reason or _('None')),
                subject=_('Payment Cancellation Approved'),
            )
            if self.ks_cancel_request_user_id:
                self.env['bus.bus']._sendone(
                    self.ks_cancel_request_user_id.partner_id,
                    'simple_notification',
                    {
                        'type': 'success',
                        'title': _('Payment Cancellation Approved'),
                        'message': _('Your cancellation request for %s has been approved.') % (self.name or _('Payment')),
                        'sticky': True,
                    },
                )
            return res

        return True

    def _do_reject(self, reason):
        """Reject the current active level for Confirm, Edit, or Cancel request."""
        self.ensure_one()
        if self.state not in _PENDING_APPROVAL_STATES:
            raise UserError(_('Only pending approval payments can be rejected.'))

        current_user = self.env.user
        active_lines = self._get_active_approval_lines()
        my_line = active_lines.filtered(lambda l: l.user_id == current_user)[:1]
        if not my_line:
            raise UserError(_(
                'You are not an authorised approver for the current level of this payment, '
                'or it has already been processed.'
            ))

        now = fields.Datetime.now()
        my_line.write({
            'state': 'rejected',
            'remark': reason or '',
            'action_date': now,
        })
        remaining_lines = self.approval_line_ids.filtered(
            lambda l: l.is_current and l.state == 'pending' and l.id != my_line.id
        )
        if remaining_lines:
            remaining_lines.write({
                'state': 'cancelled',
                'remark': _('Rejected by %s') % current_user.name,
                'action_date': now,
            })

        self._mark_payment_approval_activity_done(
            current_user,
            feedback=_('Rejected: %s') % (reason or _('Rejected')),
        )
        self._cancel_other_payment_approval_activities(excluded_user=current_user)

        request_type = self.ks_active_request_type or (
            'edit' if self.state == 'edit_pending' else
            'cancel' if self.state == 'cancel_pending' else
            'confirm'
        )

        if request_type in ('edit', 'cancel'):
            restore_state = self.ks_pre_approval_state or 'in_process'
            self.with_context(skip_payment_edit_approval=True).write({
                'state': restore_state,
                'reject_reason': reason or '',
                'reject_user_id': current_user.id,
                'reject_date': now,
                'ks_active_request_type': False,
                'ks_pre_approval_state': False,
            })
            req_label = _('Edit') if request_type == 'edit' else _('Cancellation')
            self.message_post(
                body=_('Payment <b>%s</b> request was <b>rejected</b> by %s. Reason: %s') % (
                    req_label, current_user.name, reason or _('None')
                ),
                subject=_('Payment %s Rejected') % req_label,
            )
            requester = self.ks_edit_request_user_id if request_type == 'edit' else self.ks_cancel_request_user_id
            if requester:
                self.env['bus.bus']._sendone(
                    requester.partner_id,
                    'simple_notification',
                    {
                        'type': 'danger',
                        'title': _('Payment %s Rejected') % req_label,
                        'message': _('Your %s request for %s was rejected.') % (
                            request_type, self.name or _('Payment')
                        ),
                        'sticky': True,
                    },
                )
        else:
            self.with_context(skip_payment_edit_approval=True).write({
                'state': 'rejected',
                'reject_reason': reason or '',
                'reject_user_id': current_user.id,
                'reject_date': now,
                'ks_active_request_type': False,
                'ks_pre_approval_state': False,
            })
            self.message_post(
                body=_('Payment was <b>rejected</b> by %s. Reason: %s') % (current_user.name, reason or _('None')),
                subject=_('Payment Rejected'),
            )
        return True

    def action_reset_to_draft(self):
        for rec in self:
            if rec.state in ('edit_pending', 'cancel_pending'):
                raise UserError(_(
                    'Use "Withdraw Request" to cancel a pending edit or cancellation approval request.'
                ))
            if rec.state not in ('pending_approval', 'rejected'):
                raise UserError(_('Only pending or rejected payments can be reset to draft.'))
            rec._cancel_other_payment_approval_activities()
            rec.approval_line_ids.filtered(lambda l: l.is_current and l.state == 'pending').write({
                'state': 'cancelled',
                'remark': _('Reset to draft by %s') % self.env.user.name,
            })
            rec.approval_line_ids.filtered(lambda l: l.is_current).write({'is_current': False})
        self.write({
            'state': 'draft',
            'ks_payment_approved': False,
            'ks_edit_approved': False,
            'ks_active_request_type': False,
            'ks_pre_approval_state': False,
            'approve_reason': False,
            'reject_reason': False,
            'reject_user_id': False,
            'reject_date': False,
        })
        return True

    def action_draft(self):
        if any(p.state in ('edit_pending', 'cancel_pending') for p in self) and not self.env.context.get('skip_payment_edit_approval'):
            raise UserError(_('Cannot reset to draft while an edit or cancellation approval request is pending.'))

        pending_or_rejected = self.filtered(lambda p: p.state in ('pending_approval', 'rejected'))
        if pending_or_rejected:
            pending_or_rejected.action_reset_to_draft()

        remaining = self - pending_or_rejected
        if not remaining:
            return True

        outbound_posted = remaining.filtered(
            lambda p: p.payment_type == 'outbound' and p.state in ('in_process', 'paid')
        )
        if outbound_posted and not self.env.context.get('skip_payment_edit_approval'):
            if len(remaining) == 1:
                return outbound_posted[0].action_request_edit_wizard()
            raise UserError(_(
                'Posted outbound payments require Edit Approval before resetting to draft.'
            ))

        res = super(AccountPayment, remaining).action_draft()
        for payment in remaining:
            payment._cancel_other_payment_approval_activities()
        vals = {
            'ks_payment_done_notified': False,
            'ks_in_process_datetime': False,
            'ks_memo_updated': False,
            'ks_memo_updated_datetime': False,
            'ks_cust_notified_invoice_ids': [(5, 0, 0)],
            'ks_payment_approved': False,
            'ks_active_request_type': False,
            'ks_pre_approval_state': False,
        }
        if not self.env.context.get('skip_payment_edit_approval'):
            vals['ks_edit_approved'] = False
        remaining.with_context(skip_payment_edit_approval=True).write(vals)
        return res

    def action_cancel(self):
        if any(p.state in ('edit_pending', 'cancel_pending') for p in self) and not self.env.context.get('skip_payment_cancel_approval'):
            raise UserError(_('Cannot cancel while an edit or cancellation approval request is pending.'))

        outbound_posted = self.filtered(
            lambda p: p.payment_type == 'outbound' and p.state in ('in_process', 'paid')
        )
        if outbound_posted and not self.env.context.get('skip_payment_cancel_approval'):
            if len(self) == 1:
                return outbound_posted[0].action_request_cancel_wizard()
            raise UserError(_(
                'Posted outbound payments require Cancellation Approval before cancelling.'
            ))

        for payment in self:
            if payment.state == 'pending_approval':
                payment._cancel_other_payment_approval_activities()
                payment.approval_line_ids.filtered(lambda l: l.is_current and l.state == 'pending').write({
                    'state': 'cancelled',
                    'remark': _('Cancelled by %s') % self.env.user.name,
                })
                payment.approval_line_ids.filtered(lambda l: l.is_current).write({'is_current': False})
        res = super().action_cancel()
        self.with_context(skip_payment_edit_approval=True).write({
            'ks_active_request_type': False,
            'ks_pre_approval_state': False,
            'ks_edit_approved': False,
        })
        return res

    # ── Payment Done Notification Cron & Activities ───────────────────────────

    @api.model
    def _get_or_create_processed_activity_type(self):
        """Get or dynamically duplicate/create the 'Processed' activity type from 'To-Do'."""
        processed_type = self.env.ref('bora_purchase_payment.mail_activity_data_processed', raise_if_not_found=False)
        if not processed_type:
            processed_type = self.env['mail.activity.type'].sudo().search([('name', '=', 'Processed')], limit=1)
        if not processed_type:
            todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
            vals = {
                'name': 'Processed',
                'icon': todo_type.icon if todo_type else 'fa-check',
                'sequence': (todo_type.sequence + 1) if todo_type else 13,
                'category': todo_type.category if todo_type else 'default',
                'delay_count': 0,
                'delay_unit': todo_type.delay_unit if todo_type else 'days',
                'chaining_type': todo_type.chaining_type if todo_type else 'suggest',
                'active': True,
            }
            processed_type = self.env['mail.activity.type'].sudo().create(vals)
            data_rec = self.env['ir.model.data'].sudo().search([
                ('module', '=', 'bora_purchase_payment'),
                ('name', '=', 'mail_activity_data_processed'),
            ], limit=1)
            if not data_rec:
                self.env['ir.model.data'].sudo().create({
                    'module': 'bora_purchase_payment',
                    'name': 'mail_activity_data_processed',
                    'model': 'mail.activity.type',
                    'res_id': processed_type.id,
                    'noupdate': True,
                })
        return processed_type

    def _create_payment_done_activities(self):
        """Create activities for PO followers and Payment Approval Request followers/approvers
        when payment transitions to 'in_process'."""
        for payment in self:
            if payment.ks_payment_done_notified:
                continue

            po = payment.ks_purchase_order_id
            if not po and payment.payment_approval_request_id:
                po = payment.payment_approval_request_id.purchase_order_id
            if not po and hasattr(payment, '_ks_get_linked_purchase_order'):
                po = payment._ks_get_linked_purchase_order()

            req = payment.payment_approval_request_id
            if not req and po:
                req = self.env['vendor.payment.approval.request'].search([
                    ('purchase_order_id', '=', po.id)
                ], order='id desc', limit=1)

            if not po and not req:
                payment.ks_payment_done_notified = True
                continue

            currency_symbol = payment.currency_id.symbol or payment.currency_id.name or ''
            formatted_amount = f"{currency_symbol} {payment.amount:,.2f}".strip()
            po_name = po.name if po else _('N/A')

            req_name = _('N/A')
            if req:
                req_name = f"Request #{req.id}"
                if req.purchase_order_id and req.purchase_order_id.name:
                    req_name += f" ({req.purchase_order_id.name})"
                elif req.display_name:
                    req_name += f" ({req.display_name})"

            payment_name = payment.name or _('Draft Payment')
            vendor_name = payment.partner_id.display_name or (po.partner_id.display_name if po else _('N/A'))
            payment_memo = payment.memo or _('N/A')
            payment_date = str(payment.date or fields.Date.context_today(payment))

            summary = _('Vendor Payment Done: %s') % (po.name if po else payment_name)
            note = _(
                "<p><strong>Vendor Payment has been processed and is now in process.</strong></p>"
                "<ul>"
                "<li><strong>Purchase Order:</strong> %s</li>"
                "<li><strong>Payment Request:</strong> %s</li>"
                "<li><strong>Payment Reference:</strong> %s</li>"
                "<li><strong>Vendor:</strong> %s</li>"
                "<li><strong>Payment Amount:</strong> %s</li>"
                "<li><strong>Memo:</strong> %s</li>"
                "<li><strong>Payment Date:</strong> %s</li>"
                "</ul>"
            ) % (
                po_name,
                req_name,
                payment_name,
                vendor_name,
                formatted_amount,
                payment_memo,
                payment_date,
            )

            processed_type = self._get_or_create_processed_activity_type()
            activity_type_id = processed_type.id if processed_type else False
            act_type_xmlid = 'bora_purchase_payment.mail_activity_data_processed' if processed_type else 'mail.mail_activity_data_todo'

            if po:
                po_users = po.message_follower_ids.mapped('partner_id.user_ids').filtered(
                    lambda u: u.active and not u.share
                )
                if po.user_id and po.user_id.active and not po.user_id.share:
                    po_users |= po.user_id

                for user in po_users:
                    existing = po.activity_ids.filtered(
                        lambda a: a.user_id == user and (payment_name in (a.summary or '') or (a.note and payment_name in a.note))
                    )
                    if not existing:
                        try:
                            po.activity_schedule(
                                act_type_xmlid=act_type_xmlid,
                                activity_type_id=activity_type_id,
                                user_id=user.id,
                                summary=summary,
                                note=note,
                            )
                        except Exception as e:
                            _logger.warning("Failed to schedule payment done activity on PO %s for user %s: %s", po.id, user.id, e)

                partner_ids_to_notify = po.message_follower_ids.mapped('partner_id').ids
                try:
                    po.message_post(
                        body=note,
                        subject=summary,
                        partner_ids=partner_ids_to_notify,
                    )
                except Exception as e:
                    _logger.warning("Failed to post payment done message on PO %s: %s", po.id, e)

            if req:
                req_users = req.message_follower_ids.mapped('partner_id.user_ids').filtered(
                    lambda u: u.active and not u.share
                )
                req_users |= req.approval_line_ids.mapped('user_id').filtered(
                    lambda u: u.active and not u.share
                )
                if req.assigned_approver_id and req.assigned_approver_id.active and not req.assigned_approver_id.share:
                    req_users |= req.assigned_approver_id
                if req.request_user_id and req.request_user_id.active and not req.request_user_id.share:
                    req_users |= req.request_user_id
                req_users |= payment.approval_line_ids.mapped('user_id').filtered(
                    lambda u: u.active and not u.share
                )
                if payment.request_user_id and payment.request_user_id.active and not payment.request_user_id.share:
                    req_users |= payment.request_user_id

                for user in req_users:
                    existing = req.activity_ids.filtered(
                        lambda a: a.user_id == user and (payment_name in (a.summary or '') or (a.note and payment_name in a.note))
                    )
                    if not existing:
                        try:
                            req.activity_schedule(
                                act_type_xmlid=act_type_xmlid,
                                activity_type_id=activity_type_id,
                                user_id=user.id,
                                summary=summary,
                                note=note,
                            )
                        except Exception as e:
                            _logger.warning("Failed to schedule payment done activity on Request %s for user %s: %s", req.id, user.id, e)

                try:
                    req.message_post(
                        body=note,
                        subject=summary,
                    )
                except Exception as e:
                    _logger.warning("Failed to post payment done message on Request %s: %s", req.id, e)

            elif not po and payment.approval_line_ids:
                payment_approvers = payment.approval_line_ids.mapped('user_id').filtered(
                    lambda u: u.active and not u.share
                )
                if payment.request_user_id and payment.request_user_id.active and not payment.request_user_id.share:
                    payment_approvers |= payment.request_user_id

                for user in payment_approvers:
                    existing = payment.activity_ids.filtered(
                        lambda a: a.user_id == user and (payment_name in (a.summary or '') or (a.note and payment_name in a.note))
                    )
                    if not existing:
                        try:
                            payment.activity_schedule(
                                act_type_xmlid=act_type_xmlid,
                                activity_type_id=activity_type_id,
                                user_id=user.id,
                                summary=summary,
                                note=note,
                            )
                        except Exception as e:
                            _logger.warning("Failed to schedule payment done activity on payment %s for user %s: %s", payment.id, user.id, e)

            payment.ks_payment_done_notified = True

    def _notify_followers_payment_processed(self, record, summary, note, payment_name, invoice_name, processed_type):
        """Schedule a 'Processed' activity and post a chatter notification for all followers of record."""
        self.ensure_one()
        target = record.with_company(self.company_id) if self.company_id else record
        activity_type_id = processed_type.id if processed_type else False
        act_type_xmlid = 'bora_purchase_payment.mail_activity_data_processed' if processed_type else 'mail.mail_activity_data_todo'

        follower_users = target.message_follower_ids.mapped('partner_id.user_ids').filtered(
            lambda u: u.active and not u.share
        )
        for user in follower_users:
            existing = target.activity_ids.filtered(
                lambda a: (
                    a.user_id == user
                    and (not activity_type_id or a.activity_type_id.id == activity_type_id)
                    and payment_name in (a.summary or '')
                    and invoice_name in (a.summary or '')
                )
            )
            if not existing:
                try:
                    target.activity_schedule(
                        act_type_xmlid=act_type_xmlid,
                        activity_type_id=activity_type_id,
                        user_id=user.id,
                        summary=summary,
                        note=note,
                    )
                except Exception as e:
                    _logger.warning(
                        "Failed to schedule processed activity on %s %s for user %s: %s",
                        target._name, target.id, user.id, e,
                    )

        partner_ids_to_notify = follower_users.mapped('partner_id').ids
        try:
            target.message_post(
                body=note,
                subject=summary,
                partner_ids=partner_ids_to_notify,
            )
        except Exception as e:
            _logger.warning(
                "Failed to post processed notification on %s %s: %s",
                target._name, target.id, e,
            )

    def _create_customer_payment_done_activities(self):
        """Create 'Processed' activities and chatter notifications for all followers of
        reconciled customer invoices, linked sales orders, and delivery transfers."""
        processed_type = self._get_or_create_processed_activity_type()

        for payment in self:
            if payment.payment_type != 'inbound' or payment.state not in ('in_process', 'paid'):
                continue

            reconciled_invoices = payment.reconciled_invoice_ids.filtered(
                lambda m: m.move_type == 'out_invoice' and m.state == 'posted'
            )
            pending_invoices = reconciled_invoices - payment.ks_cust_notified_invoice_ids
            if not pending_invoices:
                continue

            currency_symbol = payment.currency_id.symbol or payment.currency_id.name or ''
            formatted_amount = f"{currency_symbol} {payment.amount:,.2f}".strip()
            payment_name = payment.name or _('Draft Payment')
            payment_memo = payment.memo or _('N/A')
            payment_date = str(payment.date or fields.Date.context_today(payment))

            for invoice in pending_invoices:
                sale_orders = invoice.line_ids.mapped('sale_line_ids.order_id')
                pickings = self.env['stock.picking']
                if sale_orders and 'picking_ids' in sale_orders._fields:
                    pickings |= sale_orders.mapped('picking_ids').filtered(
                        lambda p: p.picking_type_id.code == 'outgoing' and p.state != 'cancel'
                    )
                if 'move_ids' in self.env['sale.order.line']._fields:
                    pickings |= invoice.line_ids.mapped('sale_line_ids.move_ids.picking_id').filtered(
                        lambda p: p.picking_type_id.code == 'outgoing' and p.state != 'cancel'
                    )

                invoice_name = invoice.name or _('N/A')
                so_names = ', '.join(sale_orders.mapped('name')) if sale_orders else _('N/A')
                picking_names = ', '.join(pickings.mapped('name')) if pickings else _('N/A')
                customer_name = invoice.partner_id.display_name or payment.partner_id.display_name or _('N/A')

                summary = _('Customer Payment Processed: %s (%s)') % (invoice_name, payment_name)
                note = Markup(
                    "<p><strong>%(title)s</strong></p>"
                    "<ul>"
                    "<li><strong>%(lbl_inv)s:</strong> %(inv)s</li>"
                    "<li><strong>%(lbl_so)s:</strong> %(so)s</li>"
                    "<li><strong>%(lbl_pick)s:</strong> %(pick)s</li>"
                    "<li><strong>%(lbl_pay)s:</strong> %(pay)s</li>"
                    "<li><strong>%(lbl_cust)s:</strong> %(cust)s</li>"
                    "<li><strong>%(lbl_amt)s:</strong> %(amt)s</li>"
                    "<li><strong>%(lbl_memo)s:</strong> %(memo)s</li>"
                    "<li><strong>%(lbl_date)s:</strong> %(date)s</li>"
                    "</ul>"
                ) % {
                    'title': _('Customer Payment has been reconciled and processed.'),
                    'lbl_inv': _('Customer Invoice'),
                    'inv': escape(invoice_name),
                    'lbl_so': _('Sales Order'),
                    'so': escape(so_names),
                    'lbl_pick': _('Delivery Transfer'),
                    'pick': escape(picking_names),
                    'lbl_pay': _('Payment Reference'),
                    'pay': escape(payment_name),
                    'lbl_cust': _('Customer'),
                    'cust': escape(customer_name),
                    'lbl_amt': _('Payment Amount'),
                    'amt': escape(formatted_amount),
                    'lbl_memo': _('Memo'),
                    'memo': escape(payment_memo),
                    'lbl_date': _('Payment Date'),
                    'date': escape(payment_date),
                }

                for record in [invoice, *sale_orders, *pickings]:
                    payment._notify_followers_payment_processed(
                        record=record,
                        summary=summary,
                        note=note,
                        payment_name=payment_name,
                        invoice_name=invoice_name,
                        processed_type=processed_type,
                    )

                payment.with_context(skip_payment_edit_approval=True).write({
                    'ks_cust_notified_invoice_ids': [(4, invoice.id)],
                })

            if not payment.outstanding_account_id or payment.is_reconciled:
                payment.with_context(skip_payment_edit_approval=True).write({
                    'ks_payment_done_notified': True,
                })

    @api.model
    def _cron_send_delayed_payment_done_activities(self):
        """Send payment done activities and chatter notifications 1 minute after memo is updated in in_process state."""
        cutoff = fields.Datetime.now() - timedelta(minutes=1)

        unmarked_outbound = self.search([
            ('payment_type', '=', 'outbound'),
            ('state', 'in', ('in_process', 'paid')),
            ('ks_payment_done_notified', '=', False),
            ('ks_memo_updated_datetime', '=', False),
            ('memo', '!=', False),
        ])
        for p in unmarked_outbound:
            default_memo = ''
            po = p.ks_purchase_order_id or (p.payment_approval_request_id and p.payment_approval_request_id.purchase_order_id)
            if po:
                default_memo = (_('Payment for purchase order %s') % (po.name or '')).strip()
            current_memo = (p.memo or '').strip()
            if current_memo and current_memo != default_memo:
                p.write({
                    'ks_memo_updated': True,
                    'ks_memo_updated_datetime': p.write_date or fields.Datetime.now(),
                })

        outbound_payments = self.search([
            ('payment_type', '=', 'outbound'),
            ('state', 'in', ('in_process', 'paid')),
            ('ks_payment_done_notified', '=', False),
            ('ks_memo_updated_datetime', '!=', False),
            ('ks_memo_updated_datetime', '<=', cutoff),
        ])
        for payment in outbound_payments:
            try:
                payment._create_payment_done_activities()
            except Exception as e:
                _logger.warning("Error running delayed payment done activities for payment %s: %s", payment.id, e)

        inbound_payments = self.search([
            ('payment_type', '=', 'inbound'),
            ('state', 'in', ('in_process', 'paid')),
            ('ks_payment_done_notified', '=', False),
            ('ks_memo_updated', '=', True),
            ('ks_memo_updated_datetime', '!=', False),
            ('ks_memo_updated_datetime', '<=', cutoff),
        ])
        for payment in inbound_payments:
            try:
                payment._create_customer_payment_done_activities()
            except Exception as e:
                _logger.warning("Error running delayed customer payment done activities for payment %s: %s", payment.id, e)


class AccountMove(models.Model):
    _inherit = 'account.move'

    partner_bank_id = fields.Many2one(
        check_company=False,
    )

    def write(self, vals):
        res = super().write(vals)
        if 'matched_payment_ids' in vals:
            payments = self.sudo().mapped('matched_payment_ids').filtered(
                lambda p: p.payment_type == 'inbound' and p.ks_payment_done_notified
            )
            if payments:
                payments.sudo().with_context(skip_payment_edit_approval=True).write({'ks_payment_done_notified': False})
        return res

    @api.depends('bank_partner_id')
    def _compute_partner_bank_id(self):
        for move in self:
            if not move.is_inbound() and move.bank_partner_id:
                allowed = _get_allowed_partner_bank_company_ids(move.bank_partner_id, move.company_id)
                bank_ids = move.bank_partner_id.bank_ids.sudo().filtered(
                    lambda bank: bank.allow_out_payment and bank.company_id.id in allowed
                )
                move.partner_bank_id = bank_ids[:1]._origin
            else:
                super(AccountMove, move)._compute_partner_bank_id()

    @api.constrains('partner_bank_id', 'company_id', 'partner_id')
    def _check_partner_bank_company_ids(self):
        for move in self:
            bank = move.partner_bank_id
            if not bank or not move.company_id:
                continue
            bank_partner_companies = _get_partner_company_ids(bank.partner_id)
            move_company_tree = {move.company_id.id}
            if 'parent_ids' in move.company_id._fields:
                move_company_tree |= set(move.company_id.parent_ids.ids)

            if bank_partner_companies:
                if bank_partner_companies & move_company_tree:
                    continue
            elif not bank.company_id or bank.company_id.id in move_company_tree:
                continue

            if (
                move.partner_id
                and bank.partner_id.commercial_partner_id == move.partner_id.commercial_partner_id
                and (_get_partner_company_ids(move.partner_id) & move_company_tree)
            ):
                continue
            raise ValidationError(_(
                'Incompatible companies on records:\n'
                '- "%(move)s" belongs to company "%(move_company)s" and "Recipient Bank" '
                '(%(bank)s) belongs to another company.',
                move=move.display_name,
                move_company=move.company_id.display_name,
                bank=bank.display_name,
            ))


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    def _get_batch_available_partner_banks(self, batch_result, journal):
        payment_values = batch_result['payment_values']
        if payment_values['payment_type'] == 'inbound':
            return journal.bank_account_id
        company = min(batch_result['lines'].company_id, key=lambda c: len(c.sudo().parent_ids))
        partner = batch_result['lines'].partner_id
        allowed = _get_allowed_partner_bank_company_ids(partner, company)
        return partner.bank_ids.sudo().filtered(
            lambda x: x.allow_out_payment and x.company_id.id in allowed
        )._origin


class AccountPartialReconcile(models.Model):
    _inherit = 'account.partial.reconcile'

    @api.model_create_multi
    def create(self, vals_list):
        partials = super().create(vals_list)
        payments = (
            partials.debit_move_id.move_id.origin_payment_id
            | partials.credit_move_id.move_id.origin_payment_id
        ).sudo().filtered(lambda p: p.payment_type == 'inbound' and p.ks_payment_done_notified)
        if payments:
            payments.sudo().with_context(skip_payment_edit_approval=True).write({'ks_payment_done_notified': False})
        return partials
