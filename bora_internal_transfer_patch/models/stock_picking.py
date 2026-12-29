import logging
from odoo import models, api, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    @api.onchange('move_line_ids', 'move_line_ids_without_package')
    def _onchange_move_line_ids_validate_lots_imei(self):
        """Validate lot/serial and IMEI uniqueness across move lines on picking form in batch."""
        MoveLine = self.env['stock.move.line']
        for picking in self:
            lines = picking.move_line_ids | getattr(picking, 'move_line_ids_without_package', MoveLine)
            if not lines:
                continue

            is_outgoing = bool(picking.picking_type_id and picking.picking_type_id.code == 'outgoing')
            company_id = picking.company_id.id if picking.company_id else self.env.company.id
            picking_id = picking._origin.id or (picking.id if isinstance(picking.id, int) else False)

            seen_lots = set()
            seen_imeis = set()
            imeis = set()
            lot_names = set()
            parsed_lines = []

            for line in lines:
                lot_str = (line.lot_name or '').strip() or (line.lot_id and line.lot_id.name)
                imei1 = line.imei.strip() if line.imei else ''
                imei2 = line.imei2.strip() if (getattr(line.move_id, 'show_IMEI_field2', False) and line.imei2) else ''

                if imei1:
                    if not imei1.isdigit() or len(imei1) != 15:
                        raise ValidationError(_('IMEI 1 must be a 15-digit number. Got: %s') % imei1)
                    if not is_outgoing:
                        imeis.add(imei1)
                if imei2:
                    if not imei2.isdigit() or len(imei2) != 15:
                        raise ValidationError(_('IMEI 2 must be a 15-digit number. Got: %s') % imei2)
                    if not is_outgoing:
                        imeis.add(imei2)
                if imei1 and imei2 and imei1 == imei2:
                    product = line.product_id
                    brand_name = (product.product_tmpl_id.brand_id.name or '').lower() if product else ''
                    if brand_name not in ('samsung', 'oneplus'):
                        raise ValidationError(_('IMEI 1 and IMEI 2 must be different.'))
                if lot_str and not is_outgoing:
                    lot_names.add(lot_str)

                parsed_lines.append((line, lot_str, imei1, imei2))

            if is_outgoing or (not imeis and not lot_names):
                continue

            conflicts = MoveLine._ks_fetch_imei_serial_conflicts(
                company_id,
                imeis=imeis,
                lot_names=lot_names,
                picking_ids=[picking_id] if picking_id else None,
            )
            q_by_imei = conflicts['quants_by_imei']
            q_by_lot = conflicts['quants_by_lot_name']
            l_by_imei1 = conflicts['lines_by_imei1']
            l_by_imei2 = conflicts['lines_by_imei2']
            l_by_lot = conflicts['lines_by_lot_name']

            for line, lot_str, imei1, imei2 in parsed_lines:
                orig_id = line._origin.id if line._origin else line.id
                rec_lot_id = line.lot_id.id if line.lot_id else False

                if lot_str:
                    if any((not rec_lot_id or lid != rec_lot_id) for lid in q_by_lot.get(lot_str, [])):
                        raise ValidationError(_('Serial number (%s) is already used in another stock item.') % lot_str)
                    if lot_str in seen_lots:
                        raise ValidationError(_('Serial number (%s) is already used in another line item in this wizard.') % lot_str)
                    seen_lots.add(lot_str)
                    if picking_id:
                        for r in l_by_lot.get((picking_id, lot_str), []):
                            if r['id'] != orig_id and (not rec_lot_id or r['lot_id'] != rec_lot_id):
                                raise ValidationError(_('Serial number (%s) is already used in another saved line.') % lot_str)

                if imei1:
                    if imei1 in seen_imeis:
                        raise ValidationError(_('IMEI 1 (%s) is already used in another line item.') % imei1)
                    seen_imeis.add(imei1)
                    if picking_id:
                        for r in l_by_imei1.get((picking_id, imei1), []) + l_by_imei2.get((picking_id, imei1), []):
                            if r['id'] != orig_id and (not rec_lot_id or r['lot_id'] != rec_lot_id) and (not lot_str or r['resolved_lot_name'] != lot_str):
                                raise ValidationError(_('IMEI 1 (%s) is already used in another stock line.') % imei1)
                    if any((not rec_lot_id or q['lot_id'] != rec_lot_id) and (not lot_str or q['lot_name'] != lot_str) for q in q_by_imei.get(imei1, [])):
                        raise ValidationError(_('IMEI 1 (%s) is already used in stock.') % imei1)

                if imei2:
                    if imei2 in seen_imeis:
                        raise ValidationError(_('IMEI 2 (%s) is already used in another line item.') % imei2)
                    seen_imeis.add(imei2)
                    if picking_id:
                        for r in l_by_imei1.get((picking_id, imei2), []) + l_by_imei2.get((picking_id, imei2), []):
                            if r['id'] != orig_id and (not rec_lot_id or r['lot_id'] != rec_lot_id) and (not lot_str or r['resolved_lot_name'] != lot_str):
                                raise ValidationError(_('IMEI 2 (%s) is already used in another stock line.') % imei2)
                    if any((not rec_lot_id or q['lot_id'] != rec_lot_id) and (not lot_str or q['lot_name'] != lot_str) for q in q_by_imei.get(imei2, [])):
                        raise ValidationError(_('IMEI 2 (%s) is already used in stock.') % imei2)

    def _action_done(self):
        """Override to check stock availability and sync inter-company delivery lots/serials to receipt."""
        if not self.env.context.get('skip_intercompany_lot_sync'):
            try:
                self.sudo()._ks_sync_intercompany_lots_between_picking()
            except Exception as e:
                _logger.warning("Failed to sync inter-company lots on _action_done: %s", str(e), exc_info=True)
        result = super()._action_done()
        incoming_pickings = self.filtered(
            lambda p: p.picking_type_id.code == 'incoming' and p.state == 'done'
        )
        if incoming_pickings:
            purchase_orders = incoming_pickings.sudo().mapped('purchase_id')
            if purchase_orders:
                sale_orders = purchase_orders.sudo().mapped('ks_source_sale_order_id').filtered(
                    lambda so: so and getattr(so, 'ks_po_created_for_stock', False) and so.state not in ('sale', 'done', 'cancel')
                )
                for so in sale_orders:
                    so.sudo()._ks_check_and_notify_stock_availability()
        return result

    def button_validate(self):
        """Override button_validate to trigger inter-company lot sync before validation"""
        if not self.env.context.get('skip_intercompany_lot_sync'):
            try:
                self.sudo()._ks_sync_intercompany_lots_between_picking()
            except Exception as e:
                _logger.warning("Failed to sync inter-company lots on button_validate: %s", str(e), exc_info=True)
        result = super(StockPicking, self.with_context(skip_intercompany_lot_sync=True)).button_validate()
        return result

    def _assign_quants_by_country_fields(self):
        """Bypass quant lookup and lot/IMEI clearing on incoming receipt pickings."""
        for picking in self:
            if picking.picking_type_id and picking.picking_type_id.code == 'incoming':
                continue
            super(StockPicking, picking)._assign_quants_by_country_fields()

    def _assign_move_line_quants_by_country_fields(self, persist=True):
        """Bypass quant lookup and lot/IMEI clearing on incoming receipt pickings."""
        self.ensure_one()
        if self.picking_type_id and self.picking_type_id.code == 'incoming':
            return
        return super()._assign_move_line_quants_by_country_fields(persist=persist)

    def read(self, fields=None, load='_load_records'):
        """Override read to ensure incoming inter-company receipt pickings auto-sync move lines when opened in UI."""
        res = super().read(fields=fields, load=load)
        sync_trigger_fields = {'move_ids', 'move_ids_without_package', 'move_line_ids', 'move_line_ids_without_package'}
        should_sync = (
            not self._context.get('bin_size')
            and not self._context.get('skip_intercompany_lot_sync')
            and (fields is None or bool(sync_trigger_fields & set(fields)))
        )
        if should_sync:
            for picking in self:
                if picking.picking_type_id and picking.picking_type_id.code == 'incoming' and picking.state not in ('done', 'cancel'):
                    try:
                        picking.sudo()._ks_sync_intercompany_lots_between_picking()
                    except Exception as e:
                        _logger.warning("Failed to sync inter-company lots on read: %s", str(e))
        return res

    def _ks_find_linked_purchase_orders(self, sale_order):
        """Safely find Purchase Orders strictly linked to sale_order using valid ORM fields."""
        PO = self.env['purchase.order'].sudo()
        pos = PO.browse()

        if getattr(sale_order, 'auto_purchase_order_id', False):
            pos |= sale_order.auto_purchase_order_id
        if getattr(sale_order, 'ks_linked_purchase_order_id', False):
            pos |= sale_order.ks_linked_purchase_order_id

        if pos:
            return pos

        if 'ks_source_sale_order_id' in PO._fields:
            po = PO.search([('ks_source_sale_order_id', '=', sale_order.id)], limit=1)
            if po:
                return po

        if 'origin' in PO._fields and sale_order.name:
            po = PO.search([('origin', '=', sale_order.name)], limit=1)
            if po:
                return po

        return pos

    def _ks_find_linked_sale_orders(self, purchase_order):
        """Safely find Sale Orders strictly linked to purchase_order using valid ORM fields."""
        SO = self.env['sale.order'].sudo()
        sos = SO.browse()

        if getattr(purchase_order, 'auto_sale_order_id', False):
            sos |= purchase_order.auto_sale_order_id
        if getattr(purchase_order, 'ks_source_sale_order_id', False):
            sos |= purchase_order.ks_source_sale_order_id
        if getattr(purchase_order, 'ks_linked_sale_order_ids', False):
            sos |= purchase_order.ks_linked_sale_order_ids

        if sos:
            return sos

        if 'auto_purchase_order_id' in SO._fields:
            so = SO.search([('auto_purchase_order_id', '=', purchase_order.id)], limit=1)
            if so:
                return so

        if 'ks_linked_purchase_order_id' in SO._fields:
            so = SO.search([('ks_linked_purchase_order_id', '=', purchase_order.id)], limit=1)
            if so:
                return so

        if 'name' in SO._fields and purchase_order.origin:
            so = SO.search([('name', '=', purchase_order.origin)], limit=1)
            if so:
                return so

        return sos

    def _ks_sync_intercompany_lots_between_picking(self):
        """Bidirectional sync helper between delivery and receipt pickings."""
        for picking in self.sudo():
            if picking.state == 'cancel':
                continue

            if picking.picking_type_id.code == 'outgoing':
                sale_order = picking.sale_id or picking.move_ids.mapped('sale_line_id.order_id')[:1]
                if not sale_order and picking.origin:
                    sale_order = self.env['sale.order'].sudo().search([('name', '=', picking.origin)], limit=1)
                if not sale_order:
                    continue

                linked_pos = picking._ks_find_linked_purchase_orders(sale_order)
                for po in linked_pos:
                    receipt_pickings = po.picking_ids.filtered(
                        lambda p: p.picking_type_id.code == 'incoming' and p.state not in ('done', 'cancel')
                    )
                    for receipt_picking in receipt_pickings:
                        picking._ks_copy_move_lines_to_receipt(receipt_picking, po.company_id)

            elif picking.picking_type_id.code == 'incoming':
                po = picking.purchase_id or picking.move_ids.mapped('purchase_line_id.order_id')[:1]
                if not po and picking.origin:
                    po = self.env['purchase.order'].sudo().search([('name', '=', picking.origin)], limit=1)
                if not po:
                    continue

                sale_orders = picking._ks_find_linked_sale_orders(po)
                for sale_order in sale_orders:
                    delivery_pickings = sale_order.picking_ids.filtered(
                        lambda p: p.picking_type_id.code == 'outgoing' and p.state != 'cancel'
                    )
                    for delivery_picking in delivery_pickings:
                        delivery_picking._ks_copy_move_lines_to_receipt(picking, po.company_id)

    def _ks_copy_move_lines_to_receipt(self, receipt_picking, target_company):
        """Helper to copy move lines from delivery picking (self) to receipt_picking in target_company."""
        self.ensure_one()
        StockMoveLineSudo = self.env['stock.move.line'].sudo().with_context(skip_imei_lot_validation=True)
        StockLotSudo = self.env['stock.lot'].sudo().with_company(target_company.id)

        for delivery_move in self.move_ids:
            if delivery_move.state == 'cancel':
                continue
            receipt_moves = receipt_picking.move_ids.filtered(
                lambda m: m.product_id.id == delivery_move.product_id.id and m.state not in ('done', 'cancel')
            )
            if not receipt_moves:
                continue
            receipt_move = receipt_moves[0]

            delivery_lines = delivery_move.move_line_ids.filtered(
                lambda l: bool(l.lot_id or l.lot_name or getattr(l, 'imei', False) or getattr(l, 'imei2', False) or (getattr(l, 'quantity', 0.0) or getattr(l, 'qty_done', 0.0)) > 0)
            )
            if not delivery_lines:
                continue

            # Batch-read delivery lines and their lot metadata (avoiding .sudo() N+1 queries per line)
            ml_fields = ['lot_id', 'lot_name', 'product_id']
            for fname in ('quantity', 'qty_done', 'imei', 'imei2', 'made_in_country_id', 'specs_made', 'made_country'):
                if fname in delivery_lines._fields:
                    ml_fields.append(fname)
            out_rows = delivery_lines.sudo().read(ml_fields, load=None)

            all_out_lot_ids = list({r['lot_id'] for r in out_rows if r.get('lot_id')})
            out_lot_info = {}
            if all_out_lot_ids:
                lot_fields = ['name']
                for fname in ('imei', 'imei2'):
                    if fname in StockLotSudo._fields:
                        lot_fields.append(fname)
                for lr in StockLotSudo.browse(all_out_lot_ids).read(lot_fields, load=None):
                    out_lot_info[lr['id']] = lr

            # Skip destructive unlink+recreate if receipt lines already match delivery lines
            if len(receipt_move.move_line_ids) == len(out_rows):
                in_fields = ['lot_id', 'lot_name']
                for fname in ('quantity', 'qty_done', 'imei', 'imei2'):
                    if fname in receipt_move.move_line_ids._fields:
                        in_fields.append(fname)
                in_rows = receipt_move.move_line_ids.sudo().read(in_fields, load=None)
                in_lot_ids = list({r['lot_id'] for r in in_rows if r.get('lot_id')})
                in_lot_names = {}
                if in_lot_ids:
                    for lr in StockLotSudo.browse(in_lot_ids).read(['name'], load=None):
                        in_lot_names[lr['id']] = lr['name']

                expected_sig = sorted(
                    (
                        out_lot_info[r['lot_id']]['name'] if r.get('lot_id') and r['lot_id'] in out_lot_info else (r.get('lot_name') or ''),
                        r.get('imei') or (r.get('lot_id') and out_lot_info.get(r['lot_id'], {}).get('imei')) or False,
                        r.get('imei2') or (r.get('lot_id') and out_lot_info.get(r['lot_id'], {}).get('imei2')) or False,
                        r.get('quantity') or r.get('qty_done') or 1.0,
                    )
                    for r in out_rows
                )
                existing_sig = sorted(
                    (
                        in_lot_names[r['lot_id']] if r.get('lot_id') and r['lot_id'] in in_lot_names else (r.get('lot_name') or ''),
                        r.get('imei') or False,
                        r.get('imei2') or False,
                        r.get('quantity') or r.get('qty_done') or 1.0,
                    )
                    for r in in_rows
                )
                if existing_sig == expected_sig:
                    continue

            # Clean slate: remove existing move lines on receipt_move before recreating synced lines
            if receipt_move.move_line_ids:
                receipt_move.move_line_ids.sudo().with_context(skip_imei_lot_validation=True).unlink()

            # Batch-lookup and batch-create target stock.lot records instead of 1 query/create per line
            lot_names_needed = []
            for r in out_rows:
                lname = out_lot_info[r['lot_id']]['name'] if r.get('lot_id') and r['lot_id'] in out_lot_info else (r.get('lot_name') or '')
                if lname:
                    lot_names_needed.append(lname)
            lot_names_unique = list(dict.fromkeys(lot_names_needed))
            lots_by_name = {}
            if lot_names_unique:
                product = delivery_move.product_id
                can_set_target_company = (
                    not product.company_id
                    or target_company in (product.company_id | product.company_id.all_child_ids)
                )
                chunk_size = 1000
                for i in range(0, len(lot_names_unique), chunk_size):
                    existing_lots = StockLotSudo.search([
                        ('product_id', '=', product.id),
                        ('name', 'in', lot_names_unique[i:i + chunk_size]),
                        '|', ('company_id', '=', target_company.id), ('company_id', '=', False),
                    ])
                    for lot in existing_lots:
                        if lot.name not in lots_by_name or lot.company_id.id == target_company.id:
                            lots_by_name[lot.name] = lot
                missing_lot_vals = []
                for lname in lot_names_unique:
                    if lname not in lots_by_name:
                        lot_val = {
                            'name': lname,
                            'product_id': product.id,
                        }
                        if can_set_target_company:
                            lot_val['company_id'] = target_company.id
                        missing_lot_vals.append(lot_val)
                if missing_lot_vals:
                    created_lots = StockLotSudo.with_context(
                        mail_create_nosubscribe=True,
                        mail_create_nolog=True,
                        tracking_disable=True,
                    ).create(missing_lot_vals)
                    for lot in created_lots:
                        lots_by_name[lot.name] = lot

            base_line_vals = receipt_move._prepare_move_line_vals(quantity=1.0)
            move_line_vals_to_create = []
            for r in out_rows:
                lot_meta = out_lot_info.get(r['lot_id'], {}) if r.get('lot_id') else {}
                lot_name = lot_meta.get('name') or (r.get('lot_name') or '')
                qty = r.get('quantity') or r.get('qty_done') or 1.0
                imei = r.get('imei') or lot_meta.get('imei') or False
                imei2 = r.get('imei2') or lot_meta.get('imei2') or False
                made_in_country_id = r.get('made_in_country_id')
                specs_made = r.get('specs_made')
                made_country = r.get('made_country')

                target_lot = lots_by_name.get(lot_name) if lot_name else False

                line_vals = dict(base_line_vals)
                line_vals.update({
                    'quantity': qty,
                    'lot_id': target_lot.id if target_lot else False,
                    'lot_name': lot_name or (target_lot.name if target_lot else False),
                    'picked': True,
                })
                if imei:
                    line_vals['imei'] = imei
                if imei2:
                    line_vals['imei2'] = imei2
                if made_in_country_id:
                    line_vals['made_in_country_id'] = made_in_country_id
                if specs_made:
                    line_vals['specs_made'] = specs_made
                if made_country:
                    line_vals['made_country'] = made_country

                move_line_vals_to_create.append(line_vals)

            if move_line_vals_to_create:
                create_chunk = 2000
                for i in range(0, len(move_line_vals_to_create), create_chunk):
                    StockMoveLineSudo.create(move_line_vals_to_create[i:i + create_chunk])

            receipt_picking.invalidate_recordset(['move_line_ids', 'move_ids'])
            receipt_picking.move_ids.invalidate_recordset(['move_line_ids'])
