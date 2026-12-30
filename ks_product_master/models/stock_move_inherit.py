# -- coding: utf-8 --
import base64
import io
from collections import defaultdict
from psycopg2 import IntegrityError, OperationalError
from odoo.exceptions import ValidationError, UserError, AccessError
from odoo import models, fields, api, _
from odoo.tools import float_compare

try:
    import openpyxl
except ImportError:
    openpyxl = None


class StockMove(models.Model):
    _inherit = 'stock.move'

    hide_imei_fields = fields.Boolean(
        compute='_compute_show_imei_column',
        store=False, tracking=True
    )
    show_match_imei_btn = fields.Boolean(
        string="Show Match IMEI Button",
        compute='_compute_show_match_imei_btn',
        store=False,
    )

    @api.depends('product_id', 'product_id.is_mobile_category_selected', 'product_id.categ_id', 'product_id.categ_id.is_mobile_category', 'picking_code', 'state')
    def _compute_show_match_imei_btn(self):
        for move in self:
            move.show_match_imei_btn = bool(
                move._ks_is_mobile_product(move.product_id)
                and move.picking_code == 'outgoing'
                and move.state not in ('done', 'cancel')
            )

    @api.model
    def _ks_is_mobile_product(self, product):
        """Return True if product belongs to a Mobile category (flagged or named Mobile/Mobiles)."""
        if not product:
            return False
        if product.is_mobile_category_selected:
            return True
        categ = product.categ_id
        while categ:
            if getattr(categ, 'is_mobile_category', False):
                return True
            if (categ.name or '').strip().lower() in ('mobile', 'mobiles'):
                return True
            categ = categ.parent_id
        return False

    @api.depends('has_tracking', 'picking_type_id.use_create_lots', 'picking_type_id.use_existing_lots', 'product_id', 'origin_returned_move_id', 'state')
    def _compute_display_assign_serial(self):
        for move in self:
            move.display_import_lot = (
                move.has_tracking != 'none'
                and move.product_id
                and (move.picking_type_id.use_create_lots or move.picking_type_id.use_existing_lots)
                and not move.origin_returned_move_id.id
                and move.state not in ('done', 'cancel')
            )
            move.display_assign_serial = move.display_import_lot

    @api.depends('product_id', 'product_id.is_mobile_category_selected', 'product_id.categ_id', 'product_id.categ_id.is_mobile_category')
    def _compute_show_imei_column(self):
        for move in self:
            move.hide_imei_fields = move._ks_is_mobile_product(move.product_id)

    is_dual_sim_mandatory = fields.Boolean(
        string="Is Dual SIM Mandatory",
        default=True,
        tracking=True,
    )
    dual_sim_mode = fields.Selection(
        [('on', 'On'), ('off', 'Off')],
        string="Dual SIM",
        compute='_compute_dual_sim_mode',
        inverse='_inverse_dual_sim_mode',
        tracking=True,
    )

    @api.depends('is_dual_sim_mandatory')
    def _compute_dual_sim_mode(self):
        for rec in self:
            rec.dual_sim_mode = 'on' if rec.is_dual_sim_mandatory else 'off'

    def _inverse_dual_sim_mode(self):
        for rec in self:
            rec.is_dual_sim_mandatory = (rec.dual_sim_mode == 'on')
    is_product_dual_sim = fields.Boolean(
        string="Is Product Dual SIM",
        compute='_compute_is_product_dual_sim',
    )

    @api.depends('product_id', 'product_id.is_dual_sim', 'product_id.is_mobile_category_selected', 'product_id.categ_id', 'product_id.categ_id.is_mobile_category')
    def _compute_is_product_dual_sim(self):
        for rec in self:
            rec.is_product_dual_sim = bool(
                rec._ks_is_mobile_product(rec.product_id) and rec.product_id.is_dual_sim
            )

    show_IMEI_field = fields.Boolean(string='Show IMEI Field 1', compute='_compute_show_imei_fields')
    show_IMEI_field2 = fields.Boolean(string='Show IMEI Field 2', compute='_compute_show_imei_fields')

    def _compute_show_imei_fields(self):
        for rec in self:
            if rec._ks_is_mobile_product(rec.product_id):
                rec.show_IMEI_field = True
                rec.show_IMEI_field2 = rec.product_id.is_dual_sim
            else:
                rec.show_IMEI_field = False
                rec.show_IMEI_field2 = False

    specs_made = fields.Many2one(
        'res.country',
        string='Spec Made For',
        help='Specification made for a specific country.',
        tracking=True
    )

    made_country = fields.Many2one(
        'res.country',
        string='Made In',
        help='Country where the product is manufactured',
        tracking=True
    )

    # Computed from move lines so the Operations tab column auto-fills when lines have a country.
    made_in_country_id = fields.Many2one(
        'res.country',
        string='Made In Country',
        compute='_compute_made_in_country_id',
        store=True,
        readonly=False,
        help='Country of origin. Auto-filled from move lines.',
    )

    @api.depends('move_line_ids.made_in_country_id')
    def _compute_made_in_country_id(self):
        for move in self:
            line = move.move_line_ids.filtered(lambda l: l.made_in_country_id)[:1]
            if line:
                move.made_in_country_id = line.made_in_country_id
            else:
                move.made_in_country_id = move._origin.made_in_country_id

    @api.model_create_multi
    def create(self, vals_list):
        """Override to propagate specs_made and made_country from picking to moves"""
        moves = super().create(vals_list)
        for move in moves:
            # If move is linked to a picking, inherit country fields from picking
            if move.picking_id and (move.picking_id.specs_made or move.picking_id.made_country):
                if move.picking_id.specs_made and not move.specs_made:
                    move.specs_made = move.picking_id.specs_made.id
                if move.picking_id.made_country and not move.made_country:
                    move.made_country = move.picking_id.made_country.id
        return moves

    def _prepare_move_line_vals(self, quantity=None, reserved_quant=None):
        """Override to propagate specs_made and made_country to move lines"""
        vals = super()._prepare_move_line_vals(quantity, reserved_quant)
        if self.specs_made:
            vals['specs_made'] = self.specs_made.id
        if self.made_country:
            vals['made_country'] = self.made_country.id
        return vals

    def _action_assign(self, force_qty=False):
        """Override to set context for filtering quants by specs_made and made_country"""
        # Set context with country fields so _gather can filter quants
        context_updates = {}
        if self.specs_made:
            context_updates['filter_specs_made'] = self.specs_made.id
        if self.made_country:
            context_updates['filter_made_country'] = self.made_country.id
        
        if context_updates:
            return super(StockMove, self.with_context(**context_updates))._action_assign(force_qty=force_qty)
        else:
            return super()._action_assign(force_qty=force_qty)

    def _update_reserved_quantity_vals(self, need, location_id, lot_id=None, package_id=None, owner_id=None, strict=True):
        """Override to filter quants based on specs_made and made_country"""
        # Pass specs_made and made_country in context so _gather can filter quants
        context_updates = {}
        if self.specs_made:
            context_updates['filter_specs_made'] = self.specs_made.id
        if self.made_country:
            context_updates['filter_made_country'] = self.made_country.id
        
        if context_updates:
            move_line_vals, taken_quantity = super(StockMove, self.with_context(**context_updates))._update_reserved_quantity_vals(
                need, location_id, lot_id, package_id, owner_id, strict
            )
        else:
            move_line_vals, taken_quantity = super()._update_reserved_quantity_vals(need, location_id, lot_id, package_id, owner_id, strict)
        
        return move_line_vals, taken_quantity

    @api.onchange('made_in_country_id')
    def _onchange_made_in_country_id_fill_lines(self):
        """When Made In Country is set on the stock.move popup, bulk-fill all
        move lines so each Lot/Serial row shows the same country immediately."""
        for move in self:
            if not move.made_in_country_id:
                continue
            for line in move.move_line_ids:
                line.made_in_country_id = move.made_in_country_id

    def write(self, vals):
        res = super().write(vals)
        if 'made_in_country_id' in vals and vals['made_in_country_id']:
            if not self.env.context.get('skip_line_cascade'):
                for move in self:
                    move.move_line_ids.write({'made_in_country_id': vals['made_in_country_id']})
        return res

    def _action_done(self, cancel_backorder=False):
        """After standard validation, batch-write made_country / specs_made onto the
        quants that Odoo created or updated for every done move line.
        """
        res = super(StockMove, self.with_context(skip_sync_quant_country=True))._action_done(cancel_backorder=cancel_backorder)
        done_moves = self.filtered(lambda m: m.state == 'done')
        if done_moves:
            done_moves._ks_propagate_country_to_done_quants()
        return res

    def _ks_propagate_country_to_done_quants(self):
        """Batch-propagate made_country / specs_made from done move lines to destination quants."""
        lot_targets = {}       # (product_id, location_id, lot_id) -> (made_country_id, specs_made_id)
        untracked_targets = {} # (product_id, location_id) -> (made_country_id, specs_made_id)

        all_lines = self.mapped('move_line_ids')
        if not all_lines:
            return
        if len(all_lines) > 1:
            all_lines.fetch(['product_id', 'location_dest_id', 'lot_id', 'made_country', 'specs_made', 'move_id'])

        for move in self:
            if move.state != 'done':
                continue
            picking = move.picking_id
            move_country_id = move.made_country.id or move.made_in_country_id.id or (picking.made_country.id if picking else False)
            move_specs_id = move.specs_made.id or (picking.specs_made.id if picking else False)

            for line in move.move_line_ids:
                made_country_id = line.made_country.id or move_country_id
                specs_made_id = line.specs_made.id or move_specs_id
                if not made_country_id and not specs_made_id:
                    continue
                if line.lot_id:
                    lot_targets[(line.product_id.id, line.location_dest_id.id, line.lot_id.id)] = (made_country_id, specs_made_id)
                else:
                    untracked_targets[(line.product_id.id, line.location_dest_id.id)] = (made_country_id, specs_made_id)

        if not lot_targets and not untracked_targets:
            return

        StockQuant = self.env['stock.quant'].sudo()
        updates_by_vals = defaultdict(list)

        if lot_targets:
            lot_ids = list({k[2] for k in lot_targets})
            prod_ids = list({k[0] for k in lot_targets})
            loc_ids = list({k[1] for k in lot_targets})
            chunk_size = 1000
            for i in range(0, len(lot_ids), chunk_size):
                quants = StockQuant.search([
                    ('product_id', 'in', prod_ids),
                    ('location_id', 'in', loc_ids),
                    ('lot_id', 'in', lot_ids[i:i + chunk_size]),
                ])
                for row in quants.read(['product_id', 'location_id', 'lot_id', 'made_country', 'specs_made'], load=None):
                    target = lot_targets.get((row['product_id'], row['location_id'], row['lot_id']))
                    if not target:
                        continue
                    target_country_id, target_specs_id = target
                    upd_country = target_country_id if (target_country_id and row['made_country'] != target_country_id) else None
                    upd_specs = target_specs_id if (target_specs_id and row['specs_made'] != target_specs_id) else None
                    if upd_country or upd_specs:
                        updates_by_vals[(upd_country, upd_specs)].append(row['id'])

        for (prod_id, loc_id), (target_country_id, target_specs_id) in untracked_targets.items():
            quants = StockQuant.search([
                ('product_id', '=', prod_id),
                ('location_id', '=', loc_id),
                ('lot_id', '=', False),
            ])
            for row in quants.read(['made_country', 'specs_made'], load=None):
                upd_country = target_country_id if (target_country_id and row['made_country'] != target_country_id) else None
                upd_specs = target_specs_id if (target_specs_id and row['specs_made'] != target_specs_id) else None
                if upd_country or upd_specs:
                    updates_by_vals[(upd_country, upd_specs)].append(row['id'])

        write_chunk = 2000
        for (upd_country, upd_specs), q_ids in updates_by_vals.items():
            update_vals = {}
            if upd_country:
                update_vals['made_country'] = upd_country
            if upd_specs:
                update_vals['specs_made'] = upd_specs
            if not update_vals:
                continue
            for i in range(0, len(q_ids), write_chunk):
                StockQuant.browse(q_ids[i:i + write_chunk]).write(update_vals)

    def action_open_generate_imei_wizard(self):
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group("ks_product_master.group_generate_imei"):
            raise AccessError(_("You do not have permission to generate IMEIs."))
        is_dual = bool(self.show_IMEI_field2 or self.is_product_dual_sim)
        return {
            "name": _("Generate IMEI"),
            "type": "ir.actions.act_window",
            "res_model": "stock.move.generate.imei.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_move_id": self.id,
                "default_is_dual_sim": is_dual,
                "default_is_imei1": True,
                "default_is_imei2": is_dual and bool(self.is_dual_sim_mandatory),
            },
        }

    def action_open_upload_csv_wizard(self):
        self.ensure_one()
        return {
            "name": _("Import Serials/Lots from CSV"),
            "type": "ir.actions.act_window",
            "res_model": "stock.move.upload.csv.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_move_id": self.id},
        }

    def _find_country(self, country_str):
        """Lookup res.country by code, exact name, alias, partial name, or ID."""
        if not country_str:
            return self.env['res.country']
        country_str = str(country_str).strip()
        if not country_str:
            return self.env['res.country']

        country_clean = country_str.lower()

        # Known common country code aliases
        COUNTRY_ALIASES = {
            'china': 'CN',
            'cn': 'CN',
            'chn': 'CN',
            'prc': 'CN',
            'p.r.c.': 'CN',
            'people\'s republic of china': 'CN',
            'peoples republic of china': 'CN',
            'mainland china': 'CN',
            'india': 'IN',
            'in': 'IN',
            'ind': 'IN',
            'switzerland': 'CH',
            'ch': 'CH',
            'che': 'CH',
            'swiss': 'CH',
            'united states': 'US',
            'united states of america': 'US',
            'usa': 'US',
            'us': 'US',
            'united kingdom': 'GB',
            'uk': 'GB',
            'gb': 'GB',
            'great britain': 'GB',
            'united arab emirates': 'AE',
            'uae': 'AE',
            'ae': 'AE',
            'vietnam': 'VN',
            'viet nam': 'VN',
            'vn': 'VN',
            'vnm': 'VN',
            'taiwan': 'TW',
            'tw': 'TW',
            'twn': 'TW',
            'hong kong': 'HK',
            'hk': 'HK',
            'hkg': 'HK',
            'singapore': 'SG',
            'sg': 'SG',
            'sgp': 'SG',
            'japan': 'JP',
            'jp': 'JP',
            'jpn': 'JP',
            'korea': 'KR',
            'south korea': 'KR',
            'kr': 'KR',
            'kor': 'KR',
            'germany': 'DE',
            'de': 'DE',
            'deu': 'DE',
        }

        # 1. Alias lookup
        if country_clean in COUNTRY_ALIASES:
            code = COUNTRY_ALIASES[country_clean]
            country = self.env['res.country'].search([('code', '=ilike', code)], limit=1)
            if country:
                return country

        # 2. Exact code match if 2 characters (e.g. IN, US, CN, CH, AE)
        if len(country_str) == 2:
            country = self.env['res.country'].search([('code', '=ilike', country_str)], limit=1)
            if country:
                return country

        # 3. Exact name match (case-insensitive)
        country = self.env['res.country'].search([('name', '=ilike', country_str)], limit=1)
        if country:
            return country

        # 4. Partial name match
        country = self.env['res.country'].search([('name', 'ilike', country_str)], limit=1)
        if country:
            return country

        # 5. Integer ID match
        if country_str.isdigit():
            country = self.env['res.country'].browse(int(country_str))
            if country.exists():
                return country

        return self.env['res.country']

    def action_download_sample_xlsx(self):
        self.ensure_one()
        if openpyxl is None:
            raise UserError(_("Excel export requires the 'openpyxl' library."))

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Serials"

        product = self.product_id
        is_mobile = product.is_mobile_category_selected
        is_dual = product.is_dual_sim if is_mobile else False

        sample_country_name = (
            self.made_in_country_id.name
            or self.made_country.name
            or (self.picking_id and self.picking_id.made_country.name)
            or "India"
        )
        sample_country_name2 = "China"

        if is_mobile and is_dual:
            headers = ["Serials/Lots", "IMEI 1", "IMEI 2", "Made In"]
            rows = [
                ["SER100001", "864201040000001", "864201040000002", sample_country_name],
                ["SER100002", "864201040000003", "864201040000004", sample_country_name2],
            ]
        elif is_mobile:
            headers = ["Serials/Lots", "IMEI 1", "Made In"]
            rows = [
                ["SER100001", "864201040000001", sample_country_name],
                ["SER100002", "864201040000002", sample_country_name2],
            ]
        else:
            headers = ["Serials/Lots", "Made In"]
            rows = [
                ["SER100001", sample_country_name],
                ["SER100002", sample_country_name2],
            ]

        ws.append(headers)
        for r in rows:
            ws.append(r)

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        xlsx_data = output.read()

        product_code = self.product_id.default_code or self.product_id.name or 'serials'
        clean_code = "".join(c if c.isalnum() else "_" for c in product_code)
        filename = f"sample_import_{clean_code}.xlsx"

        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(xlsx_data),
            'res_model': 'stock.move',
            'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }

    def action_download_sample_xml(self):
        """Alias for sample template download."""
        return self.action_download_sample_xlsx()

    def action_apply_csv_serial_lines(self, csv_rows, keep_lines=False):
        """Create or update move lines from CSV rows (server-side). Each row: {lot_name, imei, imei2, made_in}."""
        self.ensure_one()
        if not self.product_id:
            raise UserError(_("No product found to generate Serials/Lots for."))
        if not self.location_dest_id:
            raise UserError(_("The stock move has no Destination Location set. Please set the Destination Location before importing serials."))
        context = {
            "default_product_id": self.product_id.id,
            "default_location_dest_id": self.location_dest_id.id,
            "default_location_id": self.location_id.id,
            "default_tracking": self.has_tracking,
            "default_quantity": self.product_qty,
        }
        if self.picking_type_id:
            context["default_picking_type_id"] = self.picking_type_id.id
        if self.company_id:
            context["default_company_id"] = self.company_id.id
        vals_list = self._get_csv_move_line_vals_raw(context, csv_rows)
        if not keep_lines:
            self.move_line_ids.unlink()
        MoveLine = self.env["stock.move.line"]
        for vals in vals_list:
            vals["move_id"] = self.id
        chunk_size = 2000
        for i in range(0, len(vals_list), chunk_size):
            MoveLine.create(vals_list[i:i + chunk_size])

    def _get_csv_move_line_vals_raw(self, context, csv_rows):
        """Return list of move line vals (raw ids) from context and csv_rows. No webclient formatting."""
        default_vals = {}
        for key, value in context.items():
            if key.startswith("default_"):
                default_vals[key[8:]] = value  # remove 'default_'
        vals_list = []
        for row in csv_rows:
            lot_name = (row.get("lot_name") or row.get("serial") or "").strip()
            if not lot_name:
                continue
            imei = (row.get("imei") or row.get("imei1") or "").strip() or False
            imei2 = (row.get("imei2") or "").strip() or False
            made_in_str = (row.get("made_in") or row.get("made_in_country") or row.get("made_country") or row.get("country") or "").strip()

            country = self._find_country(made_in_str) if made_in_str else (
                self.made_in_country_id or self.made_country or (self.picking_id and self.picking_id.made_country)
            )

            original_loc_dest_id = default_vals["location_dest_id"]
            loc_dest = self.env["stock.location"].browse(original_loc_dest_id)
            product = self.env["product.product"].browse(default_vals["product_id"])
            putaway_loc = loc_dest._get_putaway_strategy(product, 1)
            # Fall back to original location if putaway returns empty/invalid record
            resolved_loc_dest_id = putaway_loc.id if putaway_loc and putaway_loc.id else original_loc_dest_id
            line_vals = {
                **default_vals,
                "lot_name": lot_name,
                "quantity": 1,
                "location_dest_id": resolved_loc_dest_id,
                "product_uom_id": product.uom_id.id,
                "imei": imei,
                "imei2": imei2,
            }
            if country:
                line_vals["made_in_country_id"] = country.id
                line_vals["made_country"] = country.id

            vals_list.append(line_vals)
        if default_vals.get("picking_type_id"):
            picking_type = self.env["stock.picking.type"].browse(default_vals["picking_type_id"])
            if picking_type.use_existing_lots:
                self._create_lot_ids_from_move_line_vals(
                    vals_list, default_vals["product_id"], default_vals["company_id"]
                )
        allowed = set(self.env["stock.move.line"]._fields.keys())
        return [{k: v for k, v in v.items() if k in allowed} for v in vals_list]

    @api.model
    def action_generate_lot_line_vals_from_csv(self, context, csv_rows):
        """Generate move line values from CSV rows. Each row is {lot_name, imei, imei2, made_in}.
        Returns same structure as action_generate_lot_line_vals for use in the receipt serial/lot wizard.
        """
        if not context.get('default_product_id'):
            raise UserError(_("No product found to generate Serials/Lots for."))
        default_vals = {}

        def remove_prefix(text, prefix):
            if text.startswith(prefix):
                return text[len(prefix):]
            return text
        for key in context:
            if key.startswith('default_'):
                default_vals[remove_prefix(key, 'default_')] = context[key]

        move = self.browse(context.get('default_move_id')) if context.get('default_move_id') else self.env['stock.move']

        vals_list = []
        for row in csv_rows:
            lot_name = (row.get('lot_name') or row.get('serial') or '').strip()
            if not lot_name:
                continue
            imei = (row.get('imei') or row.get('imei1') or '').strip()
            imei2 = (row.get('imei2') or '').strip()
            made_in_str = (row.get("made_in") or row.get("made_in_country") or row.get("made_country") or row.get("country") or "").strip()

            country = move._find_country(made_in_str) if (made_in_str and move) else (
                self._find_country(made_in_str) if made_in_str else (
                    move.made_in_country_id or move.made_country or (move.picking_id and move.picking_id.made_country) if move else False
                )
            )

            original_loc_dest_id = default_vals['location_dest_id']
            loc_dest = self.env['stock.location'].browse(original_loc_dest_id)
            product = self.env['product.product'].browse(default_vals['product_id'])
            putaway_loc = loc_dest._get_putaway_strategy(product, 1)
            resolved_loc_dest_id = putaway_loc.id if putaway_loc and putaway_loc.id else original_loc_dest_id
            line_vals = {
                **default_vals,
                'lot_name': lot_name,
                'quantity': 1,
                'location_dest_id': resolved_loc_dest_id,
                'product_uom_id': product.uom_id.id,
                'imei': imei or False,
                'imei2': imei2 or False,
            }
            if country:
                line_vals['made_in_country_id'] = country.id
                line_vals['made_country'] = country.id

            vals_list.append(line_vals)
        if default_vals.get('picking_type_id'):
            picking_type = self.env['stock.picking.type'].browse(default_vals['picking_type_id'])
            if picking_type.use_existing_lots:
                self._create_lot_ids_from_move_line_vals(
                    vals_list, default_vals['product_id'], default_vals['company_id']
                )
        for values in vals_list:
            for key, value in list(values.items()):
                if key in self.env['stock.move.line']._fields and value and isinstance(value, int):
                    f = self.env['stock.move.line']._fields[key]
                    if f.type == 'many2one':
                        values[key] = {
                            'id': value,
                            'display_name': self.env[f.comodel_name].browse(value).display_name
                        }
        return vals_list

    def write(self, vals):
        res = super().write(vals)
        # After saving the move, validate all move lines that have IMEI or lot data
        if ('move_line_ids' in vals or 'move_line_nosuggest_ids' in vals) and not self.env.context.get('skip_imei_lot_validation'):
            lines_to_validate = self.mapped('move_line_ids').filtered(
                lambda l: l.imei or l.imei2 or l.lot_name
            )
            if lines_to_validate:
                lines_to_validate._validate_imei_lot_records_batch()
        return res

    @api.model
    def action_match_imei_lines(self, move_id=False, lines_payload=None, move_info=None, options=None):
        """Validate scanned IMEI 1 / IMEI 2 values on outgoing mobile delivery lines and return
        matched stock.quant details (Pick From, Serial Number, Made In, IMEI 1, IMEI 2).
        """
        move = self.browse(move_id) if move_id else self.browse()
        if move_id and not move.exists():
            raise UserError(_("Stock move not found."))

        move_info = move_info or {}
        options = options or {}
        match_imei1 = bool(options.get('match_imei1', True))
        match_imei2 = bool(options.get('match_imei2', False))
        match_made_in = bool(options.get('match_made_in', False))
        if not match_imei1 and not match_imei2:
            raise ValidationError(_("Please select at least one option: IMEI 1 or IMEI 2."))

        product = move.product_id if move else self.env['product.product'].browse(move_info.get('product_id') or 0)
        location = move.location_id if move else self.env['stock.location'].browse(move_info.get('location_id') or 0)
        company = (
            (move.company_id or (move.picking_id and move.picking_id.company_id))
            if move
            else self.env['res.company'].browse(move_info.get('company_id') or 0)
        ) or self.env.company
        picking = move.picking_id if move else self.env['stock.picking'].browse(move_info.get('picking_id') or 0)
        picking_code = move.picking_code if move else move_info.get('picking_code')
        state = move.state if move else move_info.get('state')

        if picking_code != 'outgoing' or not self._ks_is_mobile_product(product):
            raise UserError(_("Match IMEI Num is only available for Mobile products on Delivery transfers."))
        if state in ('done', 'cancel'):
            raise UserError(_("Cannot match IMEIs on a completed or cancelled move."))

        lines_payload = lines_payload or []
        if not lines_payload:
            raise UserError(_("No move lines found. Please add move lines and scan IMEI numbers."))

        # Hydrate any off-page lines from DB when list exceeds pagination limit
        db_ids = [item['id'] for item in lines_payload if item.get('from_db') and item.get('id')]
        db_lines_by_id = {}
        if db_ids:
            for ml in self.env['stock.move.line'].browse(db_ids).exists():
                db_lines_by_id[ml.id] = ml

        entries = []
        for idx, item in enumerate(lines_payload, start=1):
            if item.get('from_db') and item.get('id') in db_lines_by_id:
                ml = db_lines_by_id[item['id']]
                imei1 = (ml.imei or '').strip()
                imei2 = (ml.imei2 or '').strip()
                made_in_id = ml.made_in_country_id.id if ml.made_in_country_id else False
                qty = ml.quantity or 0.0
            else:
                imei1 = (item.get('imei') or '').strip()
                imei2 = (item.get('imei2') or '').strip()
                made_in_str = (item.get('made_in') or '').strip()
                made_in_id = item.get('made_in_country_id') or False
                if match_made_in and made_in_str:
                    found_country = self._find_country(made_in_str)
                    if not found_country:
                        raise ValidationError(
                            _("Line %s: Country '%s' in 'Made In' not found.") % (idx, made_in_str)
                        )
                    made_in_id = found_country.id
                elif match_made_in and not made_in_str:
                    made_in_id = False
                qty = float(item.get('quantity') or 0.0)
            entries.append({
                'line_num': idx,
                'cache_key': item.get('cache_key'),
                'id': item.get('id') or False,
                'imei1': imei1,
                'imei2': imei2,
                'made_in_country_id': made_in_id,
                'quantity': qty,
            })

        total_lines = len(entries)
        if match_imei1:
            missing_imei1 = [e['line_num'] for e in entries if not e['imei1']]
            if missing_imei1:
                filled_count = total_lines - len(missing_imei1)
                preview = ', '.join(str(n) for n in missing_imei1[:10])
                suffix = _('...') if len(missing_imei1) > 10 else ''
                raise ValidationError(
                    _("Count of move lines (%s) and IMEI 1 (%s) do not match. Missing IMEI 1 on line(s): %s%s.")
                    % (total_lines, filled_count, preview, suffix)
                )

        if match_imei2:
            missing_imei2 = [e['line_num'] for e in entries if not e['imei2']]
            if missing_imei2:
                filled_count = total_lines - len(missing_imei2)
                preview = ', '.join(str(n) for n in missing_imei2[:10])
                suffix = _('...') if len(missing_imei2) > 10 else ''
                raise ValidationError(
                    _("Count of move lines (%s) and IMEI 2 (%s) do not match. Missing IMEI 2 on line(s): %s%s.")
                    % (total_lines, filled_count, preview, suffix)
                )

        precision = product.uom_id.rounding or 0.01
        brand_name = (product.product_tmpl_id.brand_id.name or '').lower() if product else ''
        allow_same_imei = brand_name in ('samsung', 'oneplus')

        seen_imei1 = {}
        seen_imei2 = {}
        all_imeis = set()
        for e in entries:
            line_num = e['line_num']
            imei1 = e['imei1']
            imei2 = e['imei2']

            if product.tracking == 'serial' and float_compare(e['quantity'], 1.0, precision_rounding=precision) > 0:
                raise ValidationError(
                    _("Line %s: Quantity for serial-tracked product must be 1.00.") % line_num
                )

            if match_imei1:
                if not imei1.isdigit() or len(imei1) != 15:
                    raise ValidationError(
                        _("Line %s: IMEI 1 (%s) must be a 15-digit number.") % (line_num, imei1)
                    )
                if imei1 in seen_imei1:
                    raise ValidationError(
                        _("Duplicate IMEI 1 (%s) found on line %s and line %s.")
                        % (imei1, seen_imei1[imei1], line_num)
                    )
                if imei1 in seen_imei2 and seen_imei2[imei1] != line_num:
                    raise ValidationError(
                        _("Duplicate IMEI (%s) found on line %s and line %s.")
                        % (imei1, seen_imei2[imei1], line_num)
                    )
                seen_imei1[imei1] = line_num
                all_imeis.add(imei1)

            if match_imei2:
                if not imei2.isdigit() or len(imei2) != 15:
                    raise ValidationError(
                        _("Line %s: IMEI 2 (%s) must be a 15-digit number.") % (line_num, imei2)
                    )
                if imei2 in seen_imei2:
                    raise ValidationError(
                        _("Duplicate IMEI 2 (%s) found on line %s and line %s.")
                        % (imei2, seen_imei2[imei2], line_num)
                    )
                if imei2 in seen_imei1 and seen_imei1[imei2] != line_num:
                    raise ValidationError(
                        _("Duplicate IMEI (%s) found on line %s and line %s.")
                        % (imei2, seen_imei1[imei2], line_num)
                    )
                seen_imei2[imei2] = line_num
                all_imeis.add(imei2)

            if match_imei1 and match_imei2 and imei1 == imei2 and not allow_same_imei:
                raise ValidationError(
                    _("Line %s: IMEI 1 and IMEI 2 must be different.") % line_num
                )

        unique_imeis = list(all_imeis)

        # Ensure scanned IMEIs are not already assigned on other moves in this transfer
        if picking and picking.exists():
            other_moves = picking.move_ids.filtered(
                lambda m: m.id != (move.id if move else 0) and m.state != 'cancel'
            )
            other_lines = other_moves.mapped('move_line_ids')
            for ol in other_lines:
                ol_imei1 = (ol.imei or '').strip()
                ol_imei2 = (ol.imei2 or '').strip()
                conflict_imei = (
                    ol_imei1 if ol_imei1 in all_imeis
                    else (ol_imei2 if ol_imei2 in all_imeis else None)
                )
                if conflict_imei:
                    raise ValidationError(
                        _("IMEI (%s) is already assigned to another product line (%s) in this transfer.")
                        % (conflict_imei, ol.product_id.display_name)
                    )

        # Batch-search active internal stock.quants matching scanned IMEIs
        StockQuant = self.env['stock.quant']
        base_domain = [
            ('company_id', '=', company.id),
            ('quantity', '>', 0),
            ('location_id.usage', '=', 'internal'),
        ]
        quants_imei1 = StockQuant.browse()
        quants_imei2 = StockQuant.browse()
        chunk_size = 1000
        for i in range(0, len(unique_imeis), chunk_size):
            chunk = unique_imeis[i:i + chunk_size]
            quants_imei1 |= StockQuant.search(base_domain + [('imei', 'in', chunk)])
            quants_imei2 |= StockQuant.search(base_domain + [('imei2', 'in', chunk)])

        all_quants = quants_imei1 | quants_imei2
        if len(all_quants) > 1:
            all_quants.fetch(['product_id', 'location_id', 'lot_id', 'package_id', 'owner_id', 'imei', 'imei2', 'made_country', 'specs_made', 'quantity'])

        by_imei1 = defaultdict(lambda: StockQuant.browse())
        by_imei2 = defaultdict(lambda: StockQuant.browse())
        for q in quants_imei1:
            if q.imei:
                by_imei1[q.imei] |= q
        for q in quants_imei2:
            if q.imei2:
                by_imei2[q.imei2] |= q

        valid_loc_ids = set(
            self.env['stock.location'].search([('id', 'child_of', location.id)]).ids
        ) if location else set()

        used_quant_ids = set()
        used_lot_ids = set()
        matched_pairs = []

        for e in entries:
            line_num = e['line_num']
            imei1 = e['imei1']
            imei2 = e['imei2']

            if match_imei1 and match_imei2:
                c1 = by_imei1.get(imei1) or by_imei2.get(imei1)
                if not c1:
                    raise ValidationError(
                        _("Line %s: IMEI 1 (%s) does not exist in available stock.") % (line_num, imei1)
                    )
                c2 = by_imei2.get(imei2) or by_imei1.get(imei2)
                if not c2:
                    raise ValidationError(
                        _("Line %s: IMEI 2 (%s) does not exist in available stock.") % (line_num, imei2)
                    )
                p1 = c1.filtered(lambda q: q.product_id.id == product.id)
                if not p1:
                    raise ValidationError(
                        _("Line %s: IMEI 1 (%s) does not match product/variant '%s'. It belongs to: %s.")
                        % (line_num, imei1, product.display_name, c1[0].product_id.display_name)
                    )
                p2 = c2.filtered(lambda q: q.product_id.id == product.id)
                if not p2:
                    raise ValidationError(
                        _("Line %s: IMEI 2 (%s) does not match product/variant '%s'. It belongs to: %s.")
                        % (line_num, imei2, product.display_name, c2[0].product_id.display_name)
                    )
                # Prefer exact (imei=imei1, imei2=imei2) match, else shared quant
                exact_both = (p1 & p2).filtered(lambda q: q.imei == imei1 and q.imei2 == imei2)
                prod_quants = exact_both or (p1 & p2)
                if not prod_quants:
                    raise ValidationError(
                        _("Line %s: IMEI 1 (%s) and IMEI 2 (%s) do not belong to the same stock item.")
                        % (line_num, imei1, imei2)
                    )
                label_imei = imei1
            elif match_imei1:
                candidates = by_imei1.get(imei1) or by_imei2.get(imei1)
                if not candidates:
                    raise ValidationError(
                        _("Line %s: IMEI 1 (%s) does not exist in available stock.") % (line_num, imei1)
                    )
                prod_quants = candidates.filtered(lambda q: q.product_id.id == product.id)
                if not prod_quants:
                    raise ValidationError(
                        _("Line %s: IMEI 1 (%s) does not match product/variant '%s'. It belongs to: %s.")
                        % (line_num, imei1, product.display_name, candidates[0].product_id.display_name)
                    )
                label_imei = imei1
            else:
                # match_imei2 only
                candidates = by_imei2.get(imei2) or by_imei1.get(imei2)
                if not candidates:
                    raise ValidationError(
                        _("Line %s: IMEI 2 (%s) does not exist in available stock.") % (line_num, imei2)
                    )
                prod_quants = candidates.filtered(lambda q: q.product_id.id == product.id)
                if not prod_quants:
                    raise ValidationError(
                        _("Line %s: IMEI 2 (%s) does not match product/variant '%s'. It belongs to: %s.")
                        % (line_num, imei2, product.display_name, candidates[0].product_id.display_name)
                    )
                label_imei = imei2

            loc_quants = (
                prod_quants.filtered(lambda q: q.location_id.id in valid_loc_ids)
                if valid_loc_ids
                else prod_quants
            )
            if not loc_quants:
                raise ValidationError(
                    _("Line %s: IMEI (%s) is in location '%s', not in source location '%s'.")
                    % (line_num, label_imei, prod_quants[0].location_id.complete_name, location.complete_name)
                )

            if product.tracking != 'none':
                lot_quants = loc_quants.filtered(lambda q: q.lot_id)
                if not lot_quants:
                    raise ValidationError(
                        _("Line %s: No Serial/Lot Number found in stock for IMEI (%s).") % (line_num, label_imei)
                    )
                target_quants = lot_quants
            else:
                target_quants = loc_quants

            chosen_quant = None
            for q in target_quants:
                if q.id in used_quant_ids:
                    continue
                if product.tracking == 'serial' and q.lot_id and q.lot_id.id in used_lot_ids:
                    continue
                chosen_quant = q
                break

            if not chosen_quant:
                raise ValidationError(
                    _("Line %s: IMEI (%s) corresponds to Serial Number '%s', which is already matched on another line.")
                    % (line_num, label_imei, target_quants[0].lot_id.display_name or label_imei)
                )

            used_quant_ids.add(chosen_quant.id)
            if chosen_quant.lot_id:
                used_lot_ids.add(chosen_quant.lot_id.id)
            matched_pairs.append((e, chosen_quant, label_imei))

        # Verify matched quants are not already reserved on another active move
        matched_lot_ids = list(used_lot_ids)
        matched_loc_ids = list({q.location_id.id for _e, q, _lbl in matched_pairs})
        other_reserved_by_key = defaultdict(float)
        other_ref_by_key = {}
        if matched_lot_ids and matched_loc_ids:
            res_domain = [
                ('product_id', '=', product.id),
                ('lot_id', 'in', matched_lot_ids),
                ('location_id', 'in', matched_loc_ids),
                ('state', 'in', ['assigned', 'partially_available', 'waiting', 'confirmed']),
                ('quantity', '>', 0),
            ]
            if move:
                res_domain.append(('move_id', '!=', move.id))
            other_mls = self.env['stock.move.line'].search(res_domain)
            for oml in other_mls:
                key = (oml.lot_id.id, oml.location_id.id)
                other_reserved_by_key[key] += oml.quantity_product_uom
                if key not in other_ref_by_key:
                    other_ref_by_key[key] = (
                        oml.picking_id.name if oml.picking_id else (oml.move_id.reference or _('another transfer'))
                    )

        for e, quant, label_imei in matched_pairs:
            needed_qty = e['quantity'] if e['quantity'] > 0 else 1.0
            key = (quant.lot_id.id if quant.lot_id else False, quant.location_id.id)
            other_reserved = other_reserved_by_key.get(key, 0.0)
            if float_compare(quant.quantity - other_reserved, needed_qty, precision_rounding=precision) < 0:
                other_ref = other_ref_by_key.get(key, _('another transfer'))
                raise ValidationError(
                    _("Line %s: IMEI (%s) / Serial '%s' is already reserved on %s.")
                    % (e['line_num'], label_imei, quant.lot_id.display_name, other_ref)
                )

        # Prefetch user-entered Made In countries when entered or needed as fallback
        entered_country_ids = list({
            e['made_in_country_id'] for e, _q, _lbl in matched_pairs
            if e['made_in_country_id']
        })
        entered_countries = (
            {c.id: c for c in self.env['res.country'].browse(entered_country_ids)}
            if entered_country_ids
            else {}
        )

        matched_lines = []
        for e, quant, _lbl in matched_pairs:
            entered_country = entered_countries.get(e['made_in_country_id'])
            if match_made_in and entered_country:
                country = entered_country
            else:
                country = quant.made_country or entered_country
            specs = quant.specs_made
            qty = e['quantity'] if e['quantity'] > 0 else 1.0
            vals = {
                'quant_id': {'id': quant.id, 'display_name': quant.display_name},
                'lot_id': {'id': quant.lot_id.id, 'display_name': quant.lot_id.display_name} if quant.lot_id else False,
                'location_id': {'id': quant.location_id.id, 'display_name': quant.location_id.display_name},
                'package_id': {'id': quant.package_id.id, 'display_name': quant.package_id.display_name} if quant.package_id else False,
                'owner_id': {'id': quant.owner_id.id, 'display_name': quant.owner_id.display_name} if quant.owner_id else False,
                'imei': quant.imei or e['imei1'] or False,
                'imei2': quant.imei2 or e['imei2'] or False,
                'made_in_country_id': {'id': country.id, 'display_name': country.display_name} if country else False,
                'made_country': {'id': country.id, 'display_name': country.display_name} if country else False,
                'specs_made': {'id': specs.id, 'display_name': specs.display_name} if specs else False,
                'quantity': qty,
            }
            matched_lines.append({
                'cache_key': e['cache_key'],
                'values': vals,
            })

        return {
            'matched_lines': matched_lines,
            'matched_count': len(matched_lines),
        }

    def _create_lot_ids_from_move_line_vals(self, vals_list, product_id, company_id=False):
        """Search or create stock.lot records, scoping newly created lots on shared products to the move company."""
        lot_names = {vals['lot_name'] for vals in vals_list if vals.get('lot_name')}
        if not lot_names:
            return
        resolved_company_id = company_id or self.company_id.id or self.env.company.id
        StockLot = self.env['stock.lot']
        lot_ids = StockLot.search([
            ('product_id', '=', product_id),
            '|', ('company_id', '=', resolved_company_id), ('company_id', '=', False),
            ('name', 'in', list(lot_names)),
        ])
        lot_id_by_name = {}
        for lot in lot_ids:
            if lot.name not in lot_id_by_name or lot.company_id.id == resolved_company_id:
                lot_id_by_name[lot.name] = lot.id

        missing_names = lot_names - set(lot_id_by_name)
        if missing_names:
            product = self.env['product.product'].browse(product_id)
            company = self.env['res.company'].browse(resolved_company_id) if resolved_company_id else self.env['res.company']
            can_set_company = bool(
                company
                and (not product.company_id or company in (product.company_id | product.company_id.all_child_ids))
            )
            lots_to_create_vals = []
            for lot_name in missing_names:
                lot_val = {'product_id': product_id, 'name': lot_name}
                if can_set_company:
                    lot_val['company_id'] = company.id
                lots_to_create_vals.append(lot_val)
            created_lots = StockLot.create(lots_to_create_vals)
            for lot in created_lots:
                lot_id_by_name[lot.name] = lot.id

        for vals in vals_list:
            lot_name = vals.get('lot_name', None)
            if not lot_name:
                continue
            vals['lot_id'] = lot_id_by_name[lot_name]
            vals['lot_name'] = False


class StockMoveLine(models.Model):
    _inherit = 'stock.move.line'

    imei = fields.Char(string="IMEI 1", compute="_compute_imei", store=True, readonly=False, index=True)
    imei2 = fields.Char(string='IMEI 2', compute="_compute_imei", store=True, readonly=False, index=True)

    made_in_country_id = fields.Many2one(
        'res.country',
        string='Made In',
        help='Country of origin for this specific lot/serial. Auto-filled from the quant when a lot is selected.',
    )

    specs_made = fields.Many2one(
        'res.country',
        string='Spec Made For',
        help='Specification made for a specific country.',
        tracking=True
    )

    made_country = fields.Many2one(
        'res.country',
        string='Made In',
        help='Country where the product is manufactured',
        tracking=True
    )

    @api.depends('lot_id')
    def _compute_imei(self):
        candidate_lines = self.filtered(
            lambda line: line.lot_id and not (
                line.move_id.picking_id and line.move_id.picking_id.picking_type_id.code == 'incoming'
            )
        )
        if not candidate_lines:
            return
        if len(candidate_lines) == 1:
            line = candidate_lines
            quant = self.env['stock.quant'].search([
                ('product_id', '=', line.product_id.id),
                ('location_id', '=', line.location_id.id),
                ('lot_id', '=', line.lot_id.id),
            ], limit=1)
            if quant:
                line.imei = quant.imei
                line.imei2 = quant.imei2
            return

        product_ids = list({l.product_id.id for l in candidate_lines if l.product_id})
        location_ids = list({l.location_id.id for l in candidate_lines if l.location_id})
        lot_ids = list({l.lot_id.id for l in candidate_lines if l.lot_id})
        quant_by_key = {}
        chunk_size = 1000
        for i in range(0, len(lot_ids), chunk_size):
            quants = self.env['stock.quant'].search([
                ('product_id', 'in', product_ids),
                ('location_id', 'in', location_ids),
                ('lot_id', 'in', lot_ids[i:i + chunk_size]),
            ])
            for row in quants.read(['product_id', 'location_id', 'lot_id', 'imei', 'imei2'], load=None):
                key = (row['product_id'], row['location_id'], row['lot_id'])
                if key not in quant_by_key:
                    quant_by_key[key] = row

        for line in candidate_lines:
            row = quant_by_key.get((line.product_id.id, line.location_id.id, line.lot_id.id))
            if row:
                line.imei = row['imei']
                line.imei2 = row['imei2']

    def write(self, vals):
        """Override to propagate country fields to quants and validate quant matches"""
        # Validate that quant matches country fields if quant_id is being set
        if 'quant_id' in vals and vals['quant_id']:
            for line in self:
                quant = self.env['stock.quant'].browse(vals['quant_id'])
                # Use country from vals first (so same-write update of quant + country passes), then line/move
                specs_made = vals.get('specs_made') and self.env['res.country'].browse(vals['specs_made'])
                if not specs_made:
                    specs_made = line.specs_made or (line.move_id and line.move_id.specs_made)
                made_country = vals.get('made_country') and self.env['res.country'].browse(vals['made_country'])
                if not made_country:
                    made_country = line.made_country or (line.move_id and line.move_id.made_country)
                # Compare ids for consistency
                specs_made_id = specs_made.id if specs_made else None
                made_country_id = made_country.id if made_country else None

                # if specs_made_id and quant.specs_made and quant.specs_made.id != specs_made_id:
                #     raise ValidationError(_('The selected quant has a different "Spec Made For" (%s) than required (%s).') %
                #                         (quant.specs_made.name, specs_made.name))
                # if made_country_id and quant.made_country and quant.made_country.id != made_country_id:
                #     raise ValidationError(_('The selected quant has a different "Made In" (%s) than required (%s).') %
                #                         (quant.made_country.name, made_country.name))
        
        res = super().write(vals)

        # When made_in_country_id is directly set on a move line, propagate up to picking header.
        if 'made_in_country_id' in vals and vals['made_in_country_id']:
            for line in self:
                if line.move_id:
                    line.move_id.with_context(skip_line_cascade=True).write(
                        {'made_in_country_id': vals['made_in_country_id']}
                    )
                    picking = line.move_id.picking_id
                    if picking and not picking.made_country:
                        picking.sudo().write({'made_country': vals['made_in_country_id']})

        # When lot_id is assigned (by Odoo's reservation engine or manually), auto-fill
        # made_in_country_id / made_country / specs_made on outgoing delivery lines from the matching quant.
        if 'lot_id' in vals and vals['lot_id']:
            for line in self:
                if (not line.made_in_country_id
                        and line.move_id
                        and line.move_id.picking_id.picking_type_id.code == 'outgoing'):
                    quant = self.env['stock.quant'].search([
                        ('product_id', '=', line.product_id.id),
                        ('lot_id', '=', line.lot_id.id),
                        ('location_id', '=', line.location_id.id),
                        ('made_country', '!=', False),
                    ], limit=1)
                    if not quant:
                        quant = self.env['stock.quant'].search([
                            ('product_id', '=', line.product_id.id),
                            ('lot_id', '=', line.lot_id.id),
                            ('made_country', '!=', False),
                        ], limit=1)
                    if quant and quant.specs_made and not line.specs_made:
                        line.specs_made = quant.specs_made.id
                    if quant and quant.made_country:
                        line.made_country = quant.made_country.id
                        line.made_in_country_id = quant.made_country.id
                        if line.move_id:
                            line.move_id.made_in_country_id = quant.made_country.id
                            picking = line.move_id.picking_id
                            if picking and not picking.made_country:
                                picking.sudo().write({'made_country': quant.made_country.id})

        # When move line is done, update related quants with country fields
        if 'state' in vals and vals['state'] == 'done':
            for line in self:
                if line.specs_made or line.made_country:
                    # Find quants created from this move line
                    quants = self.env['stock.quant'].search([
                        ('product_id', '=', line.product_id.id),
                        ('location_id', '=', line.location_dest_id.id),
                        ('lot_id', '=', line.lot_id.id if line.lot_id else False),
                    ])
                    if quants:
                        update_vals = {}
                        if line.specs_made:
                            update_vals['specs_made'] = line.specs_made.id
                        if line.made_country:
                            update_vals['made_country'] = line.made_country.id
                        if update_vals:
                            quants.write(update_vals)
        return res

    def _prepare_new_lot_vals(self):
        """Scope new stock.lot records to the move line's company when product.company_id is unset (shared multi-company products)."""
        vals = super()._prepare_new_lot_vals()
        if not vals.get('company_id') and not self.product_id.company_id:
            company = self.company_id or (self.move_id and self.move_id.company_id) or self.env.company
            if company:
                vals['company_id'] = company.id
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        # Validate quants match country fields before creating
        for vals in vals_list:
            if vals.get('quant_id'):
                quant = self.env['stock.quant'].browse(vals['quant_id'])
                # Get country fields from move if available
                move_id = vals.get('move_id')
                specs_made = None
                made_country = None
                if move_id:
                    move = self.env['stock.move'].browse(move_id)
                    specs_made = move.specs_made
                    made_country = move.made_country
                
                # Also check if set directly in vals
                if vals.get('specs_made'):
                    specs_made = self.env['res.country'].browse(vals['specs_made'])
                if vals.get('made_country'):
                    made_country = self.env['res.country'].browse(vals['made_country'])
                
                # Validate quant matches
                # if specs_made and quant.specs_made and quant.specs_made.id != specs_made.id:
                #     raise ValidationError(_('The selected quant has a different "Spec Made For" (%s) than required (%s).') %
                #                         (quant.specs_made.name, specs_made.name))
                # if made_country and quant.made_country and quant.made_country.id != made_country.id:
                #     raise ValidationError(_('The selected quant has a different "Made In" (%s) than required (%s).') %
                #                         (quant.made_country.name, made_country.name))
        
        move_lines = super().create(vals_list)
        for line in move_lines:
            # Propagate country fields from move to move line if not already set
            if line.move_id:
                if not line.specs_made and line.move_id.specs_made:
                    line.specs_made = line.move_id.specs_made.id
                if not line.made_country and line.move_id.made_country:
                    line.made_country = line.move_id.made_country.id
                if not line.made_in_country_id and line.made_country:
                    line.made_in_country_id = line.made_country.id
                elif not line.made_country and line.made_in_country_id:
                    line.made_country = line.made_in_country_id.id
                elif not line.made_in_country_id and line.move_id.made_in_country_id:
                    line.made_in_country_id = line.move_id.made_in_country_id.id
                # Populate made_in_country_id / made_country / specs_made for delivery lines from the quant
                if (not line.made_in_country_id
                        and line.lot_id
                        and line.move_id.picking_id.picking_type_id.code == 'outgoing'):
                    quant = self.env['stock.quant'].search([
                        ('product_id', '=', line.product_id.id),
                        ('lot_id', '=', line.lot_id.id),
                        ('made_country', '!=', False),
                    ], limit=1)
                    if quant and quant.specs_made and not line.specs_made:
                        line.specs_made = quant.specs_made.id
                    if quant and quant.made_country:
                        line.made_country = quant.made_country.id
                        line.made_in_country_id = quant.made_country.id
                        if line.move_id:
                            line.move_id.made_in_country_id = quant.made_country.id
                            picking = line.move_id.picking_id
                            if picking and not picking.made_country:
                                picking.sudo().write({'made_country': quant.made_country.id})
        lines_needing_imei = move_lines.filtered(lambda l: l.move_id and not l.imei and l.lot_id)
        if lines_needing_imei:
            product_ids = list({l.product_id.id for l in lines_needing_imei if l.product_id})
            lot_ids = list({l.lot_id.id for l in lines_needing_imei if l.lot_id})
            po_imei_by_key = {}
            chunk_size = 1000
            for i in range(0, len(lot_ids), chunk_size):
                related_moves = self.env['stock.move.line'].search([
                    ('product_id', 'in', product_ids),
                    ('lot_id', 'in', lot_ids[i:i + chunk_size]),
                    ('location_dest_id.usage', '=', 'internal'),
                    ('location_id.usage', '=', 'supplier'),
                ])
                for row in related_moves.read(['product_id', 'lot_id', 'imei', 'imei2'], load=None):
                    key = (row['product_id'], row['lot_id'])
                    if key not in po_imei_by_key:
                        po_imei_by_key[key] = row

            missing_quant_lines = []
            for line in lines_needing_imei:
                po_row = po_imei_by_key.get((line.product_id.id, line.lot_id.id))
                if po_row:
                    line.imei = po_row['imei']
                    line.imei2 = po_row['imei2']
                else:
                    missing_quant_lines.append(line)

            if missing_quant_lines:
                miss_prod_ids = list({l.product_id.id for l in missing_quant_lines if l.product_id})
                miss_loc_ids = list({l.location_id.id for l in missing_quant_lines if l.location_id})
                miss_lot_ids = list({l.lot_id.id for l in missing_quant_lines if l.lot_id})
                quant_imei_by_key = {}
                for i in range(0, len(miss_lot_ids), chunk_size):
                    quants = self.env['stock.quant'].search([
                        ('product_id', 'in', miss_prod_ids),
                        ('lot_id', 'in', miss_lot_ids[i:i + chunk_size]),
                        ('location_id', 'in', miss_loc_ids),
                    ])
                    for row in quants.read(['product_id', 'lot_id', 'location_id', 'imei', 'imei2'], load=None):
                        key = (row['product_id'], row['lot_id'], row['location_id'])
                        if key not in quant_imei_by_key:
                            quant_imei_by_key[key] = row
                for line in missing_quant_lines:
                    q_row = quant_imei_by_key.get((line.product_id.id, line.lot_id.id, line.location_id.id))
                    if q_row:
                        line.imei = q_row['imei']
                        line.imei2 = q_row['imei2']

        return move_lines

    def _validate_imei_lot_on_save(self, vals):
        """Called from create/write to block saving invalid IMEI or duplicate serial/lot."""
        record = self[:1] if self else self.browse()
        imei = vals.get('imei') if 'imei' in vals else (record.imei or None)
        imei2 = vals.get('imei2') if 'imei2' in vals else (record.imei2 or None)
        lot_name = vals.get('lot_name') if 'lot_name' in vals else (record.lot_name or None)

        # Fetch current product ID
        product_id = vals.get('product_id') if isinstance(vals.get('product_id'), int) else (
            record.product_id.id if record else False)

        move = record.move_id or (self.env['stock.move'].browse(vals['move_id']) if vals.get('move_id') else False)
        is_scrap = bool(move and (move.scrapped or move.location_dest_id.scrap_location or move.location_dest_id.usage in ('inventory', 'customer', 'production')))
        is_dest_not_internal = bool(move and move.location_id.usage == 'internal' and move.location_dest_id.usage != 'internal')

        picking_type_code = None
        if move and move.picking_id:
            picking_type_code = move.picking_id.picking_type_id.code
        is_outgoing = (picking_type_code == 'outgoing') or is_scrap or is_dest_not_internal

        if is_scrap or is_dest_not_internal:
            return

        company_id = vals.get('company_id') or (record.company_id.id if record else False) or (move.company_id.id if move else False) or self.env.company.id

        # Validate IMEI 1
        if imei:
            if not imei.isdigit() or len(imei) != 15:
                raise ValidationError(_('IMEI 1 must be a 15-digit number. Got: %s') % imei)

            # Check stock existence and product mismatch
            quant = self.env['stock.quant'].search([
                ('company_id', '=', company_id),
                ('quantity', '>', 0),
                ('location_id.usage', '=', 'internal'),
                '|', ('imei', '=', imei), ('imei2', '=', imei)
            ])

            if is_outgoing:
                if not quant:
                    raise ValidationError(_('IMEI 1 (%s) does not exist in stock.') % imei)
                if product_id and any(q.product_id.id != product_id for q in quant):
                    matched_product = quant[0].product_id.display_name
                    raise ValidationError(
                        _('IMEI 1 (%s) is not valid for this product. It belongs to: %s.') % (imei, matched_product))
            else:
                # Incoming/Internal duplicate checks
                if move and move.picking_id:
                    exist = self.search([
                        ('company_id', '=', company_id),
                        ('imei', '=', imei),
                        ('id', 'not in', self.ids),
                        ('picking_id', '=', move.picking_id.id)
                    ], limit=1)
                    if exist:
                        raise ValidationError(_('IMEI 1 (%s) is already used in another line of this receipt.') % imei)
                if record.lot_id:
                    quant = quant.filtered(lambda q: q.lot_id.id != record.lot_id.id)
                if quant:
                    raise ValidationError(_('IMEI 1 (%s) is already allocated in stock.') % imei)

        # Validate IMEI 2
        if imei2:
            if not imei2.isdigit() or len(imei2) != 15:
                raise ValidationError(_('IMEI 2 must be a 15-digit number. Got: %s') % imei2)

            # Check stock existence and product mismatch
            quant = self.env['stock.quant'].search([
                ('company_id', '=', company_id),
                ('quantity', '>', 0),
                ('location_id.usage', '=', 'internal'),
                '|', ('imei', '=', imei2), ('imei2', '=', imei2)
            ])

            if is_outgoing:
                if not quant:
                    raise ValidationError(_('IMEI 2 (%s) does not exist in stock.') % imei2)
                if product_id and any(q.product_id.id != product_id for q in quant):
                    matched_product = quant[0].product_id.display_name
                    raise ValidationError(
                        _('IMEI 2 (%s) is not valid for this product. It belongs to: %s.') % (imei2, matched_product))
            else:
                # Incoming/Internal duplicate checks
                if move and move.picking_id:
                    exist = self.search([
                        ('company_id', '=', company_id),
                        ('imei2', '=', imei2),
                        ('id', 'not in', self.ids),
                        ('picking_id', '=', move.picking_id.id)
                    ], limit=1)
                    if exist:
                        raise ValidationError(_('IMEI 2 (%s) is already used in another line of this receipt.') % imei2)
                if record.lot_id:
                    quant = quant.filtered(lambda q: q.lot_id.id != record.lot_id.id)
                if quant:
                    raise ValidationError(_('IMEI 2 (%s) is already allocated in stock.') % imei2)

        # IMEI 1 and IMEI 2 must differ (except Samsung/OnePlus)
        if imei and imei2 and imei == imei2:
            product = self.env['product.product'].browse(product_id) if product_id else self.env['product.product']
            brand_name = (product.product_tmpl_id.brand_id.name or '').lower() if product else ''
            if brand_name not in ('samsung', 'oneplus'):
                raise ValidationError(_('IMEI 1 and IMEI 2 must be different.'))

        # Validate Serial/Lot number
        if lot_name and not is_outgoing:
            quant = self.env['stock.quant'].search([
                ('company_id', '=', company_id),
                ('quantity', '>', 0),
                ('location_id.usage', '=', 'internal'),
                ('lot_id.name', '=', lot_name)
            ])
            if record.lot_id:
                quant = quant.filtered(lambda q: q.lot_id.id != record.lot_id.id)
            if quant:
                raise ValidationError(_('Serial number (%s) is already used in another stock item.') % lot_name)
            if move and move.picking_id:
                exist = self.search([
                    ('company_id', '=', company_id),
                    ('lot_name', '=', lot_name),
                    ('id', 'not in', self.ids),
                    ('picking_id', '=', move.picking_id.id)
                ], limit=1)
                if exist:
                    raise ValidationError(_('Serial number (%s) is already used in another line of this receipt.') % lot_name)

    def _ks_is_outgoing_or_scrap_move(self, move):
        """Return (is_outgoing, is_scrap, is_dest_not_internal) for a stock.move."""
        is_scrap = bool(move and (
            move.scrapped
            or move.location_dest_id.scrap_location
            or move.location_dest_id.usage in ('inventory', 'customer', 'production')
        ))
        is_dest_not_internal = bool(
            move and move.location_id.usage == 'internal' and move.location_dest_id.usage != 'internal'
        )
        picking_type_code = move.picking_id.picking_type_id.code if (move and move.picking_id) else None
        is_outgoing = (picking_type_code == 'outgoing') or is_scrap or is_dest_not_internal
        return is_outgoing, is_scrap, is_dest_not_internal

    def _ks_fetch_imei_serial_conflicts(self, company_id, imeis=None, lot_names=None, picking_ids=None):
        """Batch-fetch active internal stock.quant and stock.move.line rows for IMEI/serial checks."""
        imeis = list(dict.fromkeys(v for v in (imeis or []) if v))
        lot_names = list(dict.fromkeys(v for v in (lot_names or []) if v))
        picking_ids = list(dict.fromkeys(v for v in (picking_ids or []) if v))

        StockQuant = self.env['stock.quant']
        StockLot = self.env['stock.lot'].sudo()
        MoveLine = self.env['stock.move.line']
        chunk_size = 1000

        quants_by_imei = defaultdict(list)
        if imeis:
            base_q_domain = [
                ('company_id', '=', company_id),
                ('quantity', '>', 0),
                ('location_id.usage', '=', 'internal'),
            ]
            matched_quants = StockQuant.browse()
            for i in range(0, len(imeis), chunk_size):
                chunk = imeis[i:i + chunk_size]
                matched_quants |= StockQuant.search(base_q_domain + [('imei', 'in', chunk)])
                matched_quants |= StockQuant.search(base_q_domain + [('imei2', 'in', chunk)])
            if matched_quants:
                q_rows = matched_quants.read(['product_id', 'lot_id', 'imei', 'imei2'], load=None)
                q_lot_ids = list({r['lot_id'] for r in q_rows if r['lot_id']})
                lot_name_map = {}
                if q_lot_ids:
                    for lr in StockLot.browse(q_lot_ids).read(['name'], load=None):
                        lot_name_map[lr['id']] = lr['name']
                for r in q_rows:
                    r['lot_name'] = lot_name_map.get(r['lot_id']) if r['lot_id'] else False
                    if r['imei']:
                        quants_by_imei[r['imei']].append(r)
                    if r['imei2'] and r['imei2'] != r['imei']:
                        quants_by_imei[r['imei2']].append(r)

        quants_by_lot_name = defaultdict(list)
        if lot_names:
            lot_ids = []
            lot_name_map = {}
            for i in range(0, len(lot_names), chunk_size):
                lots = StockLot.search([('name', 'in', lot_names[i:i + chunk_size])])
                for lr in lots.read(['name'], load=None):
                    lot_ids.append(lr['id'])
                    lot_name_map[lr['id']] = lr['name']
            if lot_ids:
                for i in range(0, len(lot_ids), chunk_size):
                    quants = StockQuant.search([
                        ('company_id', '=', company_id),
                        ('quantity', '>', 0),
                        ('location_id.usage', '=', 'internal'),
                        ('lot_id', 'in', lot_ids[i:i + chunk_size]),
                    ])
                    for r in quants.read(['lot_id'], load=None):
                        lname = lot_name_map.get(r['lot_id'])
                        if lname:
                            quants_by_lot_name[lname].append(r['lot_id'])

        lines_by_imei1 = defaultdict(list)
        lines_by_imei2 = defaultdict(list)
        lines_by_lot_name = defaultdict(list)
        if picking_ids and (imeis or lot_names):
            base_ml_domain = [
                ('company_id', '=', company_id),
                ('picking_id', 'in', picking_ids),
            ]
            matched_mls = MoveLine.browse()
            for i in range(0, len(imeis), chunk_size):
                chunk = imeis[i:i + chunk_size]
                matched_mls |= MoveLine.search(base_ml_domain + [('imei', 'in', chunk)])
                matched_mls |= MoveLine.search(base_ml_domain + [('imei2', 'in', chunk)])
            for i in range(0, len(lot_names), chunk_size):
                chunk = lot_names[i:i + chunk_size]
                matched_mls |= MoveLine.search(base_ml_domain + [('lot_name', 'in', chunk)])
            if matched_mls:
                ml_rows = matched_mls.read(['picking_id', 'imei', 'imei2', 'lot_id', 'lot_name'], load=None)
                ml_lot_ids = list({r['lot_id'] for r in ml_rows if r['lot_id']})
                ml_lot_name_map = {}
                if ml_lot_ids:
                    for lr in StockLot.browse(ml_lot_ids).read(['name'], load=None):
                        ml_lot_name_map[lr['id']] = lr['name']
                for r in ml_rows:
                    r['resolved_lot_name'] = r['lot_name'] or (ml_lot_name_map.get(r['lot_id']) if r['lot_id'] else False)
                    if r['imei']:
                        lines_by_imei1[(r['picking_id'], r['imei'])].append(r)
                    if r['imei2']:
                        lines_by_imei2[(r['picking_id'], r['imei2'])].append(r)
                    if r['lot_name']:
                        lines_by_lot_name[(r['picking_id'], r['lot_name'])].append(r)

        return {
            'quants_by_imei': quants_by_imei,
            'quants_by_lot_name': quants_by_lot_name,
            'lines_by_imei1': lines_by_imei1,
            'lines_by_imei2': lines_by_imei2,
            'lines_by_lot_name': lines_by_lot_name,
        }

    def _validate_imei_lot_vals_batch(self, records_vals):
        """Batch equivalent of _validate_imei_lot_on_save for multi-row create."""
        if self.env.context.get('skip_imei_lot_validation'):
            return

        move_ids = list({v['move_id'] for v in records_vals if v.get('move_id')})
        moves_by_id = {}
        if move_ids:
            moves = self.env['stock.move'].browse(move_ids)
            moves.fetch(['picking_id', 'scrapped', 'location_id', 'location_dest_id', 'company_id'])
            moves_by_id = {m.id: m for m in moves}

        product_ids = list({v['product_id'] for v in records_vals if isinstance(v.get('product_id'), int)})
        brand_by_prod = {}
        prod_name_by_id = {}
        if product_ids:
            products = self.env['product.product'].browse(product_ids)
            products.fetch(['product_tmpl_id', 'display_name'])
            for p in products:
                brand_by_prod[p.id] = (p.product_tmpl_id.brand_id.name or '').lower()
                prod_name_by_id[p.id] = p.display_name

        entries_by_company = defaultdict(list)
        seen_in_batch = defaultdict(lambda: {'imei': set(), 'imei2': set(), 'lot': set()})

        for vals in records_vals:
            imei = vals.get('imei') or None
            imei2 = vals.get('imei2') or None
            lot_name = vals.get('lot_name') or None
            if not imei and not imei2 and not lot_name:
                continue

            move = moves_by_id.get(vals.get('move_id'))
            is_outgoing, is_scrap, is_dest_not_internal = self._ks_is_outgoing_or_scrap_move(move)
            if is_scrap or is_dest_not_internal:
                continue

            if imei and (not imei.isdigit() or len(imei) != 15):
                raise ValidationError(_('IMEI 1 must be a 15-digit number. Got: %s') % imei)
            if imei2 and (not imei2.isdigit() or len(imei2) != 15):
                raise ValidationError(_('IMEI 2 must be a 15-digit number. Got: %s') % imei2)

            product_id = vals.get('product_id') if isinstance(vals.get('product_id'), int) else False
            if imei and imei2 and imei == imei2:
                if brand_by_prod.get(product_id, '') not in ('samsung', 'oneplus'):
                    raise ValidationError(_('IMEI 1 and IMEI 2 must be different.'))

            company_id = vals.get('company_id') or (move.company_id.id if move else False) or self.env.company.id
            picking_id = move.picking_id.id if (move and move.picking_id) else False

            if not is_outgoing and picking_id:
                bkey = (company_id, picking_id)
                if imei:
                    if imei in seen_in_batch[bkey]['imei']:
                        raise ValidationError(_('IMEI 1 (%s) is already used in another line of this receipt.') % imei)
                    seen_in_batch[bkey]['imei'].add(imei)
                if imei2:
                    if imei2 in seen_in_batch[bkey]['imei2']:
                        raise ValidationError(_('IMEI 2 (%s) is already used in another line of this receipt.') % imei2)
                    seen_in_batch[bkey]['imei2'].add(imei2)
                if lot_name:
                    if lot_name in seen_in_batch[bkey]['lot']:
                        raise ValidationError(_('Serial number (%s) is already used in another line of this receipt.') % lot_name)
                    seen_in_batch[bkey]['lot'].add(lot_name)

            val_lot_id = vals.get('lot_id') if isinstance(vals.get('lot_id'), int) else False
            entries_by_company[company_id].append((imei, imei2, lot_name, product_id, val_lot_id, is_outgoing, picking_id))

        for company_id, entries in entries_by_company.items():
            imeis = set()
            lot_names = set()
            picking_ids = set()
            for imei, imei2, lot_name, _pid, _lid, is_out, picking_id in entries:
                if imei:
                    imeis.add(imei)
                if imei2:
                    imeis.add(imei2)
                if lot_name and not is_out:
                    lot_names.add(lot_name)
                if picking_id and not is_out:
                    picking_ids.add(picking_id)

            conflicts = self._ks_fetch_imei_serial_conflicts(
                company_id, imeis=imeis, lot_names=lot_names, picking_ids=picking_ids
            )
            q_by_imei = conflicts['quants_by_imei']
            q_by_lot = conflicts['quants_by_lot_name']
            l_by_imei1 = conflicts['lines_by_imei1']
            l_by_imei2 = conflicts['lines_by_imei2']
            l_by_lot = conflicts['lines_by_lot_name']

            for imei, imei2, lot_name, product_id, val_lot_id, is_out, picking_id in entries:
                if imei:
                    quants = [q for q in q_by_imei.get(imei, []) if not val_lot_id or q['lot_id'] != val_lot_id]
                    if is_out:
                        if not quants:
                            raise ValidationError(_('IMEI 1 (%s) does not exist in stock.') % imei)
                        if product_id and any(q['product_id'] != product_id for q in quants):
                            matched_prod = self.env['product.product'].browse(quants[0]['product_id']).display_name
                            raise ValidationError(
                                _('IMEI 1 (%s) is not valid for this product. It belongs to: %s.') % (imei, matched_prod))
                    else:
                        if picking_id and l_by_imei1.get((picking_id, imei)):
                            raise ValidationError(_('IMEI 1 (%s) is already used in another line of this receipt.') % imei)
                        if quants:
                            raise ValidationError(_('IMEI 1 (%s) is already allocated in stock.') % imei)
                if imei2:
                    quants = [q for q in q_by_imei.get(imei2, []) if not val_lot_id or q['lot_id'] != val_lot_id]
                    if is_out:
                        if not quants:
                            raise ValidationError(_('IMEI 2 (%s) does not exist in stock.') % imei2)
                        if product_id and any(q['product_id'] != product_id for q in quants):
                            matched_prod = self.env['product.product'].browse(quants[0]['product_id']).display_name
                            raise ValidationError(
                                _('IMEI 2 (%s) is not valid for this product. It belongs to: %s.') % (imei2, matched_prod))
                    else:
                        if picking_id and l_by_imei2.get((picking_id, imei2)):
                            raise ValidationError(_('IMEI 2 (%s) is already used in another line of this receipt.') % imei2)
                        if quants:
                            raise ValidationError(_('IMEI 2 (%s) is already allocated in stock.') % imei2)
                if lot_name and not is_out:
                    q_lots = [lid for lid in q_by_lot.get(lot_name, []) if not val_lot_id or lid != val_lot_id]
                    if q_lots:
                        raise ValidationError(_('Serial number (%s) is already used in another stock item.') % lot_name)
                    if picking_id and l_by_lot.get((picking_id, lot_name)):
                        raise ValidationError(_('Serial number (%s) is already used in another line of this receipt.') % lot_name)

    def _validate_imei_lot_records_batch(self):
        """Batch equivalent of _validate_imei_lot_on_save for existing stock.move.line records."""
        if self.env.context.get('skip_imei_lot_validation') or not self:
            return
        if len(self) > 1:
            self.fetch(['imei', 'imei2', 'lot_name', 'lot_id', 'product_id', 'company_id', 'move_id'])

        entries_by_company = defaultdict(list)
        for record in self:
            if not (record.imei or record.imei2 or record.lot_name):
                continue
            move = record.move_id
            is_outgoing, is_scrap, is_dest_not_internal = self._ks_is_outgoing_or_scrap_move(move)
            if is_scrap or is_dest_not_internal:
                continue
            if record.imei and (not record.imei.isdigit() or len(record.imei) != 15):
                raise ValidationError(_('IMEI 1 must be a 15-digit number. Got: %s') % record.imei)
            if record.imei2 and (not record.imei2.isdigit() or len(record.imei2) != 15):
                raise ValidationError(_('IMEI 2 must be a 15-digit number. Got: %s') % record.imei2)
            if record.imei and record.imei2 and record.imei == record.imei2:
                brand_name = (record.product_id.product_tmpl_id.brand_id.name or '').lower() if record.product_id else ''
                if brand_name not in ('samsung', 'oneplus'):
                    raise ValidationError(_('IMEI 1 and IMEI 2 must be different.'))
            company_id = record.company_id.id or (move.company_id.id if move else False) or self.env.company.id
            picking_id = move.picking_id.id if (move and move.picking_id) else False
            entries_by_company[company_id].append((record, is_outgoing, picking_id))

        for company_id, entries in entries_by_company.items():
            imeis = set()
            lot_names = set()
            picking_ids = set()
            for record, is_out, picking_id in entries:
                if record.imei:
                    imeis.add(record.imei)
                if record.imei2:
                    imeis.add(record.imei2)
                if record.lot_name and not is_out:
                    lot_names.add(record.lot_name)
                if picking_id and not is_out:
                    picking_ids.add(picking_id)

            conflicts = self._ks_fetch_imei_serial_conflicts(
                company_id, imeis=imeis, lot_names=lot_names, picking_ids=picking_ids
            )
            q_by_imei = conflicts['quants_by_imei']
            q_by_lot = conflicts['quants_by_lot_name']
            l_by_imei1 = conflicts['lines_by_imei1']
            l_by_imei2 = conflicts['lines_by_imei2']
            l_by_lot = conflicts['lines_by_lot_name']

            for record, is_out, picking_id in entries:
                rec_lot_id = record.lot_id.id if record.lot_id else False
                if record.imei:
                    quants = [q for q in q_by_imei.get(record.imei, []) if not rec_lot_id or q['lot_id'] != rec_lot_id]
                    if is_out:
                        if not quants:
                            raise ValidationError(_('IMEI 1 (%s) does not exist in stock.') % record.imei)
                        if record.product_id and any(q['product_id'] != record.product_id.id for q in quants):
                            matched_prod = self.env['product.product'].browse(quants[0]['product_id']).display_name
                            raise ValidationError(
                                _('IMEI 1 (%s) is not valid for this product. It belongs to: %s.') % (record.imei, matched_prod))
                    else:
                        if picking_id and any(r['id'] != record.id for r in l_by_imei1.get((picking_id, record.imei), [])):
                            raise ValidationError(_('IMEI 1 (%s) is already used in another line of this receipt.') % record.imei)
                        if quants:
                            raise ValidationError(_('IMEI 1 (%s) is already allocated in stock.') % record.imei)
                if record.imei2:
                    quants = [q for q in q_by_imei.get(record.imei2, []) if not rec_lot_id or q['lot_id'] != rec_lot_id]
                    if is_out:
                        if not quants:
                            raise ValidationError(_('IMEI 2 (%s) does not exist in stock.') % record.imei2)
                        if record.product_id and any(q['product_id'] != record.product_id.id for q in quants):
                            matched_prod = self.env['product.product'].browse(quants[0]['product_id']).display_name
                            raise ValidationError(
                                _('IMEI 2 (%s) is not valid for this product. It belongs to: %s.') % (record.imei2, matched_prod))
                    else:
                        if picking_id and any(r['id'] != record.id for r in l_by_imei2.get((picking_id, record.imei2), [])):
                            raise ValidationError(_('IMEI 2 (%s) is already used in another line of this receipt.') % record.imei2)
                        if quants:
                            raise ValidationError(_('IMEI 2 (%s) is already allocated in stock.') % record.imei2)
                if record.lot_name and not is_out:
                    q_lots = [lid for lid in q_by_lot.get(record.lot_name, []) if not rec_lot_id or lid != rec_lot_id]
                    if q_lots:
                        raise ValidationError(_('Serial number (%s) is already used in another stock item.') % record.lot_name)
                    if picking_id and any(r['id'] != record.id for r in l_by_lot.get((picking_id, record.lot_name), [])):
                        raise ValidationError(_('Serial number (%s) is already used in another line of this receipt.') % record.lot_name)

    def create(self, vals_list):
        records_vals = [vals_list] if isinstance(vals_list, dict) else vals_list
        if len(records_vals) > 1:
            self._validate_imei_lot_vals_batch(records_vals)
        else:
            for vals in records_vals:
                self._validate_imei_lot_on_save(vals)
        return super().create(vals_list)

    def write(self, vals):
        if any(f in vals for f in ('imei', 'imei2', 'lot_name')):
            for record in self:
                record._validate_imei_lot_on_save(vals)
        return super().write(vals)

    def validate_imei_and_serial_number(self):
        if not self:
            return
        if len(self) > 1:
            self.fetch([
                'quantity', 'imei', 'imei2', 'lot_name', 'lot_id',
                'product_id', 'company_id', 'move_id',
            ])

        entries_by_company = defaultdict(list)
        for record in self:
            qty = getattr(record, 'quantity', 0.0) or getattr(record, 'qty_done', 0.0)
            if qty <= 0:
                continue

            move = record.move_id
            is_outgoing, is_scrap, _is_dest_not_internal = self._ks_is_outgoing_or_scrap_move(move)
            if is_outgoing or is_scrap:
                continue

            is_dual_mandatory = bool(
                move.show_IMEI_field2 and getattr(move, 'is_dual_sim_mandatory', True)
            )

            # 1. Ensure IMEIs are not empty
            if is_dual_mandatory:
                if not record.imei or not record.imei2:
                    raise ValidationError(_('Please enter both IMEI numbers.'))
            elif move.show_IMEI_field:
                if not record.imei:
                    raise ValidationError(_('Please enter IMEI number.'))

            # 2. Validate IMEI format (15 digit number)
            if is_dual_mandatory:
                if not record.imei or not record.imei.isdigit() or len(record.imei) != 15 or not record.imei2 or not record.imei2.isdigit() or len(
                        record.imei2) != 15:
                    raise ValidationError(_('IMEI number must be a 15-digit number.'))
            elif move.show_IMEI_field:
                if not record.imei.isdigit() or len(record.imei) != 15:
                    raise ValidationError(_('IMEI number must be a 15-digit number.'))
                if record.imei2 and (not record.imei2.isdigit() or len(record.imei2) != 15):
                    raise ValidationError(_('IMEI 2 number must be a 15-digit number.'))

            if is_dual_mandatory:
                brand_record = record.sudo().product_id.product_tmpl_id.brand_id
                brand_name = brand_record.name if brand_record else ''
                if not (brand_name and brand_name.lower() in ('samsung', 'oneplus')) and (record.imei == record.imei2):
                    raise ValidationError(
                        f"Both IMEI numbers must be different for product '{record.sudo().product_id.product_tmpl_id.name}'")

            company_id = record.company_id.id or (move.company_id.id if move else False) or self.env.company.id
            picking_id = move.picking_id.id if (move and move.picking_id) else False
            entries_by_company[company_id].append((record, move, picking_id, is_dual_mandatory))

        for company_id, entries in entries_by_company.items():
            imeis = set()
            lot_names = set()
            picking_ids = set()
            for record, move, picking_id, is_dual_mandatory in entries:
                if is_dual_mandatory or move.show_IMEI_field:
                    if record.imei:
                        imeis.add(record.imei)
                    if record.imei2:
                        imeis.add(record.imei2)
                if record.lot_name:
                    lot_names.add(record.lot_name)
                if picking_id:
                    picking_ids.add(picking_id)

            conflicts = self._ks_fetch_imei_serial_conflicts(
                company_id, imeis=imeis, lot_names=lot_names, picking_ids=picking_ids
            )
            q_by_imei = conflicts['quants_by_imei']
            q_by_lot = conflicts['quants_by_lot_name']
            l_by_imei1 = conflicts['lines_by_imei1']
            l_by_imei2 = conflicts['lines_by_imei2']
            l_by_lot = conflicts['lines_by_lot_name']

            def _line_conflict(rows, rec, lot_str):
                rec_lot_id = rec.lot_id.id if rec.lot_id else False
                for r in rows:
                    if r['id'] == rec.id:
                        continue
                    if rec_lot_id and r['lot_id'] == rec_lot_id:
                        continue
                    if lot_str and r['resolved_lot_name'] == lot_str:
                        continue
                    return True
                return False

            def _quant_conflict(rows, rec):
                rec_lot_id = rec.lot_id.id if rec.lot_id else False
                for q in rows:
                    if rec_lot_id and q['lot_id'] == rec_lot_id:
                        continue
                    return True
                return False

            for record, move, picking_id, is_dual_mandatory in entries:
                lot_str = record.lot_name or (record.lot_id and record.lot_id.name)
                if picking_id:
                    if is_dual_mandatory:
                        if _line_conflict(l_by_imei1.get((picking_id, record.imei), []), record, None):
                            raise ValidationError(
                                _('IMEI number must be unique, the IMEI number(%s) is already used in another line of this receipt.' % record.imei))
                        if _line_conflict(l_by_imei2.get((picking_id, record.imei2), []), record, None):
                            raise ValidationError(
                                _('IMEI number must be unique, the IMEI number(%s) is already used in another line of this receipt.' % record.imei2))
                        if _line_conflict(l_by_imei1.get((picking_id, record.imei2), []), record, None):
                            raise ValidationError(
                                _('IMEI number must be unique, the IMEI number(%s) is already used in another line of this receipt.' % record.imei2))
                        if _line_conflict(l_by_imei2.get((picking_id, record.imei), []), record, None):
                            raise ValidationError(
                                _('IMEI number must be unique, the IMEI number(%s) is already used in another line of this receipt.' % record.imei))
                    elif move.show_IMEI_field:
                        if _line_conflict(l_by_imei1.get((picking_id, record.imei), []), record, None):
                            raise ValidationError(
                                _('IMEI number must be unique, the IMEI number(%s) is already used in another line of this receipt.' % record.imei))
                        if record.imei2:
                            if _line_conflict(l_by_imei2.get((picking_id, record.imei2), []), record, None):
                                raise ValidationError(
                                    _('IMEI number must be unique, the IMEI number(%s) is already used in another line of this receipt.' % record.imei2))
                            if _line_conflict(l_by_imei1.get((picking_id, record.imei2), []), record, None):
                                raise ValidationError(
                                    _('IMEI number must be unique, the IMEI number(%s) is already used in another line of this receipt.' % record.imei2))

                if is_dual_mandatory:
                    if _quant_conflict(q_by_imei.get(record.imei, []), record):
                        raise ValidationError(
                            _('IMEI number must be unique, the IMEI number(%s) is already used in another stock item.' % record.imei))
                    if _quant_conflict(q_by_imei.get(record.imei2, []), record):
                        raise ValidationError(
                            _('IMEI number must be unique, the IMEI number(%s) is already used in another stock item.' % record.imei2))
                elif move.show_IMEI_field:
                    if _quant_conflict(q_by_imei.get(record.imei, []), record):
                        raise ValidationError(
                            _('IMEI number must be unique, the IMEI number(%s) is already used in another stock item.' % record.imei))
                    if record.imei2 and _quant_conflict(q_by_imei.get(record.imei2, []), record):
                        raise ValidationError(
                            _('IMEI number must be unique, the IMEI number(%s) is already used in another stock item.' % record.imei2))

                if record.lot_name:
                    rec_lot_id = record.lot_id.id if record.lot_id else False
                    if any((not rec_lot_id or lid != rec_lot_id) for lid in q_by_lot.get(record.lot_name, [])):
                        raise ValidationError(
                            _('Serial number (%s) is already used in another stock item.') % record.lot_name)
                    if picking_id and any(r['id'] != record.id for r in l_by_lot.get((picking_id, record.lot_name), [])):
                        raise ValidationError(
                            _('Serial number (%s) is already used in another line of this receipt.') % record.lot_name)

    @api.constrains('imei', 'imei2')
    def _constrains_validate_imei(self):
        if self.env.context.get('skip_imei_lot_validation') or not self:
            return
        if len(self) > 1:
            self.fetch(['imei', 'imei2', 'lot_id', 'product_id', 'company_id', 'move_id'])

        entries_by_company = defaultdict(list)
        for record in self:
            move = record.move_id
            if not move:
                continue
            is_outgoing, is_scrap, _ = self._ks_is_outgoing_or_scrap_move(move)
            if is_outgoing or is_scrap:
                continue
            if move.show_IMEI_field2:
                if record.imei and (not record.imei.isdigit() or len(record.imei) != 15):
                    raise ValidationError(_('IMEI 1 must be a 15-digit number.'))
                if record.imei2 and (not record.imei2.isdigit() or len(record.imei2) != 15):
                    raise ValidationError(_('IMEI 2 must be a 15-digit number.'))
                if record.imei and record.imei2 and record.imei == record.imei2:
                    brand_name = (record.product_id.product_tmpl_id.brand_id.name or '').lower()
                    if brand_name not in ('samsung', 'oneplus'):
                        raise ValidationError(_('IMEI 1 and IMEI 2 must be different.'))
            elif move.show_IMEI_field:
                if record.imei and (not record.imei.isdigit() or len(record.imei) != 15):
                    raise ValidationError(_('IMEI must be a 15-digit number.'))
            else:
                continue

            if not record.imei and not record.imei2:
                continue
            company_id = record.company_id.id or move.company_id.id or self.env.company.id
            picking_id = move.picking_id.id if move.picking_id else False
            entries_by_company[company_id].append((record, move, picking_id))

        for company_id, entries in entries_by_company.items():
            imeis = set()
            picking_ids = set()
            for record, move, picking_id in entries:
                if record.imei:
                    imeis.add(record.imei)
                if move.show_IMEI_field2 and record.imei2:
                    imeis.add(record.imei2)
                if picking_id:
                    picking_ids.add(picking_id)
            conflicts = self._ks_fetch_imei_serial_conflicts(company_id, imeis=imeis, picking_ids=picking_ids)
            q_by_imei = conflicts['quants_by_imei']
            l_by_imei1 = conflicts['lines_by_imei1']
            l_by_imei2 = conflicts['lines_by_imei2']

            for record, move, picking_id in entries:
                rec_lot_id = record.lot_id.id if record.lot_id else False
                if move.show_IMEI_field2:
                    if record.imei:
                        if picking_id and any(r['id'] != record.id for r in l_by_imei1.get((picking_id, record.imei), [])):
                            raise ValidationError(_('IMEI 1 (%s) is already used in another line of this receipt.') % record.imei)
                        if any((not rec_lot_id or q['lot_id'] != rec_lot_id) for q in q_by_imei.get(record.imei, [])):
                            raise ValidationError(_('IMEI 1 (%s) is already used in stock.') % record.imei)
                    if record.imei2:
                        if picking_id and any(r['id'] != record.id for r in l_by_imei2.get((picking_id, record.imei2), [])):
                            raise ValidationError(_('IMEI 2 (%s) is already used in another line of this receipt.') % record.imei2)
                        if any((not rec_lot_id or q['lot_id'] != rec_lot_id) for q in q_by_imei.get(record.imei2, [])):
                            raise ValidationError(_('IMEI 2 (%s) is already used in stock.') % record.imei2)
                elif move.show_IMEI_field and record.imei:
                    if picking_id and any(r['id'] != record.id for r in l_by_imei1.get((picking_id, record.imei), [])):
                        raise ValidationError(_('IMEI (%s) is already used in another line of this receipt.') % record.imei)
                    if any((not rec_lot_id or q['lot_id'] != rec_lot_id) for q in q_by_imei.get(record.imei, [])):
                        raise ValidationError(_('IMEI (%s) is already used in stock.') % record.imei)

    @api.constrains('lot_name')
    def _constrains_validate_lot_name(self):
        if self.env.context.get('skip_imei_lot_validation') or not self:
            return
        if len(self) > 1:
            self.fetch(['lot_name', 'lot_id', 'company_id', 'move_id'])

        entries_by_company = defaultdict(list)
        for record in self:
            if not record.lot_name:
                continue
            move = record.move_id
            is_outgoing, is_scrap, _ = self._ks_is_outgoing_or_scrap_move(move)
            if is_outgoing or is_scrap:
                continue
            company_id = record.company_id.id or (move.company_id.id if move else False) or self.env.company.id
            picking_id = move.picking_id.id if (move and move.picking_id) else False
            entries_by_company[company_id].append((record, picking_id))

        for company_id, entries in entries_by_company.items():
            lot_names = {r.lot_name for r, _ in entries}
            picking_ids = {pid for _, pid in entries if pid}
            conflicts = self._ks_fetch_imei_serial_conflicts(company_id, lot_names=lot_names, picking_ids=picking_ids)
            q_by_lot = conflicts['quants_by_lot_name']
            l_by_lot = conflicts['lines_by_lot_name']

            for record, picking_id in entries:
                rec_lot_id = record.lot_id.id if record.lot_id else False
                if any((not rec_lot_id or lid != rec_lot_id) for lid in q_by_lot.get(record.lot_name, [])):
                    raise ValidationError(
                        _('Serial number (%s) is already used in another stock item.') % record.lot_name)
                if picking_id and any(r['id'] != record.id for r in l_by_lot.get((picking_id, record.lot_name), [])):
                    raise ValidationError(
                        _('Serial number (%s) is already used in another saved line.') % record.lot_name)

    def _get_in_memory_sibling_move_lines(self):
        """Helper to collect all sibling move lines currently in memory/view context."""
        move_lines = self.env['stock.move.line']
        for record in self:
            if record.move_id:
                move_lines |= record.move_id.move_line_ids
                if hasattr(record.move_id, 'move_line_nosuggest_ids'):
                    move_lines |= record.move_id.move_line_nosuggest_ids
            if record.picking_id:
                move_lines |= record.picking_id.move_line_ids
        return move_lines

    @api.onchange('imei', 'imei2')
    def _onchange_validate_imei(self):
        warning_msgs = []

        picking_type_code = (
            self.move_id.picking_id.picking_type_id.code
            if self.move_id and self.move_id.picking_id else None
        )
        is_outgoing = picking_type_code == 'outgoing'

        move_lines = self._get_in_memory_sibling_move_lines()
        lot_str = (self.lot_name or '').strip() or (self.lot_id and self.lot_id.name)

        # IMEI 1 validations
        if self.imei:
            if not self.imei.isdigit() or len(self.imei) != 15:
                warning_msgs.append(_('IMEI 1 must be a 15-digit number.'))
            elif not is_outgoing:
                # In-memory check
                for line in move_lines:
                    if line == self or (self._origin and (line == self._origin or line._origin == self._origin)):
                        continue
                    if line.imei == self.imei or line.imei2 == self.imei:
                        warning_msgs.append(_('IMEI 1 (%s) is already used in another line item.') % self.imei)
                        break

                exist = self.search([('imei', '=', self.imei), ('id', '!=', self._origin.id if self._origin else self.id)], limit=1)
                if exist and (not self._origin or exist.id != self._origin.id):
                    warning_msgs.append(_('IMEI 1 (%s) is already used in another stock line.') % self.imei)
                quant_exist = self.env['stock.quant'].search([
                    '|', ('imei', '=', self.imei), ('imei2', '=', self.imei)
                ])
                if len(quant_exist) > 1:
                    warning_msgs.append(_('IMEI 1 (%s) is already used in stock.') % self.imei)

        # IMEI 2 validations
        if self.move_id.show_IMEI_field2 and self.imei2:
            if not self.imei2.isdigit() or len(self.imei2) != 15:
                warning_msgs.append(_('IMEI 2 must be a 15-digit number.'))
            elif not is_outgoing:
                # In-memory check
                for line in move_lines:
                    if line == self or (self._origin and (line == self._origin or line._origin == self._origin)):
                        continue
                    if line.imei == self.imei2 or line.imei2 == self.imei2:
                        warning_msgs.append(_('IMEI 2 (%s) is already used in another line item.') % self.imei2)
                        break

                exist = self.search([('imei2', '=', self.imei2), ('id', '!=', self._origin.id if self._origin else self.id)], limit=1)
                if exist and (not self._origin or exist.id != self._origin.id):
                    warning_msgs.append(_('IMEI 2 (%s) is already used in another stock line.') % self.imei2)
                quant_exist = self.env['stock.quant'].search([
                    '|', ('imei', '=', self.imei2), ('imei2', '=', self.imei2)
                ])
                if len(quant_exist) > 1:
                    warning_msgs.append(_('IMEI 2 (%s) is already used in stock.') % self.imei2)

        # IMEI 1 and IMEI 2 must differ (except Samsung/OnePlus)
        if self.move_id.show_IMEI_field2 and self.imei and self.imei2 and self.imei == self.imei2:
            brand_name = (self.product_id.product_tmpl_id.brand_id.name or '').lower()
            if brand_name not in ('samsung', 'oneplus'):
                warning_msgs.append(_('IMEI 1 and IMEI 2 must be different.'))

        if warning_msgs:
            raise ValidationError('\n'.join(warning_msgs))

    @api.onchange('lot_name', 'lot_id')
    def _onchange_validate_lot_name(self):
        lot_str = (self.lot_name or '').strip() or (self.lot_id and self.lot_id.name)
        if not lot_str:
            return

        # 1. Stock quant check FIRST (existing stock item)
        quant_exist = self.env['stock.quant'].search([('lot_id.name', '=', lot_str)])
        if len(quant_exist) > 0:
            raise ValidationError(_('Serial number (%s) is already used in another stock item.') % lot_str)

        # 2. In-memory check against other lines in the same wizard / move / picking
        move_lines = self._get_in_memory_sibling_move_lines()
        for line in move_lines:
            if line == self or (self._origin and (line == self._origin or line._origin == self._origin)):
                continue
            line_lot = (line.lot_name or '').strip() or (line.lot_id and line.lot_id.name)
            if line_lot and line_lot == lot_str:
                raise ValidationError(_('Serial number (%s) is already used in another line item in this wizard.') % lot_str)

        # 3. Database check against saved move lines in DB
        exist = self.search([('id', '!=', self._origin.id if self._origin else self.id), '|', ('lot_name', '=', lot_str), ('lot_id.name', '=', lot_str)], limit=1)
        if exist and (not self._origin or exist.id != self._origin.id):
            raise ValidationError(_('Serial number (%s) is already used in another saved line.') % lot_str)

    def _synchronize_quant(self, quantity, location, action="available", in_date=False, **quants_value):
        """Override to stamp made_country / specs_made onto the destination quant
        immediately after the standard quant move.

        _synchronize_quant is called once per move line during _action_done and is
        the earliest reliable point where the destination quant (whether newly
        created or incremented) already exists in the DB.  We only write when
        moving INTO a location (quantity > 0) so we don't pollute source quants.
        """
        result = super()._synchronize_quant(quantity, location, action=action, in_date=in_date, **quants_value)

        # Only propagate when we are adding stock to the destination (incoming direction)
        if quantity > 0 and not self.env.context.get('skip_sync_quant_country'):
            # Resolution order: line → move.made_country → move.made_in_country_id → picking header
            # made_in_country_id comes from ks_templates stock.move and carries
            # country-of-origin data propagated from PO/SO lines.
            made_country = (
                self.made_country
                or (self.move_id and self.move_id.made_country)
                or (self.move_id and self.move_id.made_in_country_id)
                or (self.move_id and self.move_id.picking_id and self.move_id.picking_id.made_country)
            )
            specs_made = (
                self.specs_made
                or (self.move_id and self.move_id.specs_made)
                or (self.move_id and self.move_id.picking_id and self.move_id.picking_id.specs_made)
            )
            if made_country or specs_made:
                lot = quants_value.get('lot', self.lot_id)
                quants = self.env['stock.quant'].sudo().search([
                    ('product_id', '=', self.product_id.id),
                    ('location_id', '=', location.id),
                    ('lot_id', '=', lot.id if lot else False),
                ])
                if quants:
                    update_vals = {}
                    if made_country:
                        update_vals['made_country'] = made_country.id
                    if specs_made:
                        update_vals['specs_made'] = specs_made.id
                    quants.sudo().write(update_vals)

        return result

    @api.onchange('quant_id')
    def _onchange_quant_id_get_imei(self):
        for line in self:
            if line.quant_id.imei:
                line.imei = line.quant_id.imei
            if line.quant_id.imei2:
                line.imei2 = line.quant_id.imei2
            # Propagate country fields from quant
            if line.quant_id.specs_made:
                line.specs_made = line.quant_id.specs_made.id
            if line.quant_id.made_country:
                line.made_country = line.quant_id.made_country.id
                line.made_in_country_id = line.quant_id.made_country.id
                if line.move_id:
                    line.move_id.made_in_country_id = line.quant_id.made_country.id

    @api.onchange('lot_id')
    def _onchange_lot_id_fill_made_in_country(self):
        """When a Lot/Serial Number is selected on a delivery line, auto-fill
        made_in_country_id / made_country / specs_made from the matching stock.quant
        so the country of origin and spec are immediately visible on the same row."""
        for line in self:
            if not line.lot_id:
                continue
            quant = self.env['stock.quant'].search([
                ('product_id', '=', line.product_id.id),
                ('lot_id', '=', line.lot_id.id),
                ('location_id', '=', line.location_id.id),
                ('made_country', '!=', False),
            ], limit=1)
            if not quant:
                # Fallback: search without location restriction
                quant = self.env['stock.quant'].search([
                    ('product_id', '=', line.product_id.id),
                    ('lot_id', '=', line.lot_id.id),
                    ('made_country', '!=', False),
                ], limit=1)
            if quant and quant.specs_made and not line.specs_made:
                line.specs_made = quant.specs_made.id
            if quant and quant.made_country:
                line.made_country = quant.made_country.id
                line.made_in_country_id = quant.made_country.id
                if line.move_id:
                    line.move_id.made_in_country_id = quant.made_country.id


class StockPickingInherit(models.Model):
    _inherit = 'stock.picking'

    specs_made = fields.Many2one(
        'res.country',
        string='Spec Made For',
        help='Specification made for a specific country.',
        tracking=True
    )

    made_country = fields.Many2one(
        'res.country',
        string='Made In',
        tracking=True,
        help='Country where the product is manufactured',
    )

    def action_open_upload_serials_wizard(self):
        self.ensure_one()
        return {
            'name': _('Upload Serials / Lots and IMEIs (Excel)'),
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking.upload.excel.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_picking_id': self.id,
            },
        }

    def action_download_serials_sample_xlsx(self):
        self.ensure_one()
        wizard = self.env['stock.picking.upload.excel.wizard'].create({
            'picking_id': self.id,
        })
        return wizard.action_download_sample_xlsx()

    @api.model_create_multi
    def create(self, vals_list):
        pickings = super().create(vals_list)
        for picking in pickings:
            if picking.specs_made and picking.made_country and picking.picking_type_id.code == 'outgoing':
                picking._update_move_quantities_by_country_stock()
        return pickings

    def write(self, vals):
        # Prevent changing Spec Made For / Made In once delivery is done (validated)
        if 'specs_made' in vals or 'made_country' in vals:
            if not self.env.context.get('skip_country_validation'):
                done = self.filtered(
                    lambda p: p.state == 'done' and p.picking_type_id.code == 'incoming'
                )
                if done:
                    raise ValidationError(_('You cannot change "Spec Made For" or "Made In" after the receipt has been validated.'))
        res = super().write(vals)
        if 'specs_made' in vals or 'made_country' in vals:
            for picking in self:
                if picking.picking_type_id.code == 'incoming':
                    picking._propagate_country_fields_to_moves()
        return res

    def action_confirm(self):
        """Override to propagate specs_made and made_country to moves and move lines"""
        res = super().action_confirm()
        self._propagate_country_fields_to_moves()
        return res

    def action_assign(self):
        """After reserving stock (assigning lots), sync made_in_country_id from move lines
        up to picking.made_country for outgoing deliveries."""
        res = super().action_assign()
        self._sync_country_from_lines_to_picking()
        return res

    def _sync_country_from_lines_to_picking(self):
        """For outgoing pickings: read made_in_country_id from reserved move lines
        (populated from quants) and set it on the picking header made_country."""
        for picking in self:
            if picking.picking_type_id.code != 'outgoing':
                continue
            country = None
            for move in picking.move_ids:
                for line in move.move_line_ids:
                    if line.made_in_country_id:
                        country = line.made_in_country_id
                        break
                if country:
                    break
            if country:
                # bypass write() validation since picking is not done yet
                picking.sudo().with_context(skip_country_validation=True).write(
                    {'made_country': country.id}
                )

    def _propagate_country_fields_to_moves(self):
        """Propagate specs_made and made_country from picking header to moves and move lines.

        Only fills in blanks — never overwrites a value that was already set at the
        move or move-line level.  This preserves per-line countries (e.g. Anguilla on
        a line when the picking header is India).
        """
        for picking in self:
            if not picking.specs_made and not picking.made_country:
                continue

            if picking.picking_type_id.code == 'incoming':
                # Incoming receipts: picking.made_country → move.made_in_country_id (the visible
                # "Made In" column on the Operations tab lines, from ks_templates stock.move).
                # Also fill move.made_country and move_line.made_country for quant propagation.
                for move in picking.move_ids:
                    move_vals = {}
                    if picking.made_country and not move.made_in_country_id:
                        move_vals['made_in_country_id'] = picking.made_country.id
                    if picking.made_country and not move.made_country:
                        move_vals['made_country'] = picking.made_country.id
                    if picking.specs_made and not move.specs_made:
                        move_vals['specs_made'] = picking.specs_made.id
                    if move_vals:
                        move.write(move_vals)
            else:
                # Outgoing and other types: fill move.made_country / move_line.made_country
                for move in picking.move_ids:
                    move_vals = {}
                    if picking.specs_made and not move.specs_made:
                        move_vals['specs_made'] = picking.specs_made.id
                    if picking.made_country and not move.made_country:
                        move_vals['made_country'] = picking.made_country.id
                    if move_vals:
                        move.write(move_vals)

            # Batch-update move lines instead of 1 write() per line
            lines = picking.move_line_ids
            if not lines:
                continue
            need_country = lines.filtered(lambda l: not l.made_country) if picking.made_country else self.env['stock.move.line']
            need_specs = lines.filtered(lambda l: not l.specs_made) if picking.specs_made else self.env['stock.move.line']
            both_lines = need_country & need_specs
            only_country = need_country - both_lines
            only_specs = need_specs - both_lines
            if both_lines:
                both_lines.write({
                    'made_country': picking.made_country.id,
                    'specs_made': picking.specs_made.id,
                })
            if only_country:
                only_country.write({'made_country': picking.made_country.id})
            if only_specs:
                only_specs.write({'specs_made': picking.specs_made.id})

    def _update_move_quantities_by_country_stock(self):
        """Update move (product line) quantities to available stock for Spec Made For + Made In.
        When both specs_made and made_country are set, cap each move's product_uom_qty to the
        available quantity in the source location matching those country fields.
        Also assign serial/lot and IMEI on move lines from matching quants.
        """
        for picking in self:
            for move, assign_qty in picking._get_country_stock_assign_quantities():
                if move.product_uom_qty != assign_qty:
                    move.write({'product_uom_qty': assign_qty})
            picking._assign_move_line_quants_by_country_fields(persist=True)

    def _assign_move_line_quants_by_country_fields(self, persist=True):
        """Assign lot/serial and IMEI on move lines from quants matching Spec Made For + Made In.
        Each line gets a distinct matching quant (no reuse). persist=True: write to DB; False: set in memory for onchange.
        First clears any line whose current quant does not match picking's Spec Made For/Made In, so validation passes.
        """
        self.ensure_one()
        if not self.specs_made or not self.made_country:
            return
        specs_made_id = self.specs_made.id
        made_country_id = self.made_country.id

        # First pass: clear quant/lot/IMEI on any line whose current quant doesn't match picking's country (so later write(quant_id=...) won't raise validation)
        for move_line in self.move_line_ids:
            if not move_line.product_id or not move_line.location_id:
                continue
            quant = move_line.quant_id if hasattr(move_line, 'quant_id') and move_line.quant_id else None
            if quant:
                if (quant.specs_made and quant.specs_made.id != specs_made_id) or (quant.made_country and quant.made_country.id != made_country_id):
                    clear_vals = {
                        'lot_id': False,
                        'lot_name': False,
                        'imei': False,
                        'imei2': False,
                        'quant_id': False,
                        'specs_made': specs_made_id,
                        'made_country': made_country_id,
                    }
                    if persist:
                        move_line.write(clear_vals)
                    else:
                        for k, v in clear_vals.items():
                            setattr(move_line, k, v)

        # Second pass: assign matching quants (each line gets a distinct quant)
        assigned_quant_ids = {}
        for move_line in self.move_line_ids:
            if not move_line.product_id or not move_line.location_id:
                continue
            key = (move_line.product_id.id, move_line.location_id.id)
            domain = [
                ('product_id', '=', move_line.product_id.id),
                ('location_id', '=', move_line.location_id.id),
                ('quantity', '>', 0),
                ('specs_made', '=', specs_made_id),
                ('made_country', '=', made_country_id),
            ]
            already_assigned = assigned_quant_ids.setdefault(key, set())
            if already_assigned:
                domain.append(('id', 'not in', list(already_assigned)))
            quant = self.env['stock.quant'].search(domain, limit=1)
            if not quant:
                # No matching quant: clear serial/IMEI so they match the selected location
                clear_vals = {
                    'lot_id': False,
                    'lot_name': False,
                    'imei': False,
                    'imei2': False,
                    'quant_id': False,
                    'specs_made': specs_made_id,
                    'made_country': made_country_id,
                }
                if persist:
                    move_line.write(clear_vals)
                else:
                    for k, v in clear_vals.items():
                        setattr(move_line, k, v)
                continue
            already_assigned.add(quant.id)
            update_vals = {
                'specs_made': specs_made_id,
                'made_country': made_country_id,
            }
            if quant.lot_id:
                update_vals['lot_id'] = quant.lot_id.id
                update_vals['lot_name'] = quant.lot_id.name
            if quant.imei:
                update_vals['imei'] = quant.imei
            if quant.imei2:
                update_vals['imei2'] = quant.imei2
            if quant.id:
                update_vals['quant_id'] = quant.id
            if persist:
                move_line.write(update_vals)
            else:
                for k, v in update_vals.items():
                    setattr(move_line, k, v)

    def _get_country_stock_assign_quantities(self):
        """Return list of (move, assign_qty) for this picking based on Spec Made For + Made In stock.
        assign_qty = min(move.product_uom_qty, available for that product/location).
        """
        self.ensure_one()
        if not self.specs_made or not self.made_country or self.picking_type_id.code != 'outgoing' or not self.move_ids:
            return []

        move_ids = self.move_ids
        product_ids = move_ids.mapped('product_id').ids
        location_ids = move_ids.mapped('location_id').ids
        if not product_ids or not location_ids:
            return []

        quants = self.env['stock.quant'].read_group(
            [
                ('product_id', 'in', product_ids),
                ('location_id', 'in', location_ids),
                ('specs_made', '=', self.specs_made.id),
                ('made_country', '=', self.made_country.id),
                ('quantity', '>', 0),
            ],
            ['product_id', 'location_id', 'quantity:sum'],
            ['product_id', 'location_id'],
            lazy=False,
        )
        available = {}
        for q in quants:
            pid = q.get('product_id')
            lid = q.get('location_id')
            if pid is None or lid is None:
                continue
            pid = pid[0] if isinstance(pid, tuple) else pid
            lid = lid[0] if isinstance(lid, tuple) else lid
            qty = q.get('quantity', 0) or 0
            available[(pid, lid)] = qty

        result = []
        for move in move_ids.sorted(key=lambda m: m.id):
            if not move.product_id or not move.location_id:
                continue
            key = (move.product_id.id, move.location_id.id)
            avail = available.get(key, 0.0)
            if avail <= 0:
                assign_qty = 0.0
            else:
                assign_qty = min(move.product_uom_qty, avail)
            available[key] = avail - assign_qty
            result.append((move, assign_qty))
        return result

    @api.onchange('specs_made', 'made_country')
    def _onchange_specs_made_made_country_update_quantities(self):
        """When Made In / Spec Made For changes on the picking header:
        - Outgoing: update reserved quantities and assign matching quants (existing behaviour).
        - Incoming: bulk-fill picking.made_country → move.made_in_country_id on every
          move line that has no country yet, so the user sets it once for all lines.
        """
        if self.picking_type_id.code == 'outgoing':
            if self.specs_made and self.made_country:
                for move, assign_qty in self._get_country_stock_assign_quantities():
                    move.product_uom_qty = assign_qty
                self._assign_move_line_quants_by_country_fields(persist=False)
        elif self.picking_type_id.code == 'incoming':
            # Bulk-fill in memory — persisted on save via write() → _propagate_country_fields_to_moves()
            for move in self.move_ids:
                if self.made_country and not move.made_in_country_id:
                    move.made_in_country_id = self.made_country
                if self.specs_made and not move.specs_made:
                    move.specs_made = self.specs_made

    def _message_subscribe(self, partner_ids=None, subtype_ids=None, customer_ids=None):
        """Serialize concurrent follower subscriptions on the same picking and guard against
        unique-constraint collisions when double-clicks or retries overlap.
        """
        if not self:
            return True
        if partner_ids:
            partner_ids = list(dict.fromkeys(partner_ids))
        real_ids = [pid for pid in self.ids if isinstance(pid, int)]
        if real_ids:
            self.env.cr.execute(
                "SELECT id FROM stock_picking WHERE id IN %s FOR NO KEY UPDATE",
                (tuple(sorted(real_ids)),),
            )
        try:
            with self.env.cr.savepoint():
                return super()._message_subscribe(
                    partner_ids=partner_ids,
                    subtype_ids=subtype_ids,
                    customer_ids=customer_ids,
                )
        except IntegrityError as e:
            if getattr(e, 'pgcode', None) == '23505':
                return super()._message_subscribe(
                    partner_ids=partner_ids,
                    subtype_ids=subtype_ids,
                    customer_ids=customer_ids,
                )
            raise

    def button_validate(self):
        """Override to lock pickings against concurrent validation, validate IMEI/serials in batch,
        and propagate country fields cleanly.
        """
        real_ids = [pid for pid in self.ids if isinstance(pid, int)]
        if real_ids:
            try:
                self.env.cr.execute(
                    "SELECT id FROM stock_picking WHERE id IN %s FOR UPDATE NOWAIT",
                    (tuple(sorted(real_ids)),),
                    log_exceptions=False,
                )
            except OperationalError as e:
                if getattr(e, 'pgcode', None) == '55P03':
                    raise UserError(_(
                        "This transfer is currently being validated by another process. "
                        "Please wait for it to complete."
                    ))
                raise

        active_pickings = self.filtered(lambda p: p.state not in ('done', 'cancel'))

        # Assign matching quants based on country fields and validate
        for picking in active_pickings:
            picking._assign_quants_by_country_fields()

        # Propagate fields to moves and move lines before validation
        active_pickings._propagate_country_fields_to_moves()

        packaging_category = self.env.ref('ks_product_master.product_category_type_packaging_material',
                                          raise_if_not_found=False)

        non_outgoing_pickings = active_pickings.filtered(lambda p: p.picking_type_id.code != 'outgoing')
        if non_outgoing_pickings:
            lines_to_validate = non_outgoing_pickings.mapped('move_line_ids')
            if packaging_category and lines_to_validate:
                lines_to_validate = lines_to_validate.filtered(
                    lambda l: l.sudo().product_id.categ_id != packaging_category
                )
            if lines_to_validate:
                lines_to_validate.sudo().validate_imei_and_serial_number()

        return super().button_validate()

    def _assign_quants_by_country_fields(self):
        """Assign quants to move lines based on specs_made and made_country fields"""
        self.ensure_one()
        
        if not self.specs_made or not self.made_country:
            return
        
        missing_quants = []
        
        for move_line in self.move_line_ids:
            if not move_line.product_id or not move_line.location_id:
                continue
            
            # Build domain to find matching quant - filter by product, specs_made, and made_country
            domain = [
                ('product_id', '=', move_line.product_id.id),
                ('location_id', '=', move_line.location_id.id),
                ('quantity', '>', 0),  # Only available quants
                ('specs_made', '=', self.specs_made.id),
                ('made_country', '=', self.made_country.id),
            ]
            
            # Check if existing serial number matches country fields
            if move_line.lot_id:
                domain_with_lot = domain + [('lot_id', '=', move_line.lot_id.id)]
                quant_with_lot = self.env['stock.quant'].search(domain_with_lot, limit=1)
                
                if not quant_with_lot:
                    # Existing serial doesn't match country fields - clear it
                    move_line.write({
                        'lot_id': False,
                        'lot_name': False,
                        'imei': False,
                        'imei2': False,
                        'quant_id': False,
                    })
            
            # Now find available quant matching country fields (regardless of previous serial)
            quant = self.env['stock.quant'].search(domain, limit=1)
            
            # if not quant:
            #     # No matching quant found
            #     missing_quants.append(
            #         _('Product: %s - No inventory found matching Spec Made For: %s and Made In: %s') %
            #         (move_line.product_id.display_name, self.specs_made.name, self.made_country.name)
            #     )
            #     continue
            
            # If quant found, update move line with new serial number and IMEI
            update_vals = {}
            if quant.lot_id:
                update_vals['lot_id'] = quant.lot_id.id
                update_vals['lot_name'] = quant.lot_id.name
            if quant.imei:
                update_vals['imei'] = quant.imei
            if quant.imei2:
                update_vals['imei2'] = quant.imei2
            if quant.id:
                update_vals['quant_id'] = quant.id
            # Also propagate country fields
            update_vals['specs_made'] = self.specs_made.id
            update_vals['made_country'] = self.made_country.id
            
            if update_vals:
                move_line.write(update_vals)
        
        # Raise validation error if any move lines don't have matching quants
        # if missing_quants:
        #     error_message = _('Cannot validate delivery order. The following products do not have matching inventory:\n\n%s') % '\n'.join(missing_quants)
        #     raise ValidationError(error_message)
