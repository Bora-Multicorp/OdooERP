# -*- coding: utf-8 -*-
import ast
import logging

from lxml import etree

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

BANK_VERIFICATION_SUMMARY = "Bank Account Details"
BANK_VERIFICATION_NOTE = "VERIFY bank account number and IFSC with document attached"
BANK_TRUST_APPROVAL_SUMMARY = "Bank Account Trust Approval"
BANK_TRUST_APPROVAL_NOTE = "Verify bank account number and IFSC with attached document and click Approve to mark Trusted."


class ResPartnerBank(models.Model):
    _inherit = 'res.partner.bank'

    ks_trust_state = fields.Selection([
        ('draft', 'Untrusted'),
        ('pending', 'Pending Approval'),
        ('approved', 'Trusted'),
        ('rejected', 'Rejected'),
    ], string='Trust Approval Status', default='draft', copy=False, tracking=True)

    ks_trust_requested_by = fields.Many2one(
        'res.users', string='Trust Requested By', readonly=True, copy=False,
    )
    ks_trust_requested_date = fields.Datetime(
        string='Trust Requested On', readonly=True, copy=False,
    )
    ks_trust_approved_by = fields.Many2one(
        'res.users', string='Trust Approved By', readonly=True, copy=False, tracking=True,
    )
    ks_trust_approved_date = fields.Datetime(
        string='Trust Approved On', readonly=True, copy=False,
    )
    ks_can_approve_trust = fields.Boolean(
        string='Can Approve Trust',
        compute='_compute_ks_can_approve_trust',
    )

    @api.depends('ks_trust_state', 'company_id')
    @api.depends_context('uid')
    def _compute_ks_can_approve_trust(self):
        current_user = self.env.user
        for bank in self:
            if bank.ks_trust_state != 'pending':
                bank.ks_can_approve_trust = False
                continue
            approvers = bank._get_global_banking_level2_approvers()
            if approvers:
                bank.ks_can_approve_trust = current_user in approvers
            else:
                bank.ks_can_approve_trust = bank._user_can_trust()

    def _get_global_banking_config(self):
        """Return matching active Global Banking Approval Configuration, if available."""
        self.ensure_one()
        if 'banking.approval.config' not in self.env:
            return None
        Config = self.env['banking.approval.config'].sudo()
        config = Config.search([('active', '=', True), ('company_ids', '=', False)], limit=1)
        if not config:
            config = Config.get_config(company_id=self.company_id or self.env.company)
        return config

    def _get_global_banking_approvers(self):
        """Return active internal approvers from Global Banking Approval Configuration."""
        config = self._get_global_banking_config()
        if not config:
            return self.env['res.users']
        return config.get_all_approvers().filtered(lambda u: u.active and not u.share)

    def _get_global_banking_level2_approvers(self):
        """Return active internal Level 2 approvers from Global Banking Approval Configuration."""
        config = self._get_global_banking_config()
        if not config:
            return self.env['res.users']
        return config.get_approvers_for_request('confirm', level=2).filtered(
            lambda u: u.active and not u.share
        )

    def _is_company_own_bank_account(self):
        """Return True when this bank account belongs to one of the DB's own companies/journals."""
        self.ensure_one()
        if self.journal_id:
            return True
        if self.partner_id and self.partner_id.id in self.env['res.company'].sudo()._get_company_partner_ids():
            return True
        return False

    def _schedule_bank_todo_activities(self, summary, note, level2_only=False):
        """Schedule To-Do activities on res.partner.bank for Global Banking Approval users."""
        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        today = fields.Date.context_today(self)
        for bank in self:
            if not bank.partner_id:
                continue
            approvers = (
                bank._get_global_banking_level2_approvers()
                if level2_only
                else bank._get_global_banking_approvers()
            )
            if not approvers:
                continue
            bank_sudo = bank.sudo()
            for user in approvers:
                existing = bank_sudo.activity_ids.filtered(
                    lambda a, u=user: a.user_id == u
                    and a.summary == summary
                    and (not todo_type or a.activity_type_id == todo_type)
                )
                if not existing:
                    bank_sudo.activity_schedule(
                        act_type_xmlid='mail.mail_activity_data_todo',
                        summary=summary,
                        note=note,
                        user_id=user.id,
                        date_deadline=today,
                    )

    def _schedule_bank_verification_activities(self):
        """Schedule initial bank verification To-Do activities on res.partner.bank."""
        self._schedule_bank_todo_activities(BANK_VERIFICATION_SUMMARY, BANK_VERIFICATION_NOTE)

    def _schedule_bank_trust_approval_activities(self):
        """Schedule Trust Approval To-Do activities and notifications on res.partner.bank for Level 2 approvers."""
        self._schedule_bank_todo_activities(
            BANK_TRUST_APPROVAL_SUMMARY, BANK_TRUST_APPROVAL_NOTE, level2_only=True
        )
        for bank in self:
            approvers = bank._get_global_banking_level2_approvers()
            for user in approvers:
                self.env['bus.bus']._sendone(
                    user.partner_id,
                    'simple_notification',
                    {
                        'type': 'info',
                        'title': _('Bank Account Trust Approval: %s') % (bank.acc_number or ''),
                        'message': _('Requested by %s for %s.') % (
                            self.env.user.name, bank.partner_id.display_name or ''
                        ),
                        'sticky': False,
                    },
                )

    def _complete_bank_verification_activities(self):
        """Close pending verification and trust-approval To-Do activities once Trusted."""
        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        summaries = [BANK_VERIFICATION_SUMMARY, BANK_TRUST_APPROVAL_SUMMARY]
        for bank in self:
            activities = self.env['mail.activity'].sudo().search([
                ('res_model', '=', 'res.partner.bank'),
                ('res_id', '=', bank.id),
                ('summary', 'in', summaries),
            ])
            if todo_type:
                activities = activities.filtered(lambda a: a.activity_type_id == todo_type)
            if not activities:
                continue
            my_acts = activities.filtered(lambda a: a.user_id == self.env.user)
            other_acts = activities - my_acts
            for act in my_acts:
                act.action_feedback(feedback=_('Bank account approved and marked Trusted.'))
            if other_acts:
                other_acts.unlink()

    @api.onchange('acc_number', 'bank_id')
    def _onchange_reset_allow_out_payment(self):
        for bank in self:
            if bank._origin and (
                (bank.acc_number or '') != (bank._origin.acc_number or '')
                or bank.bank_id != bank._origin.bank_id
            ):
                bank.allow_out_payment = False
                bank.ks_trust_state = 'draft'

    @api.model_create_multi
    def create(self, vals_list):
        bypass_approval = bool(
            self.env.context.get('install_mode')
            or self.env.context.get('ks_approve_bank_trust')
        )
        requested_trust_flags = []
        clean_vals_list = []
        for vals in vals_list:
            vals_copy = dict(vals)
            want_trust = bool(vals_copy.get('allow_out_payment'))
            partner_id = vals_copy.get('partner_id')
            is_company_bank = bool(
                partner_id and partner_id in self.env['res.company'].sudo()._get_company_partner_ids()
            )
            if want_trust and not bypass_approval and not is_company_bank:
                vals_copy['allow_out_payment'] = False
                vals_copy['ks_trust_state'] = 'pending'
                vals_copy['ks_trust_requested_by'] = self.env.user.id
                vals_copy['ks_trust_requested_date'] = fields.Datetime.now()
                requested_trust_flags.append(True)
            else:
                if want_trust:
                    vals_copy.setdefault('ks_trust_state', 'approved')
                else:
                    vals_copy.setdefault('ks_trust_state', 'draft')
                requested_trust_flags.append(False)
            clean_vals_list.append(vals_copy)

        accounts = super().create(clean_vals_list)
        if not self.env.context.get('install_mode') and not self.env.context.get('skip_bank_verification_activity'):
            for account, requested_trust in zip(accounts, requested_trust_flags):
                if not account.partner_id:
                    continue
                if requested_trust:
                    account._schedule_bank_trust_approval_activities()
                    account.sudo().message_post(
                        body=_('Trust approval requested by <b>%s</b>.') % self.env.user.name,
                        subtype_xmlid='mail.mt_note',
                    )
                elif not account.allow_out_payment:
                    account._schedule_bank_verification_activities()
        return accounts

    def write(self, vals):
        changed_records = self.browse()
        if 'acc_number' in vals or 'bank_id' in vals:
            for rec in self:
                acc_changed = (
                    'acc_number' in vals
                    and (vals['acc_number'] or '') != (rec.acc_number or '')
                )
                bank_changed = (
                    'bank_id' in vals
                    and (vals['bank_id'] or False) != (rec.bank_id.id or False)
                )
                if acc_changed or bank_changed:
                    changed_records |= rec

        unchanged_records = self - changed_records

        res = True
        if changed_records:
            changed_records.check_access('write')
            forced_vals = dict(vals, allow_out_payment=False, ks_trust_state='draft',
                               ks_trust_approved_by=False, ks_trust_approved_date=False)
            res = super(ResPartnerBank, changed_records.sudo()).write(forced_vals)
            stale_trust_acts = self.env['mail.activity'].sudo().search([
                ('res_model', '=', 'res.partner.bank'),
                ('res_id', 'in', changed_records.ids),
                ('summary', '=', BANK_TRUST_APPROVAL_SUMMARY),
            ])
            if stale_trust_acts:
                stale_trust_acts.unlink()
            changed_records._schedule_bank_verification_activities()

        if unchanged_records:
            bypass_approval = bool(
                self.env.context.get('install_mode')
                or self.env.context.get('ks_approve_bank_trust')
            )
            if vals.get('allow_out_payment') is True and not bypass_approval:
                company_banks = unchanged_records.filtered(lambda b: b._is_company_own_bank_account())
                vendor_banks = unchanged_records - company_banks

                if company_banks:
                    company_vals = dict(vals, ks_trust_state='approved')
                    res = super(ResPartnerBank, company_banks).write(company_vals)

                if vendor_banks:
                    vendor_banks.check_access('write')
                    pending_vals = dict(vals)
                    pending_vals.pop('allow_out_payment', None)
                    pending_vals.update({
                        'allow_out_payment': False,
                        'ks_trust_state': 'pending',
                        'ks_trust_requested_by': self.env.user.id,
                        'ks_trust_requested_date': fields.Datetime.now(),
                    })
                    res = super(ResPartnerBank, vendor_banks.sudo()).write(pending_vals)
                    vendor_banks._schedule_bank_trust_approval_activities()
                    for bank in vendor_banks:
                        bank.sudo().message_post(
                            body=_('Trust approval requested by <b>%s</b>. Waiting for Level 2 Global Banking Approval.') % self.env.user.name,
                            subtype_xmlid='mail.mt_note',
                        )
            else:
                write_vals = dict(vals)
                if vals.get('allow_out_payment') is False and 'ks_trust_state' not in write_vals:
                    write_vals['ks_trust_state'] = 'draft'
                    write_vals['ks_trust_approved_by'] = False
                    write_vals['ks_trust_approved_date'] = False
                elif vals.get('allow_out_payment') is True and 'ks_trust_state' not in write_vals:
                    write_vals['ks_trust_state'] = 'approved'
                res = super(ResPartnerBank, unchanged_records).write(write_vals)
                if vals.get('allow_out_payment') is True:
                    unchanged_records._complete_bank_verification_activities()

        return res

    def action_approve_bank_trust(self):
        """Approve a pending bank account trust request; any Level 2 Global Banking Approver can approve."""
        for bank in self:
            if bank.ks_trust_state != 'pending':
                raise UserError(_('Only bank accounts in Pending Approval state can be approved.'))
            approvers = bank._get_global_banking_level2_approvers()
            if approvers:
                if self.env.user not in approvers:
                    raise UserError(_('You are not an authorised Level 2 Global Banking Approver.'))
            elif not bank._user_can_trust():
                raise UserError(_('You do not have permission to approve this bank account.'))

            now = fields.Datetime.now()
            bank.with_context(ks_approve_bank_trust=True).sudo().write({
                'allow_out_payment': True,
                'ks_trust_state': 'approved',
                'ks_trust_approved_by': self.env.user.id,
                'ks_trust_approved_date': now,
            })
            bank._complete_bank_verification_activities()
            bank.sudo().message_post(
                body=_('Bank account approved and marked <b>Trusted</b> by <b>%s</b>.') % self.env.user.name,
                subtype_xmlid='mail.mt_note',
            )
        return True

    def action_reject_bank_trust(self):
        """Reject a pending bank account trust request, keeping allow_out_payment False."""
        for bank in self:
            if bank.ks_trust_state != 'pending':
                raise UserError(_('Only bank accounts in Pending Approval state can be rejected.'))
            approvers = bank._get_global_banking_level2_approvers()
            if approvers:
                if self.env.user not in approvers:
                    raise UserError(_('You are not an authorised Level 2 Global Banking Approver.'))
            elif not bank._user_can_trust():
                raise UserError(_('You do not have permission to reject this bank account.'))

            bank.with_context(ks_approve_bank_trust=True).sudo().write({
                'allow_out_payment': False,
                'ks_trust_state': 'rejected',
            })
            bank._complete_bank_verification_activities()
            bank.sudo().message_post(
                body=_('Bank account trust request <b>rejected</b> by <b>%s</b>.') % self.env.user.name,
                subtype_xmlid='mail.mt_note',
            )
        return True

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        res = super().get_view(view_id=view_id, view_type=view_type, **options)
        if view_type == 'form' and not self.env.user.has_group('base.group_system'):
            doc = etree.fromstring(res['arch'])
            updated = False
            for node in doc.xpath("//field[@name='bank_id']"):
                opts = ast.literal_eval(node.get('options') or '{}')
                opts.update({
                    'no_create': True,
                    'no_create_edit': True,
                    'no_quick_create': True,
                })
                node.set('options', repr(opts))
                updated = True
            if updated:
                res['arch'] = etree.tostring(doc, encoding='unicode')
        return res
