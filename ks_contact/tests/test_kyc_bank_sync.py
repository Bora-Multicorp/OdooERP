# -*- coding: utf-8 -*-
import ast
import base64
from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestKycBankSync(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.country_in = cls.env.ref('base.in')

        cls.acc_user_group = cls.env.ref('account.group_account_invoice')
        cls.partner_mgr_group = cls.env.ref('base.group_partner_manager')
        cls.validate_bank_group = cls.env.ref('account.group_validate_bank_account')
        cls.system_group = cls.env.ref('base.group_system')

        cls.approver1 = cls.env['res.users'].create({
            'name': 'Global Bank Approver 1',
            'login': 'gb_approver_1',
            'email': 'gb_approver_1@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.acc_user_group.id, cls.validate_bank_group.id])],
        })
        cls.approver2 = cls.env['res.users'].create({
            'name': 'Global Bank Level 2 Approver A',
            'login': 'gb_approver_2',
            'email': 'gb_approver_2@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.acc_user_group.id, cls.validate_bank_group.id])],
        })
        cls.approver2_b = cls.env['res.users'].create({
            'name': 'Global Bank Level 2 Approver B',
            'login': 'gb_approver_2b',
            'email': 'gb_approver_2b@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.acc_user_group.id, cls.validate_bank_group.id])],
        })
        cls.end_user = cls.env['res.users'].create({
            'name': 'Regular End User',
            'login': 'reg_end_user',
            'email': 'reg_end_user@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.acc_user_group.id, cls.partner_mgr_group.id])],
        })
        cls.admin_user = cls.env['res.users'].create({
            'name': 'Admin Profile User',
            'login': 'admin_profile_user',
            'email': 'admin_profile_user@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.acc_user_group.id, cls.partner_mgr_group.id, cls.system_group.id])],
        })

        if 'banking.approval.config' in cls.env:
            cls.env['banking.approval.config'].search([('active', '=', True)]).write({'active': False})
            cls.config = cls.env['banking.approval.config'].create({
                'name': 'Global Banking Approval Configuration',
                'ks_approval_mode': 'two_way',
                'ks_approver_1_ids': [(6, 0, [cls.approver1.id])],
                'ks_approver_2_ids': [(6, 0, [cls.approver2.id, cls.approver2_b.id])],
                'ks_cancel_approver_1_ids': [(6, 0, [cls.approver1.id])],
                'ks_cancel_approver_2_ids': [(6, 0, [cls.approver2.id])],
                'ks_edit_approver_1_ids': [(6, 0, [cls.approver1.id])],
                'ks_edit_approver_2_ids': [(6, 0, [cls.approver2.id])],
            })

        cls.bank_yes = cls.env['res.bank'].create({
            'name': 'YES Test Bank',
            'bic': 'TSTY0000033',
            'ifsc_code': 'TSTY0000033',
        })
        cls.bank_hdfc = cls.env['res.bank'].create({
            'name': 'HDFC Test Bank',
            'bic': 'TSTH0000039',
            'ifsc_code': 'TSTH0000039',
        })

        cls.vendor = cls.env['res.partner'].create({
            'name': 'Bora Test Vendor',
            'is_company': True,
            'is_vendor': True,
            'vendor_type': 'regular',
            'email': 'vendor_bank_sync@example.com',
            'country_id': cls.country_in.id,
        })

    def _submit_vendor_kyc_survey_with_banks(
        self, bank_rows, submit_email=None, input_email=None, as_public=False
    ):
        survey = self.env.ref('ks_contact.vendor_kyc_form_survey')
        q_email = self.env.ref('ks_contact.email_kyc_survey')
        q_bank = self.env.ref('ks_contact.matrix_bank_address_kyc_survey')
        col_name = self.env.ref('ks_contact.matrix_bank_address_kyc_survey_col1')
        col_acc = self.env.ref('ks_contact.matrix_bank_address_kyc_survey_col2')
        col_ifsc = self.env.ref('ks_contact.matrix_bank_address_kyc_survey_col3')
        col_cheque = self.env.ref('ks_contact.matrix_bank_address_kyc_survey_col5')
        rows = q_bank.matrix_row_ids.sorted('sequence')

        form_email = submit_email if submit_email is not None else self.vendor.email
        header_email = input_email if input_email is not None else form_email

        user_input = self.env['survey.user_input'].create({
            'survey_id': survey.id,
            'email': header_email,
            'state': 'in_progress',
        })
        Line = self.env['survey.user_input.line']
        Line.create({
            'user_input_id': user_input.id,
            'question_id': q_email.id,
            'survey_id': survey.id,
            'answer_type': 'char_box',
            'value_char_box': form_email,
            'skipped': False,
        })
        cheque_b64 = base64.b64encode(b'fake-cheque-bytes')
        for idx, b in enumerate(bank_rows):
            row = rows[idx]
            for col, val in ((col_name, b['bank_name']), (col_acc, b['acc']), (col_ifsc, b['ifsc'])):
                Line.create({
                    'user_input_id': user_input.id,
                    'question_id': q_bank.id,
                    'survey_id': survey.id,
                    'answer_type': 'char_box',
                    'value_char_box': val,
                    'value_text_box': val,
                    'suggested_answer_id': col.id,
                    'matrix_row_id': row.id,
                    'skipped': False,
                })
            if b.get('cheque'):
                Line.create({
                    'user_input_id': user_input.id,
                    'question_id': q_bank.id,
                    'survey_id': survey.id,
                    'answer_type': 'ans_sh_file',
                    'value_ans_sh_file': cheque_b64,
                    'value_ans_sh_file_fname': b['cheque'],
                    'suggested_answer_id': col_cheque.id,
                    'matrix_row_id': row.id,
                    'skipped': False,
                })

        if as_public:
            public_user = self.env.ref('base.public_user')
            user_input.with_user(public_user).sudo()._mark_done()
        else:
            user_input.sudo()._mark_done()
        return user_input

    def test_01_kyc_survey_populates_matching_and_not_found_ifsc(self):
        self._submit_vendor_kyc_survey_with_banks([
            {
                'bank_name': 'yes bank',
                'acc': '003326900001170',
                'ifsc': 'tSTY0000033',
                'cheque': 'yes_cheque.png',
            },
            {
                'bank_name': 'Unknown Bank',
                'acc': '999900001111',
                'ifsc': 'NOPE0009999',
                'cheque': 'unknown_cheque.png',
            },
        ])

        # Matched bank account created with allow_out_payment=False
        self.assertEqual(len(self.vendor.bank_ids), 1)
        partner_bank = self.vendor.bank_ids[0]
        self.assertEqual(partner_bank.bank_id, self.bank_yes)
        self.assertEqual(partner_bank.acc_number, '003326900001170')
        self.assertFalse(partner_bank.allow_out_payment)

        # Both cheque attachments posted in res.partner chatter log notes
        att_names = self.vendor.message_ids.mapped('attachment_ids.name')
        self.assertIn('yes_cheque.png', att_names)
        self.assertIn('unknown_cheque.png', att_names)

        if 'banking.approval.config' in self.env:
            todo_type = self.env.ref('mail.mail_activity_data_todo')
            # Activity on res.partner.bank for all global banking approvers
            bank_acts = partner_bank.activity_ids.filtered(
                lambda a: a.activity_type_id == todo_type and a.summary == 'Bank Account Details'
            )
            self.assertEqual(bank_acts.mapped('user_id'), self.approver1 | self.approver2 | self.approver2_b)
            self.assertTrue(all('VERIFY bank account number and IFSC with document attached' in (a.note or '') for a in bank_acts))

            # Activity on res.partner for not-found IFSC -> Level 2 approvers ONLY
            partner_acts = self.vendor.activity_ids.filtered(
                lambda a: a.activity_type_id == todo_type
                and a.summary == 'Bank and IFSC not found, Accounting number not added'
            )
            self.assertEqual(partner_acts.mapped('user_id'), self.approver2 | self.approver2_b)

    def test_02_trust_approval_and_edit_reset_workflow(self):
        partner_bank = self.env['res.partner.bank'].with_user(self.end_user).create({
            'partner_id': self.vendor.id,
            'bank_id': self.bank_yes.id,
            'acc_number': '123456789012',
            'allow_out_payment': False,
        })
        self.assertFalse(partner_bank.allow_out_payment)
        self.assertEqual(partner_bank.ks_trust_state, 'draft')

        # Ticking Send Money (allow_out_payment=True) sends approval request
        # while keeping allow_out_payment False until an approver approves.
        partner_bank.with_user(self.end_user).write({'allow_out_payment': True})
        self.assertFalse(partner_bank.allow_out_payment)
        self.assertEqual(partner_bank.ks_trust_state, 'pending')
        self.assertEqual(partner_bank.ks_trust_requested_by, self.end_user)

        if 'banking.approval.config' in self.env:
            trust_acts = partner_bank.activity_ids.filtered(
                lambda a: a.summary == 'Bank Account Trust Approval'
            )
            # Send Money trust approval notification goes ONLY to Level 2 approvers
            self.assertEqual(trust_acts.mapped('user_id'), self.approver2 | self.approver2_b)

            # Non-approver and Level-1-only approver cannot approve
            with self.assertRaises(UserError):
                partner_bank.with_user(self.end_user).action_approve_bank_trust()
            self.assertFalse(partner_bank.with_user(self.approver1).ks_can_approve_trust)
            with self.assertRaises(UserError):
                partner_bank.with_user(self.approver1).action_approve_bank_trust()

            # Any ONE Level 2 Global Banking Approver clicking Approve marks it Trusted
            self.assertTrue(partner_bank.with_user(self.approver2).ks_can_approve_trust)
            self.assertTrue(partner_bank.with_user(self.approver2_b).ks_can_approve_trust)
            partner_bank.with_user(self.approver2).action_approve_bank_trust()
            self.assertTrue(partner_bank.allow_out_payment)
            self.assertEqual(partner_bank.ks_trust_state, 'approved')
            self.assertEqual(partner_bank.ks_trust_approved_by, self.approver2)
            self.assertFalse(partner_bank.activity_ids.filtered(
                lambda a: a.summary in ('Bank Account Details', 'Bank Account Trust Approval')
            ))
        else:
            partner_bank.with_user(self.approver2).action_approve_bank_trust()
            self.assertTrue(partner_bank.allow_out_payment)
            self.assertEqual(partner_bank.ks_trust_state, 'approved')

        # End user edits bank_id -> resets to Untrusted (draft) + To-Do triggered
        partner_bank.with_user(self.end_user).write({'bank_id': self.bank_hdfc.id})
        self.assertFalse(partner_bank.allow_out_payment)
        self.assertEqual(partner_bank.ks_trust_state, 'draft')
        if 'banking.approval.config' in self.env:
            acts = partner_bank.activity_ids.filtered(lambda a: a.summary == 'Bank Account Details')
            self.assertEqual(acts.mapped('user_id'), self.approver1 | self.approver2 | self.approver2_b)

        # Request trust again and reject by Level 2 approver -> stays Untrusted, state rejected
        partner_bank.with_user(self.end_user).write({'allow_out_payment': True})
        self.assertEqual(partner_bank.ks_trust_state, 'pending')
        partner_bank.with_user(self.approver2_b).action_reject_bank_trust()
        self.assertFalse(partner_bank.allow_out_payment)
        self.assertEqual(partner_bank.ks_trust_state, 'rejected')

        # Re-request trust, approve by Level 2 approver, then edit acc_number -> resets to Untrusted (draft)
        partner_bank.with_user(self.end_user).write({'allow_out_payment': True})
        partner_bank.with_user(self.approver2_b).action_approve_bank_trust()
        self.assertTrue(partner_bank.allow_out_payment)
        partner_bank.with_user(self.end_user).write({'acc_number': '555666777888'})
        self.assertFalse(partner_bank.allow_out_payment)
        self.assertEqual(partner_bank.ks_trust_state, 'draft')
        if 'banking.approval.config' in self.env:
            acts = partner_bank.activity_ids.filtered(lambda a: a.summary == 'Bank Account Details')
            self.assertEqual(acts.mapped('user_id'), self.approver1 | self.approver2 | self.approver2_b)

    def test_03_bank_search_by_ifsc_and_create_restricted_to_admin(self):
        found = self.env['res.bank'].name_search('TSTH0000039')
        self.assertIn(self.bank_hdfc.id, [r[0] for r in found])

        # Non-admin cannot create res.bank via name_create or create
        with self.assertRaises(AccessError):
            self.env['res.bank'].with_user(self.end_user).name_create('TSTU0000066')
        with self.assertRaises(AccessError):
            self.env['res.bank'].with_user(self.end_user).create({'name': 'Axis Test', 'ifsc_code': 'TSTU0000066'})

        # User with Allow Adding Bank & IFSC group CAN create res.bank (even without base.group_system)
        allow_bank_group = self.env.ref('ks_contact.group_allow_add_bank_ifsc', raise_if_not_found=False)
        if allow_bank_group:
            bank_creator_user = self.env['res.users'].create({
                'name': 'Bank IFSC Creator User',
                'login': 'bank_ifsc_creator_user',
                'email': 'bank_ifsc_creator@example.com',
                'company_id': self.company.id,
                'company_ids': [(4, self.company.id)],
                'groups_id': [(6, 0, [self.acc_user_group.id, allow_bank_group.id])],
            })
            self.assertTrue(
                self.env['res.bank'].with_user(bank_creator_user).create({
                    'name': 'Allowed Group Bank',
                    'ifsc_code': 'TSTG0000077',
                }).exists()
            )
            allowed_view = self.env['res.partner.bank'].with_user(bank_creator_user).get_view(view_type='form')
            allowed_doc = etree.fromstring(allowed_view['arch'])
            allowed_bank_node = allowed_doc.xpath("//field[@name='bank_id']")[0]
            allowed_opts = ast.literal_eval(allowed_bank_node.get('options') or '{}')
            self.assertFalse(allowed_opts.get('no_create'))

        # Admin CAN create res.bank
        created = self.env['res.bank'].with_user(self.admin_user).create({
            'name': 'Axis Admin Bank',
            'ifsc_code': 'TSTU0000066',
        })
        self.assertTrue(created.exists())

        # get_view disables create on bank_id for non-admin, leaves enabled for admin
        end_view = self.env['res.partner.bank'].with_user(self.end_user).get_view(view_type='form')
        end_doc = etree.fromstring(end_view['arch'])
        end_bank_node = end_doc.xpath("//field[@name='bank_id']")[0]
        end_opts = ast.literal_eval(end_bank_node.get('options') or '{}')
        self.assertTrue(end_opts.get('no_create'))
        self.assertTrue(end_opts.get('no_create_edit'))
        self.assertTrue(end_opts.get('no_quick_create'))

        admin_view = self.env['res.partner.bank'].with_user(self.admin_user).get_view(view_type='form')
        admin_doc = etree.fromstring(admin_view['arch'])
        admin_bank_node = admin_doc.xpath("//field[@name='bank_id']")[0]
        admin_opts = ast.literal_eval(admin_bank_node.get('options') or '{}')
        self.assertFalse(admin_opts.get('no_create'))

    def test_04_resubmission_when_already_kyc_and_header_email_differs(self):
        """Re-submitting survey when is_kyc=True or logged-in email differs still links partner & bank."""
        # Existing KYC & existing trusted bank account on vendor
        existing_hdfc = self.env['res.partner.bank'].with_user(self.approver2).with_context(ks_approve_bank_trust=True).create({
            'partner_id': self.vendor.id,
            'bank_id': self.bank_hdfc.id,
            'acc_number': '50200065455965',
            'allow_out_payment': True,
        })
        self.env['res.partner.kyc.approval'].create({
            'partner_id': self.vendor.id,
            'email': self.vendor.email,
            'bank_detail': [(0, 0, {
                'bank_name': 'HDFC Test Bank',
                'account_no': '50200065455965',
                'ifsc_code': 'TSTH0000039',
            })],
        })
        self.vendor.write({'is_kyc': True})

        # Simulate logged-in admin email in survey header while vendor email is submitted in form
        user_input = self._submit_vendor_kyc_survey_with_banks(
            [{
                'bank_name': 'yes bank',
                'acc': '003326900001170',
                'ifsc': 'tSTY0000033',
                'cheque': 'rekyc_yes_cheque.png',
            }],
            submit_email=self.vendor.email,
            input_email=self.admin_user.email,
            as_public=True,
        )

        self.assertFalse(user_input.kyc_error_message)
        self.assertEqual(user_input.partner_id, self.vendor)
        new_bank = self.vendor.bank_ids.filtered(lambda b: b.acc_number == '003326900001170')
        self.assertEqual(len(new_bank), 1)
        self.assertEqual(new_bank.bank_id, self.bank_yes)
        self.assertFalse(new_bank.allow_out_payment)
        # Existing trusted bank account remains intact
        self.assertTrue(existing_hdfc.exists())
        self.assertTrue(existing_hdfc.allow_out_payment)

    def test_05_email_match_fallback_when_is_vendor_unchecked(self):
        """Survey still links contact and adds bank even if is_vendor is not ticked on res.partner."""
        plain_contact = self.env['res.partner'].create({
            'name': 'Non Vendor Flagged Contact',
            'is_company': True,
            'is_vendor': False,
            'email': 'plain_contact_bank@example.com',
            'country_id': self.country_in.id,
        })
        user_input = self._submit_vendor_kyc_survey_with_banks(
            [{
                'bank_name': 'yes bank',
                'acc': '777788889999',
                'ifsc': 'TSTY0000033',
                'cheque': 'plain_cheque.png',
            }],
            submit_email=plain_contact.email,
            as_public=True,
        )
        self.assertFalse(user_input.kyc_error_message)
        self.assertEqual(user_input.partner_id, plain_contact)
        self.assertEqual(len(plain_contact.bank_ids), 1)
        self.assertEqual(plain_contact.bank_ids.bank_id, self.bank_yes)
        self.assertEqual(plain_contact.bank_ids.acc_number, '777788889999')
