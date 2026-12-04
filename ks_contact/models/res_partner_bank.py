# -*- coding: utf-8 -*-
import ast
import logging

from lxml import etree

from odoo import api, fields, models, _

_logger = logging.getLogger(__name__)

BANK_VERIFICATION_SUMMARY = "Bank Account Details"
BANK_VERIFICATION_NOTE = "VERIFY bank account number and IFSC with document attached"


class ResPartnerBank(models.Model):
    _inherit = 'res.partner.bank'

    def _get_global_banking_approvers(self):
        """Return active internal approvers from Global Banking Approval Configuration."""
        self.ensure_one()
        if 'banking.approval.config' not in self.env:
            return self.env['res.users']
        Config = self.env['banking.approval.config'].sudo()
        config = Config.search([('active', '=', True), ('company_ids', '=', False)], limit=1)
        if not config:
            config = Config.get_config(company_id=self.company_id or self.env.company)
        if not config:
            return self.env['res.users']
        return config.get_all_approvers().filtered(lambda u: u.active and not u.share)

    def _schedule_bank_verification_activities(self):
        """Schedule To-Do verification activities on res.partner.bank for Global Banking Approval users."""
        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        today = fields.Date.context_today(self)
        for bank in self:
            if not bank.partner_id:
                continue
            approvers = bank._get_global_banking_approvers()
            if not approvers:
                continue
            bank_sudo = bank.sudo()
            for user in approvers:
                existing = bank_sudo.activity_ids.filtered(
                    lambda a, u=user: a.user_id == u
                    and a.summary == BANK_VERIFICATION_SUMMARY
                    and (not todo_type or a.activity_type_id == todo_type)
                )
                if not existing:
                    bank_sudo.activity_schedule(
                        act_type_xmlid='mail.mail_activity_data_todo',
                        summary=BANK_VERIFICATION_SUMMARY,
                        note=BANK_VERIFICATION_NOTE,
                        user_id=user.id,
                        date_deadline=today,
                    )

    def _complete_bank_verification_activities(self):
        """Close pending verification To-Do activities once a bank account is marked Trusted."""
        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        for bank in self:
            activities = self.env['mail.activity'].sudo().search([
                ('res_model', '=', 'res.partner.bank'),
                ('res_id', '=', bank.id),
                ('summary', '=', BANK_VERIFICATION_SUMMARY),
            ])
            if todo_type:
                activities = activities.filtered(lambda a: a.activity_type_id == todo_type)
            if not activities:
                continue
            my_acts = activities.filtered(lambda a: a.user_id == self.env.user)
            other_acts = activities - my_acts
            for act in my_acts:
                act.action_feedback(feedback=_('Bank account verified and marked Trusted.'))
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

    @api.model_create_multi
    def create(self, vals_list):
        accounts = super().create(vals_list)
        if not self.env.context.get('install_mode') and not self.env.context.get('skip_bank_verification_activity'):
            to_notify = accounts.filtered(lambda a: not a.allow_out_payment and a.partner_id)
            if to_notify:
                to_notify._schedule_bank_verification_activities()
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
            forced_vals = dict(vals, allow_out_payment=False)
            # Use sudo() because account.res_partner.bank.write() blocks writing
            # allow_out_payment=False without group_validate_bank_account.
            res = super(ResPartnerBank, changed_records.sudo()).write(forced_vals)
            changed_records._schedule_bank_verification_activities()

        if unchanged_records:
            res = super(ResPartnerBank, unchanged_records).write(vals)
            if vals.get('allow_out_payment') is True:
                unchanged_records._complete_bank_verification_activities()

        return res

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
