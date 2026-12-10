# -*- coding: utf-8 -*-
from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBankingApproval(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.acc_user_group = cls.env.ref('account.group_account_invoice')
        cls.acc_manager_group = cls.env.ref('account.group_account_manager')
        cls.pay_access_group = cls.env.ref('ks_payment_access_control.group_ks_payment_access')

        base_groups = [(4, cls.acc_user_group.id), (4, cls.pay_access_group.id)]

        cls.requester = cls.env['res.users'].create({
            'name': 'Banking Requester',
            'login': 'banking_req_user',
            'email': 'banking_req@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': base_groups,
        })
        cls.lvl1_user1 = cls.env['res.users'].create({
            'name': 'Level 1 User 1',
            'login': 'banking_lvl1_u1',
            'email': 'lvl1_u1@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': base_groups,
        })
        cls.lvl1_user2 = cls.env['res.users'].create({
            'name': 'Level 1 User 2',
            'login': 'banking_lvl1_u2',
            'email': 'lvl1_u2@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': base_groups,
        })
        cls.lvl2_user1 = cls.env['res.users'].create({
            'name': 'Level 2 User 1',
            'login': 'banking_lvl2_u1',
            'email': 'lvl2_u1@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': base_groups,
        })
        cls.lvl2_user2 = cls.env['res.users'].create({
            'name': 'Level 2 User 2',
            'login': 'banking_lvl2_u2',
            'email': 'lvl2_u2@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': base_groups,
        })

        cls.partner = cls.env['res.partner'].create({
            'name': 'Test Banking Vendor',
            'supplier_rank': 1,
            'customer_rank': 1,
        })

        cls.journal = cls.env['account.journal'].search([
            ('company_id', '=', cls.company.id),
            ('type', 'in', ('bank', 'cash')),
        ], limit=1)
        if not cls.journal:
            cls.journal = cls.env['account.journal'].create({
                'name': 'Test Bank',
                'type': 'bank',
                'code': 'TBNK',
                'company_id': cls.company.id,
            })

        # Deactivate any pre-existing active configs so test config takes effect cleanly
        cls.env['banking.approval.config'].search([('active', '=', True)]).write({'active': False})
        cls.config = cls.env['banking.approval.config'].create({
            'name': 'Test Two-Level Banking Config',
            'ks_approval_mode': 'two_way',
            'ks_approver_1_ids': [(6, 0, [cls.lvl1_user1.id, cls.lvl1_user2.id])],
            'ks_approver_2_ids': [(6, 0, [cls.lvl2_user1.id, cls.lvl2_user2.id])],
            'ks_cancel_approver_1_ids': [(6, 0, [cls.lvl1_user1.id, cls.lvl1_user2.id])],
            'ks_cancel_approver_2_ids': [(6, 0, [cls.lvl2_user1.id, cls.lvl2_user2.id])],
            'ks_edit_approver_1_ids': [(6, 0, [cls.lvl1_user1.id, cls.lvl1_user2.id])],
            'ks_edit_approver_2_ids': [(6, 0, [cls.lvl2_user1.id, cls.lvl2_user2.id])],
        })

    def _create_payment(self, payment_type='outbound', amount=1000.0):
        return self.env['account.payment'].with_user(self.requester).create({
            'payment_type': payment_type,
            'partner_type': 'supplier' if payment_type == 'outbound' else 'customer',
            'partner_id': self.partner.id,
            'amount': amount,
            'date': fields.Date.today(),
            'journal_id': self.journal.id,
        })

    def _open_and_submit_wizard(self, payment, action_method, lvl1_sel='specific', lvl1_user=None,
                                lvl2_sel='specific', lvl2_user=None, reason='', bypass_lvl1='false'):
        action = getattr(payment.with_user(self.requester), action_method)()
        self.assertEqual(action.get('res_model'), 'banking.payment.approval.wizard')
        wiz_vals = {
            'payment_id': payment.id,
            'request_type': action['context']['default_request_type'],
            'is_update_mode': action['context'].get('default_is_update_mode', False),
            'approver_1_selection': lvl1_sel,
            'approver_1_id': lvl1_user.id if (lvl1_sel == 'specific' and lvl1_user) else False,
            'approver_2_selection': lvl2_sel,
            'approver_2_id': lvl2_user.id if (lvl2_sel == 'specific' and lvl2_user) else False,
            'reason': reason,
        }
        if bypass_lvl1 is not None:
            wiz_vals['bypass_approver_1'] = bypass_lvl1
        wiz = self.env['banking.payment.approval.wizard'].with_user(self.requester).with_context(
            **action['context']
        ).create(wiz_vals)
        wiz.action_submit()

    def test_01_config_two_way_requires_level2_for_edit_and_cancel(self):
        with self.assertRaises(ValidationError):
            self.env['banking.approval.config'].create({
                'name': 'Missing Edit L2',
                'active': False,
                'ks_approval_mode': 'two_way',
                'ks_approver_1_ids': [(6, 0, [self.lvl1_user1.id])],
                'ks_approver_2_ids': [(6, 0, [self.lvl2_user1.id])],
                'ks_cancel_approver_1_ids': [(6, 0, [self.lvl1_user1.id])],
                'ks_cancel_approver_2_ids': [(6, 0, [self.lvl2_user1.id])],
                'ks_edit_approver_1_ids': [(6, 0, [self.lvl1_user1.id])],
                'ks_edit_approver_2_ids': [(6, 0, [])],
            })

    def test_02_inbound_payment_bypasses_banking_approval(self):
        inbound = self._create_payment(payment_type='inbound', amount=500.0)
        inbound.with_user(self.requester).action_post()
        self.assertIn(inbound.state, ('in_process', 'paid'))

        # Inbound reset to draft & cancel work without Edit/Cancel wizard
        inbound.with_user(self.requester).action_draft()
        self.assertEqual(inbound.state, 'draft')
        inbound.with_user(self.requester).action_cancel()
        self.assertEqual(inbound.state, 'canceled')

    def test_03_confirm_two_level_specific_then_all(self):
        payment = self._create_payment(payment_type='outbound', amount=1200.0)

        # Submit: Level 1 = Specific (lvl1_user1), Level 2 = All
        self._open_and_submit_wizard(
            payment, 'action_submit_and_open_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user1,
            lvl2_sel='all',
        )
        self.assertEqual(payment.state, 'pending_approval')

        # Only lvl1_user1 gets activity and can approve
        act_users = payment.activity_ids.mapped('user_id')
        self.assertEqual(act_users, self.lvl1_user1)
        self.assertTrue(payment.with_user(self.lvl1_user1).ks_can_approve)
        self.assertFalse(payment.with_user(self.lvl1_user2).ks_can_approve)
        self.assertFalse(payment.with_user(self.lvl2_user1).ks_can_approve)

        with self.assertRaises(UserError):
            payment.with_user(self.lvl1_user2)._do_approve('Not selected')
        with self.assertRaises(UserError):
            payment.with_user(self.lvl2_user1)._do_approve('Too early')

        # Level 1 approves -> now ALL Level 2 users get notified
        payment.with_user(self.lvl1_user1)._do_approve('L1 ok')
        self.assertEqual(payment.state, 'pending_approval')
        l2_act_users = payment.activity_ids.mapped('user_id')
        self.assertEqual(l2_act_users, self.lvl2_user1 | self.lvl2_user2)
        self.assertTrue(payment.with_user(self.lvl2_user1).ks_can_approve)
        self.assertTrue(payment.with_user(self.lvl2_user2).ks_can_approve)

        # Level 2 user 2 approves -> payment posts and other L2 activity is cancelled
        payment.with_user(self.lvl2_user2)._do_approve('L2 ok')
        self.assertIn(payment.state, ('in_process', 'paid'))
        self.assertTrue(payment.ks_payment_approved)
        remaining_approval_acts = payment.activity_ids.filtered(payment._is_approval_activity)
        self.assertFalse(remaining_approval_acts)

    def test_04_edit_approval_workflow_and_repost(self):
        payment = self._create_payment(payment_type='outbound', amount=800.0)
        # Approve and post via All L1 + Specific L2
        self._open_and_submit_wizard(
            payment, 'action_submit_and_open_wizard',
            lvl1_sel='all',
            lvl2_sel='specific', lvl2_user=self.lvl2_user1,
        )
        # Both L1 users notified
        self.assertEqual(payment.activity_ids.mapped('user_id'), self.lvl1_user1 | self.lvl1_user2)
        payment.with_user(self.lvl1_user2)._do_approve('L1 approved')
        payment.with_user(self.lvl2_user1)._do_approve('L2 approved')
        self.assertIn(payment.state, ('in_process', 'paid'))

        # Direct write on posted outbound payment is blocked
        with self.assertRaises(UserError):
            payment.with_user(self.requester).write({'amount': 900.0})

        # Direct action_draft returns Edit Approval wizard instead of resetting directly
        res = payment.with_user(self.requester).action_draft()
        self.assertEqual(res.get('res_model'), 'banking.payment.approval.wizard')
        self.assertEqual(res['context']['default_request_type'], 'edit')

        # Submit Edit request (L1 = Specific lvl1_user1, L2 = All)
        self._open_and_submit_wizard(
            payment, 'action_request_edit_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user1,
            lvl2_sel='all',
            reason='Wrong amount entered',
        )
        self.assertEqual(payment.state, 'edit_pending')

        # Reject edit -> returns to posted state
        payment.with_user(self.lvl1_user1)._do_reject('Check invoice first')
        self.assertIn(payment.state, ('in_process', 'paid'))

        # Re-request Edit and approve both levels
        self._open_and_submit_wizard(
            payment, 'action_request_edit_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user1,
            lvl2_sel='all',
            reason='Verified invoice amount',
        )
        self.assertEqual(payment.state, 'edit_pending')
        payment.with_user(self.lvl1_user1)._do_approve('L1 edit ok')
        self.assertEqual(payment.state, 'edit_pending')
        self.assertEqual(payment.activity_ids.mapped('user_id'), self.lvl2_user1 | self.lvl2_user2)

        payment.with_user(self.lvl2_user1)._do_approve('L2 edit ok')
        self.assertEqual(payment.state, 'draft')
        self.assertTrue(payment.ks_edit_approved)
        self.assertFalse(payment.ks_payment_approved)

        # Requester edits amount and submits again for posting approval
        payment.with_user(self.requester).write({'amount': 950.0})
        self._open_and_submit_wizard(
            payment, 'action_submit_and_open_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user1,
            lvl2_sel='specific', lvl2_user=self.lvl2_user2,
        )
        payment.with_user(self.lvl1_user1)._do_approve('Re-post L1 ok')
        payment.with_user(self.lvl2_user2)._do_approve('Re-post L2 ok')
        self.assertIn(payment.state, ('in_process', 'paid'))
        self.assertEqual(payment.amount, 950.0)
        self.assertFalse(payment.ks_edit_approved)

    def test_05_cancel_approval_workflow_and_single_mode(self):
        payment = self._create_payment(payment_type='outbound', amount=300.0)
        # Switch to single level mode
        self.config.write({'ks_approval_mode': 'single'})

        self._open_and_submit_wizard(
            payment, 'action_submit_and_open_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user1,
        )
        payment.with_user(self.lvl1_user1)._do_approve('Single level post')
        self.assertIn(payment.state, ('in_process', 'paid'))

        # Direct action_cancel opens Cancel Approval wizard
        res = payment.with_user(self.requester).action_cancel()
        self.assertEqual(res.get('res_model'), 'banking.payment.approval.wizard')
        self.assertEqual(res['context']['default_request_type'], 'cancel')

        # Request Cancel (All Level 1)
        self._open_and_submit_wizard(
            payment, 'action_request_cancel_wizard',
            lvl1_sel='all',
            reason='Duplicate payment entry',
        )
        self.assertEqual(payment.state, 'cancel_pending')
        self.assertEqual(payment.activity_ids.mapped('user_id'), self.lvl1_user1 | self.lvl1_user2)

        # Withdraw request restores posted state
        payment.with_user(self.requester).action_withdraw_approval_request()
        self.assertIn(payment.state, ('in_process', 'paid'))

        # Request Cancel again and reject -> restores posted state
        self._open_and_submit_wizard(
            payment, 'action_request_cancel_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user2,
            reason='Cancel duplicate',
        )
        payment.with_user(self.lvl1_user2)._do_reject('Not a duplicate')
        self.assertIn(payment.state, ('in_process', 'paid'))

        # Request Cancel again and approve -> payment is canceled
        self._open_and_submit_wizard(
            payment, 'action_request_cancel_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user2,
            reason='Confirmed duplicate',
        )
        payment.with_user(self.lvl1_user2)._do_approve('Cancel approved')
        self.assertEqual(payment.state, 'canceled')
        if payment.move_id:
            self.assertEqual(payment.move_id.state, 'cancel')

    def test_06_bypass_level1_default_true_and_false(self):
        self.config.write({'ks_approval_mode': 'two_way'})
        payment = self._create_payment(payment_type='outbound', amount=1500.0)

        action = payment.with_user(self.requester).action_submit_and_open_wizard()
        wiz_model = self.env['banking.payment.approval.wizard'].with_user(self.requester).with_context(
            **action['context']
        )
        defaults = wiz_model.default_get(['payment_id', 'request_type', 'bypass_approver_1'])
        self.assertEqual(defaults.get('bypass_approver_1'), 'true')

        # Submit with default bypass_approver_1='true' (no Level 1 approver selected)
        self._open_and_submit_wizard(
            payment, 'action_submit_and_open_wizard',
            lvl1_sel='specific', lvl1_user=None,
            lvl2_sel='specific', lvl2_user=self.lvl2_user1,
            bypass_lvl1=None,
        )
        self.assertEqual(payment.state, 'pending_approval')
        self.assertFalse(payment.ks_has_lvl1_approval)
        self.assertTrue(payment.ks_is_two_level_approval)
        self.assertEqual(payment.activity_ids.mapped('user_id'), self.lvl2_user1)
        self.assertFalse(payment.with_user(self.lvl1_user1).ks_can_approve)
        self.assertTrue(payment.with_user(self.lvl2_user1).ks_can_approve)

        # Level 2 approves directly without Level 1
        payment.with_user(self.lvl2_user1)._do_approve('Direct L2 ok')
        self.assertIn(payment.state, ('in_process', 'paid'))
        self.assertTrue(payment.ks_payment_approved)

        # Submit a new payment with bypass_approver_1='false': goes L1 -> L2 -> posted
        payment2 = self._create_payment(payment_type='outbound', amount=2000.0)
        self._open_and_submit_wizard(
            payment2, 'action_submit_and_open_wizard',
            lvl1_sel='specific', lvl1_user=self.lvl1_user1,
            lvl2_sel='specific', lvl2_user=self.lvl2_user2,
            bypass_lvl1='false',
        )
        self.assertTrue(payment2.ks_has_lvl1_approval)
        self.assertEqual(payment2.activity_ids.mapped('user_id'), self.lvl1_user1)
        self.assertTrue(payment2.with_user(self.lvl1_user1).ks_can_approve)
        self.assertFalse(payment2.with_user(self.lvl2_user2).ks_can_approve)

        payment2.with_user(self.lvl1_user1)._do_approve('L1 ok')
        self.assertEqual(payment2.state, 'pending_approval')
        self.assertEqual(payment2.activity_ids.mapped('user_id'), self.lvl2_user2)
        self.assertTrue(payment2.with_user(self.lvl2_user2).ks_can_approve)

        payment2.with_user(self.lvl2_user2)._do_approve('L2 ok')
        self.assertIn(payment2.state, ('in_process', 'paid'))
        self.assertTrue(payment2.ks_payment_approved)
