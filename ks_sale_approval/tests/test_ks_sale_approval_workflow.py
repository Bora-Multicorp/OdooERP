# -*- coding: utf-8 -*-
from odoo.tests.common import TransactionCase
from odoo.exceptions import UserError
from .common import KsSaleApprovalCommon


class TestKsSaleApprovalWorkflow(KsSaleApprovalCommon):
    """Test cases for Sale Approval Workflow"""

    def test_01_normal_user_confirmation_goes_to_approval_pending_single(self):
        """Test: Normal user confirmation goes to approval_pending in single mode"""
        order = self._create_sale_order(user=self.normal_user)
        
        # Set company config to single approval
        self.company.ks_sale_approval_config_id = self.approval_config_single.id
        
        # Normal user tries to confirm
        order.with_user(self.normal_user).action_confirm()
        
        self.assertEqual(order.state, 'approval_pending', "Order should be in approval_pending state")
        self.assertFalse(order.ks_confirm_pm1_approved, "PM1 should not be approved yet")

    def test_02_pm1_approval_confirms_order_single_mode(self):
        """Test: PM1 approval confirms order in single approval mode"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_single.id
        
        # Normal user confirms -> goes to approval_pending
        order.with_user(self.normal_user).action_confirm()
        
        # Create approval request wizard to select approvers
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        wizard.action_confirm_request()
        
        # PM1 approves
        order.with_user(self.pm1_user_1).ks_action_approve_confirmation()
        
        self.assertEqual(order.state, 'sale', "Order should be confirmed after PM1 approval in single mode")
        self.assertTrue(order.ks_confirm_pm1_approved, "PM1 should be marked as approved")

    def test_03_dual_approval_requires_both_pms(self):
        """Test: Dual approval requires both PM1 and PM2 to approve"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_dual.id
        
        # Normal user confirms -> goes to approval_pending
        order.with_user(self.normal_user).action_confirm()
        
        # Create approval request wizard to select approvers
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
            'ks_approver2_user': self.pm2_user_1.id,
        })
        wizard.action_confirm_request()
        
        # PM1 approves
        order.with_user(self.pm1_user_1).ks_action_approve_confirmation()
        self.assertEqual(order.state, 'approval_pending', "Order should still be pending after PM1 approval")
        
        # PM2 approves
        order.with_user(self.pm2_user_1).ks_action_approve_confirmation()
        self.assertEqual(order.state, 'sale', "Order should be confirmed after both PMs approve")

    def test_04_pm2_cannot_approve_before_pm1(self):
        """Test: PM2 cannot approve before PM1 in dual mode"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_dual.id
        
        order.with_user(self.normal_user).action_confirm()
        
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
            'ks_approver2_user': self.pm2_user_1.id,
        })
        wizard.action_confirm_request()
        
        # PM2 tries to approve before PM1
        order.with_user(self.pm2_user_1).ks_action_approve_confirmation()
        
        # PM2 should not be able to approve
        self.assertFalse(order.ks_confirm_pm2_approved, "PM2 should not be approved before PM1")
        self.assertEqual(order.state, 'approval_pending', "Order should still be pending")

    def test_05_cancel_request_workflow(self):
        """Test: Cancel request workflow"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_single.id
        
        # First confirm the order
        order.with_user(self.normal_user).action_confirm()
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        wizard.action_confirm_request()
        order.with_user(self.pm1_user_1).ks_action_approve_confirmation()
        
        # Now request cancel
        cancel_wizard = self.env['ks.sale.cancel.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        cancel_wizard.action_confirm_request()
        
        self.assertEqual(order.state, 'cancel_pending', "Order should be in cancel_pending state")

    def test_06_edit_request_workflow(self):
        """Test: Edit request workflow"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_single.id
        
        # First confirm the order
        order.with_user(self.normal_user).action_confirm()
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        wizard.action_confirm_request()
        order.with_user(self.pm1_user_1).ks_action_approve_confirmation()
        
        # Now request edit
        edit_wizard = self.env['ks.sale.edit.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        edit_wizard.action_confirm_request()
        
        self.assertEqual(order.state, 'edit_pending', "Order should be in edit_pending state")

    def test_07_reject_confirmation_with_reason(self):
        """Test: PM can reject confirmation with reason"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_single.id
        
        order.with_user(self.normal_user).action_confirm()
        
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        wizard.action_confirm_request()
        
        # PM1 rejects
        reject_wizard = self.env['ks.sale.reject.reason.wizard'].with_user(self.pm1_user_1).create({
            'sale_order_id': order.id,
            'rejection_reason': 'Insufficient information',
        })
        reject_wizard.action_reject()
        
        self.assertEqual(order.state, 'draft', "Order should return to draft after rejection")

    def test_08_multi_user_selection_in_wizard(self):
        """Test: User can select from multiple PM users in wizard"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_single.id
        
        order.with_user(self.normal_user).action_confirm()
        
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
        })
        
        # Check that multiple users are available
        self.assertGreaterEqual(len(wizard.ks_approver1_user_ids), 2, "Should have multiple PM1 users available")
        self.assertIn(self.pm1_user_1, wizard.ks_approver1_user_ids)
        self.assertIn(self.pm1_user_2, wizard.ks_approver1_user_ids)

    def test_09_approver_selection_excludes_overlap(self):
        """Test: Selecting approver1 removes them from approver2 options"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_dual.id
        
        order.with_user(self.normal_user).action_confirm()
        
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        
        # After selecting PM1 user, they should not be available for PM2
        self.assertNotIn(self.pm1_user_1, wizard.ks_approver2_filtered_ids, 
                        "Selected PM1 user should not be available for PM2")

    def test_10_single_approval_hides_pm2_fields(self):
        """Test: Single approval mode hides PM2 fields"""
        order = self._create_sale_order(user=self.normal_user)
        self.company.ks_sale_approval_config_id = self.approval_config_single.id
        
        order.with_user(self.normal_user).action_confirm()
        
        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'sale_order_id': order.id,
        })
        
        self.assertFalse(wizard.ks_show_approver2, "PM2 should be hidden in single approval mode")

    def test_11_approval_confirmation_creates_delivery_order(self):
        """Test: Approval confirmation unlocks SO before _action_confirm so delivery order is created"""
        consu_product = self.env['product.product'].create({
            'name': 'Storable Delivery Product',
            'type': 'consu',
            'is_storable': True,
            'sale_ok': True,
            'list_price': 100.0,
        })
        order = self.env['sale.order'].with_user(self.normal_user).with_company(self.company).create({
            'partner_id': self.customer.id,
            'company_id': self.company.id,
            'order_line': [(0, 0, {
                'product_id': consu_product.id,
                'product_uom_qty': 2.0,
                'price_unit': 100.0,
            })],
        })

        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'ks_sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        wizard.action_confirm_request()

        self.assertEqual(order.state, 'approval_pending')
        self.assertFalse(order.locked, "Order should not be locked while approval_pending")

        reason_wizard = self.env['ks.sale.approval.reason.wizard'].with_user(self.pm1_user_1).create({
            'ks_sale_order_id': order.id,
            'ks_action_type': 'approve_confirm',
            'ks_reason': 'ok',
        })
        reason_wizard.action_submit()

        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.locked, "Order should remain unlocked after confirmation")
        self.assertTrue(order.picking_ids, "Delivery order should be created after approval confirmation")
        self.assertEqual(len(order.picking_ids), 1)

    def test_12_prelocked_order_unlocks_on_approval_and_creates_delivery(self):
        """Test: Pre-locked order in approval_pending is unlocked on approval and creates delivery"""
        consu_product = self.env['product.product'].create({
            'name': 'Storable Prelocked Product',
            'type': 'consu',
            'is_storable': True,
            'sale_ok': True,
            'list_price': 100.0,
        })
        order = self.env['sale.order'].with_user(self.normal_user).with_company(self.company).create({
            'partner_id': self.customer.id,
            'company_id': self.company.id,
            'order_line': [(0, 0, {
                'product_id': consu_product.id,
                'product_uom_qty': 2.0,
                'price_unit': 100.0,
            })],
        })

        wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'ks_sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        wizard.action_confirm_request()
        order.action_lock()
        self.assertTrue(order.locked)

        reason_wizard = self.env['ks.sale.approval.reason.wizard'].with_user(self.pm1_user_1).create({
            'ks_sale_order_id': order.id,
            'ks_action_type': 'approve_confirm',
            'ks_reason': 'ok',
        })
        reason_wizard.action_submit()

        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.locked)
        self.assertEqual(len(order.picking_ids), 1)

    def test_13_charge_buttons_visible_and_usable_after_request_edit(self):
        """Test: Cash handling & Transfer charges buttons become visible and usable after Request Edit approval."""
        order = self._create_sale_order(user=self.normal_user)
        if 'ks_can_add_charges' not in order._fields:
            return

        self.company.write({
            'ks_enable_shipping_cash_charges': True,
            'ks_cash_handling_charge_type': 'percentage',
            'ks_cash_handling_charge_value': 0.25,
            'ks_transfer_charge_amount': 150.0,
        })

        # Confirm via approval workflow
        confirm_wizard = self.env['ks.sale.approval.request.wizard'].with_user(self.normal_user).create({
            'ks_sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        confirm_wizard.action_confirm_request()
        self.env['ks.sale.approval.reason.wizard'].with_user(self.pm1_user_1).create({
            'ks_sale_order_id': order.id,
            'ks_action_type': 'approve_confirm',
            'ks_reason': 'Confirmed',
        }).action_submit()

        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.with_user(self.normal_user).ks_can_add_charges)

        # Request Edit as normal user
        edit_wizard = self.env['ks.sale.edit.approval.request.wizard'].with_user(self.normal_user).create({
            'ks_sale_order_id': order.id,
            'ks_approver1_user': self.pm1_user_1.id,
        })
        edit_wizard.action_confirm_request()
        self.env['ks.sale.reject.reason.wizard'].with_user(self.normal_user).create({
            'ks_sale_order_id': order.id,
            'ks_action_type': 'edit_request',
            'ks_reason': 'Need to add cash handling and transfer charges',
        }).action_submit()
        self.assertEqual(order.state, 'edit_pending')
        self.assertFalse(order.with_user(self.normal_user).ks_can_add_charges)

        # PM approves Edit
        self.env['ks.sale.approval.reason.wizard'].with_user(self.pm1_user_1).create({
            'ks_sale_order_id': order.id,
            'ks_action_type': 'approve_edit',
            'ks_reason': 'Approved edit',
        }).action_submit()

        order_as_requester = order.with_user(self.normal_user)
        self.assertEqual(order_as_requester.state, 'sale')
        self.assertTrue(order_as_requester.ks_edit_approved)
        self.assertTrue(order_as_requester.ks_can_add_charges)

        # Add Cash Handling via wizard
        cash_action = order_as_requester.action_add_cash_handling_charge()
        cash_wiz = self.env['ks.sale.order.charge.wizard'].with_user(self.normal_user).with_context(
            **cash_action['context']
        ).create({})
        cash_wiz.action_confirm()
        self.assertTrue(order_as_requester.has_cash_handling_charge)

        # Add Transfer Charges via wizard
        transfer_action = order_as_requester.action_add_transfer_charge()
        transfer_wiz = self.env['ks.sale.order.charge.wizard'].with_user(self.normal_user).with_context(
            **transfer_action['context']
        ).create({})
        transfer_wiz.action_confirm()
        self.assertTrue(order_as_requester.has_transfer_charge)

        # Complete Edit -> buttons hidden again
        order_as_requester.ks_action_complete_edit()
        self.assertFalse(order_as_requester.ks_edit_approved)
        self.assertFalse(order_as_requester.ks_can_add_charges)



