# -*- coding: utf-8 -*-
import base64

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestReceiptEInvoiceAttachments(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.vendor = cls.env['res.partner'].create({
            'name': 'Receipt Sync Vendor',
            'supplier_rank': 1,
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Receipt Sync Product',
            'type': 'consu',
            'is_storable': True,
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

    def test_sync_e_invoice_from_receipt_to_vendor_bill(self):
        po = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'name': self.product.name,
                'product_qty': 1.0,
                'price_unit': 80.0,
            })],
        })
        po.button_confirm()
        picking = po.picking_ids.filtered(lambda p: p.picking_type_code == 'incoming')[:1]
        self.assertTrue(picking)

        e_inv_att = self._make_attachment('receipt_e_invoice.pdf', b'einv')
        eway_att = self._make_attachment('receipt_eway.pdf', b'eway')
        picking.write({
            'e_invoice': [(6, 0, [e_inv_att.id])],
            'eway_bill': [(6, 0, [eway_att.id])],
        })

        po_line = po.order_line[0]
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'journal_id': self.purchase_journal.id,
            'invoice_origin': po.name,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.product.id,
                'name': po_line.name,
                'quantity': 1.0,
                'price_unit': 80.0,
                'account_id': self.expense_account.id,
                'purchase_line_id': po_line.id,
            })],
        })

        synced = bill.attachment_ids.filtered(lambda a: a.bora_source_attachment_id)
        self.assertEqual(synced.mapped('name'), ['receipt_e_invoice.pdf'])
        self.assertEqual(synced.res_model, 'account.move')
        self.assertEqual(synced.res_id, bill.id)

        # Updating receipt e_invoice updates the linked bill
        e_inv_att_2 = self._make_attachment('receipt_e_invoice_2.pdf', b'einv2')
        picking.write({'e_invoice': [(6, 0, [e_inv_att_2.id])]})
        bill.invalidate_recordset(['attachment_ids'])
        synced = bill.attachment_ids.filtered(lambda a: a.bora_source_attachment_id)
        self.assertEqual(synced.mapped('name'), ['receipt_e_invoice_2.pdf'])

        # Cancelling the receipt cleans up the synced attachment
        picking.action_cancel()
        bill.invalidate_recordset(['attachment_ids'])
        synced = bill.attachment_ids.filtered(lambda a: a.bora_source_attachment_id)
        self.assertFalse(synced)
