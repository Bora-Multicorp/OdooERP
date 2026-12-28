from collections import defaultdict
from datetime import date
from dateutil.relativedelta import relativedelta
from odoo.exceptions import ValidationError

from odoo import models, fields, api, _


# For
# 1. Inventory aadjustment

class StockQuantInherit(models.Model):
    _inherit = 'stock.quant'

    imei = fields.Char(string='IMEI 1', tracking=True, index=True)
    imei2 = fields.Char(string='IMEI 2', tracking=True, index=True)
    is_imei_readonly = fields.Boolean(string="IMEI Readonly", compute="_compute_is_imei_readonly")
    active_months = fields.Char(string="Activated Months", compute="_compute_active_months", store=True)
    activation_date = fields.Date(string="Activation Date", help="Mobile phone activation date.", tracking=True)
    activation_status = fields.Boolean(string='Active', help="Indicates if the mobile phone is activated or not.",
                                       tracking=True)
    origin_source = ''

    specs_made = fields.Many2one(
        'res.country',
        string='Spec Made For',
        help='Specification made for a specific country.',
        tracking=True,
    )

    made_country = fields.Many2one(
        'res.country',
        string='Made In',
        help='Country where the product is manufactured',
        tracking=True,
    )

    @api.depends_context('uid')
    def _compute_is_imei_readonly(self):
        is_sales_admin = self.env.user.has_group('sales_team.group_sale_manager')
        for rec in self:
            rec.is_imei_readonly = bool(rec.id) and not is_sales_admin


    @api.model
    def _get_inventory_fields_create(self):
        """Extend the list of fields available in inventory_mode creation."""
        # Call super to get base list and append your custom fields
        return super()._get_inventory_fields_create() + ['imei', 'imei2', 'activation_status', 'activation_date',
                                                         'active_months', 'specs_made', 'made_country']

    @api.depends('activation_date')
    def _compute_active_months(self):
        """To compute active month"""
        for rec in self:
            if rec.activation_date:
                rec.activation_status = True
                today = date.today()

                if today < rec.activation_date:
                    rec.active_months = "0"
                else:
                    delta = relativedelta(today, rec.activation_date)
                    active_months = delta.years * 12 + delta.months
                    rec.active_months = str(active_months)
            else:
                rec.activation_status = False
                rec.active_months = False  # or "" to keep it blank

    def _gather(self, product_id, location_id, lot_id=None, package_id=None, owner_id=None, strict=False, qty=0):
        """Override to filter quants based on specs_made and made_country from context"""
        quants = super()._gather(product_id, location_id, lot_id=lot_id, package_id=package_id, owner_id=owner_id, strict=strict, qty=qty)
        
        # Filter quants based on specs_made and made_country from context (set by stock.move)
        specs_made_id = self.env.context.get('filter_specs_made')
        made_country_id = self.env.context.get('filter_made_country')
        
        if specs_made_id or made_country_id:
            filtered_quants = self.env['stock.quant']
            for quant in quants:
                # If specs_made is specified, quant must have matching specs_made
                if specs_made_id:
                    if not quant.specs_made or quant.specs_made.id != specs_made_id:
                        continue
                # If made_country is specified, quant must have matching made_country
                if made_country_id:
                    if not quant.made_country or quant.made_country.id != made_country_id:
                        continue
                filtered_quants |= quant
            return filtered_quants
        
        return quants

    def _get_inventory_move_values(self, qty, location_id, location_dest_id, package_id=False, package_dest_id=False):
        """Override to include specs_made and made_country in inventory adjustment moves"""
        res = super()._get_inventory_move_values(qty, location_id, location_dest_id, package_id, package_dest_id)
        # Add country fields to move
        if self.specs_made:
            res['specs_made'] = self.specs_made.id
        if self.made_country:
            res['made_country'] = self.made_country.id
        # Add country fields to move line
        if res.get('move_line_ids') and len(res['move_line_ids']) > 0:
            move_line_vals = res['move_line_ids'][0][2]
            if self.specs_made:
                move_line_vals['specs_made'] = self.specs_made.id
            if self.made_country:
                move_line_vals['made_country'] = self.made_country.id
        return res

    @api.model_create_multi
    def create(self, vals_list):
        """Propagate IMEI and country fields from move lines in a single batched lookup."""
        lot_ids = list(dict.fromkeys(vals['lot_id'] for vals in vals_list if vals.get('lot_id')))
        is_inventory_mode = bool(self.env.context.get('inventory_mode'))
        has_inventory_qty = any(
            'inventory_quantity' in vals or 'inventory_quantity_auto_apply' in vals
            for vals in vals_list
        )
        # Reuse the batch lookup across standard stock.quant.create()'s per-record
        # recursive self.sudo().create(vals) calls during inventory_mode import/creation.
        cached_ml = (
            self.env.context.get('_quant_ml_cache')
            if (not has_inventory_qty and '_quant_ml_cache' in self.env.context)
            else None
        )
        ml_by_lot = dict(cached_ml) if cached_ml is not None else {}

        if lot_ids:
            missing_lot_ids = [lid for lid in lot_ids if lid not in ml_by_lot]
            if missing_lot_ids:
                move_lines = self.env['stock.move.line'].search([
                    ('lot_id', 'in', missing_lot_ids),
                ])
                for row in move_lines.read(
                    ['lot_id', 'imei', 'imei2', 'specs_made', 'made_country'],
                    load=None,
                ):
                    lid = row['lot_id']
                    if lid and lid not in ml_by_lot:
                        ml_by_lot[lid] = row
                for lid in missing_lot_ids:
                    ml_by_lot.setdefault(lid, False)

            for vals in vals_list:
                lot_id = vals.get('lot_id')
                move_data = ml_by_lot.get(lot_id) if lot_id else False
                if move_data:
                    vals['imei'] = move_data['imei'] or ''
                    vals['imei2'] = move_data['imei2'] or ''
                    # Propagate country fields from move line if available
                    if move_data['specs_made']:
                        vals['specs_made'] = move_data['specs_made']
                    if move_data['made_country']:
                        vals['made_country'] = move_data['made_country']

        # Update mutable context cache if provided by _action_done()
        if cached_ml is not None:
            for lid in lot_ids:
                if lid in ml_by_lot and lid not in cached_ml:
                    cached_ml[lid] = ml_by_lot[lid]

        target = (
            self.with_context(_quant_ml_cache=ml_by_lot)
            if (is_inventory_mode and has_inventory_qty and ml_by_lot)
            else self
        )
        return super(StockQuantInherit, target).create(vals_list)

    def write(self, vals):
        if 'imei' in vals or 'imei2' in vals:
            if not (self.env.is_admin() or self.env.user.has_group('sales_team.group_sale_manager')):
                raise ValidationError(_('Only Sales Administrators can edit IMEI numbers on saved records.'))
        res = super(StockQuantInherit, self).write(vals)
        # Only validate on user inventory adjustments/tracking edits, not internal
        # writes such as _clean_reservations() updating reserved_quantity/in_date.
        inventory_validation_fields = (
            'inventory_quantity',
            'inventory_quantity_auto_apply',
            'lot_id',
            'imei',
            'imei2',
        )
        if self.env.context.get('inventory_mode') and any(field in vals for field in inventory_validation_fields):
            self._check_all_validations()
        return res

    def _find_conflicting_imei_quants(self, pending_checks):
        """Return first (record, imei) in pending_checks that duplicates active internal stock."""
        if not pending_checks:
            return None

        imeis = list(dict.fromkeys(imei for _, imei in pending_checks if imei))
        if not imeis:
            return None

        company_ids = {rec.company_id.id or False for rec, _ in pending_checks}
        real_company_ids = [cid for cid in company_ids if cid]
        has_false_company = False in company_ids
        if real_company_ids and has_false_company:
            company_domain = ['|', ('company_id', 'in', real_company_ids), ('company_id', '=', False)]
        elif real_company_ids:
            company_domain = [('company_id', 'in', real_company_ids)]
        else:
            company_domain = [('company_id', '=', False)]

        base_domain = company_domain + [
            ('quantity', '>', 0),
            ('location_id.usage', '=', 'internal'),
        ]

        Quant = self.env['stock.quant']
        matched_quants = Quant.browse()
        chunk_size = 1000
        for i in range(0, len(imeis), chunk_size):
            chunk = imeis[i:i + chunk_size]
            # Split into two single-column IN searches so PostgreSQL uses the
            # B-tree index on each column cleanly without an OR scan.
            matched_quants |= Quant.search(base_domain + [('imei', 'in', chunk)])
            matched_quants |= Quant.search(base_domain + [('imei2', 'in', chunk)])

        if not matched_quants:
            return None

        rows = matched_quants.read(['company_id', 'imei', 'imei2', 'lot_id'], load=None)
        lot_ids = list({row['lot_id'] for row in rows if row['lot_id']})
        lot_name_by_id = {}
        if lot_ids:
            for lot_row in self.env['stock.lot'].sudo().browse(lot_ids).read(['name'], load=None):
                lot_name_by_id[lot_row['id']] = lot_row['name']

        by_company_imei = defaultdict(list)
        for row in rows:
            cid = row['company_id'] or False
            q_lot_id = row['lot_id'] or False
            q_lot_name = lot_name_by_id.get(q_lot_id) if q_lot_id else False
            entry = (row['id'], q_lot_id, q_lot_name)
            if row['imei']:
                by_company_imei[(cid, row['imei'])].append(entry)
            if row['imei2'] and row['imei2'] != row['imei']:
                by_company_imei[(cid, row['imei2'])].append(entry)

        for record, imei_val in pending_checks:
            cid = record.company_id.id or False
            candidates = by_company_imei.get((cid, imei_val))
            if not candidates:
                continue
            rec_id = record.id
            rec_lot_id = record.lot_id.id if record.lot_id else False
            rec_lot_name = record.lot_id.name if record.lot_id and record.lot_id.name else False
            for q_id, q_lot_id, q_lot_name in candidates:
                if q_id == rec_id:
                    continue
                if rec_lot_id and q_lot_id == rec_lot_id:
                    continue
                if rec_lot_name and q_lot_name == rec_lot_name:
                    continue
                return record, imei_val
        return None

    def _check_all_validations(self):
        if len(self) > 1:
            self.fetch([
                'location_id', 'inventory_quantity_set', 'inventory_quantity',
                'quantity', 'product_id', 'lot_id', 'imei', 'imei2', 'company_id',
            ])

        pending_checks = []
        for record in self:
            if record.location_id.usage not in ('internal', 'transit'):
                continue

            # If writing off or zeroing out stock in inventory adjustment, do not block
            if getattr(record, 'inventory_quantity_set', False) and record.inventory_quantity <= 0:
                continue
            if record.quantity <= 0 and not getattr(record, 'inventory_quantity_set', False):
                continue

            tmpl = record.product_id.product_tmpl_id
            is_mobile = tmpl.is_mobile_category_selected
            is_dual_sim = tmpl.is_dual_sim
            tracking = tmpl.tracking

            if tracking != 'none' and not record.lot_id.id:
                raise ValidationError(_('Please enter serial number.'))

            if not is_mobile:
                continue

            # Ensure IMEIs are not empty
            if is_dual_sim:
                if not record.imei or not record.imei2:
                    raise ValidationError(_('Please enter both IMEI numbers.'))
            else:
                if not record.imei:
                    raise ValidationError(_('Please enter IMEI number.'))

            # Validate IMEI format (15 digit number)
            if is_dual_sim:
                if not record.imei.isdigit() or len(record.imei) != 15 or not record.imei2.isdigit() or len(
                        record.imei2) != 15:
                    raise ValidationError(_('IMEI number must be a 15-digit number.'))
            else:
                if not record.imei.isdigit() or len(record.imei) != 15:
                    raise ValidationError(_('IMEI number must be a 15-digit number.'))

            if is_dual_sim:
                # check if brand is samsung or oneplus, as these two brands have imei1 and imei2 field's same value
                brand_record = tmpl.brand_id
                brand_name = brand_record.name if brand_record else ''
                is_brand_samsung_or_oneplus = bool(
                    brand_name and brand_name.lower() in ('samsung', 'oneplus')
                )

                if not is_brand_samsung_or_oneplus:
                    if record.imei == record.imei2:
                        raise ValidationError(
                            f"Both IMEI numbers must be different for product '{tmpl.name}'")

                pending_checks.append((record, record.imei))
                pending_checks.append((record, record.imei2))
            else:
                pending_checks.append((record, record.imei))

        conflict = self._find_conflicting_imei_quants(pending_checks)
        if conflict:
            _rec, imei_val = conflict
            raise ValidationError(
                _('IMEI number must be unique, the IMEI number(%s) is already used in another stock item.' % imei_val))
