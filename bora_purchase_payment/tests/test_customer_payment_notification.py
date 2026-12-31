# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCustomerPaymentNotification(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.sales_group = cls.env.ref('sales_team.group_sale_salesman')
        cls.acc_user_group = cls.env.ref('account.group_account_invoice')
        cls.stock_user_group = cls.env.ref('stock.group_stock_user')
        cls.pay_access_group = cls.env.ref('ks_payment_access_control.group_ks_payment_access')

        user_groups = [(6, 0, [
            cls.sales_group.id,
            cls.acc_user_group.id,
            cls.stock_user_group.id,
            cls.pay_access_group.id,
        ])]

        cls.follower_inv = cls.env['res.users'].create({
            'name': 'Invoice Follower User',
            'login': 'cust_pay_inv_follower',
            'email': 'inv_follower@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': user_groups,
        })
        cls.follower_so = cls.env['res.users'].create({
            'name': 'SO Follower User',
            'login': 'cust_pay_so_follower',
            'email': 'so_follower@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': user_groups,
        })
        cls.follower_pick = cls.env['res.users'].create({
            'name': 'Delivery Follower User',
            'login': 'cust_pay_pick_follower',
            'email': 'pick_follower@test.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': user_groups,
        })

        cls.customer = cls.env['res.partner'].create({
            'name': 'Bulzer India Test',
            'email': 'customer@example.com',
            'customer_rank': 1,
        })

        cls.product = cls.env['product.product'].create({
            'name': 'Test Storable Phone',
            'type': 'consu',
            'is_storable': True,
            'list_price': 1000.0,
            'invoice_policy': 'order',
        })

        cls.bank_journal = cls.env['account.journal'].search([
            ('company_id', '=', cls.company.id),
            ('type', '=', 'bank'),
        ], limit=1)
        if not cls.bank_journal:
            cls.bank_journal = cls.env['account.journal'].create({
                'name': 'Test Customer Bank',
                'type': 'bank',
                'code': 'TCBK',
                'company_id': cls.company.id,
            })

    def _create_so_delivery_and_invoice(self):
        so = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 2.0,
                'price_unit': 1000.0,
            })],
        })
        so.action_confirm()
        picking = so.picking_ids.filtered(lambda p: p.picking_type_id.code == 'outgoing')[:1]
        invoice = so._create_invoices()
        invoice.action_post()

        invoice.message_subscribe(partner_ids=[self.follower_inv.partner_id.id])
        so.message_subscribe(partner_ids=[self.follower_so.partner_id.id])
        if picking:
            picking.message_subscribe(partner_ids=[self.follower_pick.partner_id.id])
        return so, picking, invoice

    def test_01_register_payment_then_memo_update_triggers_after_1_min(self):
        so, picking, invoice = self._create_so_delivery_and_invoice()
        self.assertTrue(picking, "Outgoing delivery transfer should exist")

        # Register payment via standard wizard (sets initial memo to invoice name/ref)
        reg = self.env['account.payment.register'].with_context(
            active_model='account.move',
            active_ids=invoice.ids,
        ).create({
            'journal_id': self.bank_journal.id,
        })
        payment = reg._create_payments()
        self.assertIn(payment.state, ('in_process', 'paid'))
        self.assertIn(invoice, payment.reconciled_invoice_ids)

        # Before memo is updated, cron must NOT notify even if 2 minutes pass
        self.env['account.payment']._cron_send_delayed_payment_done_activities()
        processed_type = payment._get_or_create_processed_activity_type()
        self.assertFalse(invoice.activity_ids.filtered(lambda a: a.activity_type_id == processed_type))
        self.assertFalse(so.activity_ids.filtered(lambda a: a.activity_type_id == processed_type))
        self.assertFalse(picking.activity_ids.filtered(lambda a: a.activity_type_id == processed_type))

        # Update memo while payment is in_process
        payment.write({'memo': 'test entry for recon'})
        self.assertTrue(payment.ks_memo_updated)
        self.assertTrue(payment.ks_memo_updated_datetime)

        # Immediately (< 1 minute): cron must NOT notify yet
        self.env['account.payment']._cron_send_delayed_payment_done_activities()
        self.assertFalse(invoice.activity_ids.filtered(lambda a: a.activity_type_id == processed_type))

        # After 1 minute: cron MUST create Processed activities & chatter notifications on all 3 records
        payment.with_context(skip_payment_edit_approval=True).write({
            'ks_memo_updated_datetime': fields.Datetime.now() - timedelta(minutes=2),
        })
        self.env['account.payment']._cron_send_delayed_payment_done_activities()

        inv_act = invoice.activity_ids.filtered(
            lambda a: a.activity_type_id == processed_type and a.user_id == self.follower_inv
        )
        so_act = so.activity_ids.filtered(
            lambda a: a.activity_type_id == processed_type and a.user_id == self.follower_so
        )
        pick_act = picking.activity_ids.filtered(
            lambda a: a.activity_type_id == processed_type and a.user_id == self.follower_pick
        )
        self.assertEqual(len(inv_act), 1)
        self.assertEqual(len(so_act), 1)
        self.assertEqual(len(pick_act), 1)
        self.assertIn('test entry for recon', inv_act.note)
        self.assertIn(invoice.name, inv_act.note)
        self.assertIn(so.name, inv_act.note)
        self.assertIn(picking.name, inv_act.note)

        # External customer should NOT receive internal memo notifications
        self.assertFalse(
            invoice.message_ids.mapped('notified_partner_ids').filtered(lambda p: p == self.customer)
        )

        # Re-running cron must NOT duplicate activities
        self.env['account.payment']._cron_send_delayed_payment_done_activities()
        self.assertEqual(
            len(invoice.activity_ids.filtered(
                lambda a: a.activity_type_id == processed_type and a.user_id == self.follower_inv
            )),
            1,
        )

    def test_02_memo_updated_before_reconciliation_still_notifies_when_reconciled(self):
        so, picking, invoice = self._create_so_delivery_and_invoice()

        payment = self.env['account.payment'].create({
            'payment_type': 'inbound',
            'partner_type': 'customer',
            'partner_id': self.customer.id,
            'amount': invoice.amount_total,
            'date': fields.Date.today(),
            'journal_id': self.bank_journal.id,
        })
        payment.action_post()
        payment.write({'memo': 'advance utr 9988'})
        payment.with_context(skip_payment_edit_approval=True).write({
            'ks_memo_updated_datetime': fields.Datetime.now() - timedelta(minutes=2),
        })

        # Cron runs before invoice is reconciled: must not swallow notification
        self.env['account.payment']._cron_send_delayed_payment_done_activities()
        self.assertFalse(payment.ks_payment_done_notified)

        # Now reconcile the payment with the invoice via outstanding credit line
        receivable_line = payment.move_id.line_ids.filtered(
            lambda l: l.account_id.account_type == 'asset_receivable' and not l.reconciled
        )[:1]
        if receivable_line:
            invoice.js_assign_outstanding_line(receivable_line.id)
        else:
            invoice.write({'matched_payment_ids': [(4, payment.id)]})

        self.assertIn(invoice, payment.reconciled_invoice_ids)

        # Next cron run notifies all followers of invoice, SO, and delivery transfer
        self.env['account.payment']._cron_send_delayed_payment_done_activities()
        processed_type = payment._get_or_create_processed_activity_type()
        self.assertTrue(invoice.activity_ids.filtered(
            lambda a: a.activity_type_id == processed_type and a.user_id == self.follower_inv
        ))
        self.assertTrue(so.activity_ids.filtered(
            lambda a: a.activity_type_id == processed_type and a.user_id == self.follower_so
        ))
        self.assertTrue(picking.activity_ids.filtered(
            lambda a: a.activity_type_id == processed_type and a.user_id == self.follower_pick
        ))
