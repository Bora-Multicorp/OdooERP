# -*- coding: utf-8 -*-
import base64

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPaymentApprovalVendorBillAttachments(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.vendor = cls.env['res.partner'].create({
            'name': 'Attachment Sync Vendor',
            'supplier_rank': 1,
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Sync Test Product',
            'type': 'consu',
            'purchase_ok': True,
            'list_price': 100.0,
            'standard_price': 80.0,
        })
        cls.expense_account = cls.env['account.account'].search([
            ('account_type', '=', 'expense'),
            ('company_ids', 'in', [cls.company.id]),
            ('deprecated', '=', False),
        ], limit=1)
        cls.purchase_journal = cls.env['account.journal'].search([
            ('type', '=', 'purchase'),
            ('company_id', '=', cls.company.id),
        ], limit=1)

    def _make_attachment(self, name, content=b'sample-data'):
        return self.env['ir.attachment'].create({
            'name': name,
            'datas': base64.b64encode(content),
            'mimetype': 'application/pdf',
        })

    def _create_confirmed_po(self):
        po = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'name': self.product.name,
                'product_qty': 2.0,
                'price_unit': 80.0,
            })],
        })
        po.button_confirm()
        return po

    def _create_bill_for_po(self, po):
        po_line = po.order_line[0]
        return self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'journal_id': self.purchase_journal.id,
            'invoice_origin': po.name,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.product.id,
                'name': po_line.name,
                'quantity': 2.0,
                'price_unit': 80.0,
                'account_id': self.expense_account.id,
                'purchase_line_id': po_line.id,
            })],
        })

    def test_sync_from_payment_approval_before_and_after_bill(self):
        po = self._create_confirmed_po()
        att_bill = self._make_attachment('vendor_bill.pdf', b'bill')
        att_eway = self._make_attachment('eway_bill.pdf', b'eway')
        att_imei = self._make_attachment('imei_sheet.xlsx', b'imei')
        att_other = self._make_attachment('other_doc.pdf', b'other')

        req = self.env['vendor.payment.approval.request'].create({
            'purchase_order_id': po.id,
            'approval_type': 'advance',
            'amount_for_approval': 160.0,
            'doc_vendor_bill': True,
            'doc_vendor_bill_number': 'VB-001',
            'doc_vendor_bill_attachment_ids': [(6, 0, [att_bill.id])],
            'doc_eway_bill': True,
            'doc_eway_bill_number': 'EW-001',
            'doc_eway_bill_attachment_ids': [(6, 0, [att_eway.id])],
        })

        bill = self._create_bill_for_po(po)
        synced = bill.attachment_ids.filtered(lambda a: a.ks_source_attachment_id)
        self.assertEqual(set(synced.mapped('name')), {'vendor_bill.pdf', 'eway_bill.pdf'})
        self.assertTrue(all(not a.res_field for a in synced))

        # Add manual attachment on bill and update request with more files
        manual_att = self.env['ir.attachment'].create({
            'name': 'manual_bill_note.pdf',
            'datas': base64.b64encode(b'manual'),
            'res_model': 'account.move',
            'res_id': bill.id,
        })
        req.write({
            'doc_imei_sheet': True,
            'doc_imei_sheet_number': 'IM-001',
            'doc_imei_sheet_attachment_ids': [(6, 0, [att_imei.id])],
            'doc_other': True,
            'doc_other_number': 'OT-001',
            'doc_other_attachment_ids': [(6, 0, [att_other.id])],
        })

        bill.invalidate_recordset(['attachment_ids'])
        synced = bill.attachment_ids.filtered(lambda a: a.ks_source_attachment_id)
        self.assertEqual(
            set(synced.mapped('name')),
            {'vendor_bill.pdf', 'eway_bill.pdf', 'imei_sheet.xlsx', 'other_doc.pdf'},
        )
        self.assertIn(manual_att, bill.attachment_ids)

        # Removing one document from request removes only that copy, keeping manual attachment
        req.write({
            'doc_other': False,
            'doc_other_number': False,
            'doc_other_attachment_ids': [(3, att_other.id)],
        })
        bill.invalidate_recordset(['attachment_ids'])
        synced = bill.attachment_ids.filtered(lambda a: a.ks_source_attachment_id)
        self.assertEqual(set(synced.mapped('name')), {'vendor_bill.pdf', 'eway_bill.pdf', 'imei_sheet.xlsx'})
        self.assertIn(manual_att, bill.attachment_ids)

        # Rejecting request cleans up synced attachments from request
        req.write({'state': 'rejected'})
        bill.invalidate_recordset(['attachment_ids'])
        synced = bill.attachment_ids.filtered(lambda a: a.ks_source_attachment_id)
        self.assertFalse(synced)
        self.assertIn(manual_att, bill.attachment_ids)

    def test_sync_via_purchase_matching_line_link(self):
        po = self._create_confirmed_po()
        att_bill = self._make_attachment('matched_bill.pdf', b'matched')
        self.env['vendor.payment.approval.request'].create({
            'purchase_order_id': po.id,
            'approval_type': 'advance',
            'amount_for_approval': 160.0,
            'doc_vendor_bill': True,
            'doc_vendor_bill_number': 'VB-002',
            'doc_vendor_bill_attachment_ids': [(6, 0, [att_bill.id])],
        })

        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'journal_id': self.purchase_journal.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.product.id,
                'name': self.product.name,
                'quantity': 2.0,
                'price_unit': 80.0,
                'account_id': self.expense_account.id,
            })],
        })
        self.assertFalse(bill.attachment_ids.filtered(lambda a: a.ks_source_attachment_id))

        # Simulate Purchase Matching linking account.move.line -> purchase.order.line
        bill.invoice_line_ids[0].write({'purchase_line_id': po.order_line[0].id})
        bill.invalidate_recordset(['attachment_ids'])
        synced = bill.attachment_ids.filtered(lambda a: a.ks_source_attachment_id)
        self.assertEqual(synced.mapped('name'), ['matched_bill.pdf'])
