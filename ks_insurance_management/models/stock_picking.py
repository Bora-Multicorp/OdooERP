# -*- coding: utf-8 -*-

import logging

from markupsafe import Markup

from odoo import fields, models, _

_logger = logging.getLogger(__name__)


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _pre_action_done_hook(self):
        """Show confirmation pop-up before validating GRN if warehouse stock exceeds 50% of tolerance limit."""
        res = super()._pre_action_done_hook()
        if res is not True:
            return res
        if self.env.context.get('skip_insurance_grn_warning'):
            return True
        breaches = self._get_grn_threshold_breaches(include_incoming=True)
        if not breaches:
            return True
        return self._action_open_grn_threshold_warning_wizard(breaches)

    def _action_done(self):
        """Validate the picking first (delivery is never blocked), then notify the
        insurance team/followers if any related policy has reached its threshold."""
        res = super()._action_done()
        # Run inside try/except so that any error in the insurance check never rolls back
        # the completed delivery/receipt — notifications are informational only.
        try:
            self._trigger_insurance_tolerance_check()
        except Exception:
            _logger.exception(
                "Insurance tolerance check failed after validating picking(s) %s — "
                "delivery is unaffected.", self.ids
            )
        try:
            self._trigger_grn_threshold_notifications()
        except Exception:
            _logger.exception(
                "Insurance GRN threshold follower notification failed after validating picking(s) %s.",
                self.ids,
            )
        return res

    def _find_grn_fb_policies(self):
        """Return active Fire & Burglary policies covering this picking's warehouse with tolerance > 0."""
        self.ensure_one()
        warehouse = self.picking_type_id.warehouse_id
        if not warehouse:
            return self.env['insurance.policy']

        InsurancePolicy = self.env['insurance.policy'].sudo()
        if 'additional_warehouse_id' in InsurancePolicy._fields:
            individual_domain = [
                ('state', '=', 'active'),
                ('is_fire_burglary', '=', True),
                ('policy_type', '=', 'individual'),
                ('initial_sum_insured', '>', 0),
                ('tolerance_percent', '>', 0),
                '|',
                ('warehouse_id', '=', warehouse.id),
                ('additional_warehouse_id', '=', warehouse.id),
            ]
        else:
            individual_domain = [
                ('state', '=', 'active'),
                ('is_fire_burglary', '=', True),
                ('policy_type', '=', 'individual'),
                ('initial_sum_insured', '>', 0),
                ('tolerance_percent', '>', 0),
                ('warehouse_id', '=', warehouse.id),
            ]

        fb_individual = InsurancePolicy.search(individual_domain)
        fb_floater = InsurancePolicy.search([
            ('state', '=', 'active'),
            ('is_fire_burglary', '=', True),
            ('policy_type', '=', 'floater'),
            ('initial_sum_insured', '>', 0),
            ('tolerance_percent', '>', 0),
            ('floater_location_ids', 'in', [warehouse.id]),
        ])
        return fb_individual | fb_floater

    def _get_grn_incoming_stock_value(self, policy):
        """Return incoming GRN stock value (incl. purchase GST) in policy currency."""
        self.ensure_one()
        wh = self.picking_type_id.warehouse_id
        wh_company = (wh.company_id if wh else False) or self.company_id or policy.company_id
        wh_currency = wh_company.currency_id or policy.currency_id
        product_totals = {}

        for move in self.move_ids.sudo().filtered(lambda m: m.state not in ('done', 'cancel')):
            product = move.product_id
            if not product or not product.is_storable:
                continue
            qty = move.quantity
            if not qty or qty <= 0:
                continue
            if move.product_uom and product.uom_id and move.product_uom != product.uom_id:
                qty = move.product_uom._compute_quantity(qty, product.uom_id)

            unit_price = 0.0
            try:
                price_res = move.with_company(wh_company)._get_price_unit()
                if isinstance(price_res, dict):
                    non_zero = [v for v in price_res.values() if v]
                    unit_price = non_zero[0] if non_zero else 0.0
                elif price_res:
                    unit_price = float(price_res)
            except Exception:
                unit_price = 0.0

            if not unit_price:
                unit_price = move.price_unit or product.with_company(wh_company).standard_price or 0.0

            base_value = qty * unit_price
            if base_value > 0:
                product_totals[product] = product_totals.get(product, 0.0) + base_value

        total_value = 0.0
        for product, base_value in product_totals.items():
            total_value += policy._apply_grn_purchase_gst(product, base_value, wh_company, wh_currency)

        if policy.currency_id and wh_currency and wh_currency != policy.currency_id:
            total_value = wh_currency._convert(
                total_value,
                policy.currency_id,
                policy.company_id,
                fields.Date.context_today(policy),
            )
        return total_value

    def _get_grn_threshold_breaches(self, include_incoming=True):
        """Evaluate GRN incoming pickings against active F&B policies (50% of tolerance limit)."""
        incoming_pickings = self.filtered(
            lambda p: p.picking_type_id.code == 'incoming' and p.picking_type_id.warehouse_id
        )
        if not incoming_pickings:
            return []

        breaches = []
        policy_incoming_totals = {}
        policy_pickings = {}
        policy_cache = {}

        for picking in incoming_pickings:
            policies = picking._find_grn_fb_policies()
            for policy in policies:
                policy_cache[policy.id] = policy
                policy_pickings.setdefault(policy.id, self.env['stock.picking'])
                policy_pickings[policy.id] |= picking
                if include_incoming:
                    inc_val = picking._get_grn_incoming_stock_value(policy)
                    policy_incoming_totals[policy.id] = (
                        policy_incoming_totals.get(policy.id, 0.0) + inc_val
                    )

        for policy_id, policy in policy_cache.items():
            threshold = policy._get_grn_threshold_limit()
            if threshold <= 0:
                continue
            current_value = policy._get_grn_warehouse_stock_value()
            incoming_value = policy_incoming_totals.get(policy_id, 0.0)
            projected_value = current_value + incoming_value
            if projected_value > threshold:
                breaches.append({
                    'pickings': policy_pickings[policy_id],
                    'policy': policy,
                    'current_value': current_value,
                    'incoming_value': incoming_value,
                    'projected_value': projected_value,
                    'threshold': threshold,
                })

        return breaches

    def _action_open_grn_threshold_warning_wizard(self, breaches):
        """Build summary message and return the GRN threshold confirmation wizard."""
        rows = []
        for b in breaches:
            policy = b['policy']
            sym = policy.currency_id.symbol or '\u20b9'
            grn_names = ', '.join(p.name or '' for p in b['pickings'])
            wh_names = ', '.join(
                wh.name for wh in b['pickings'].mapped('picking_type_id.warehouse_id') if wh.name
            )
            rows.append(
                Markup(
                    "<tr>"
                    "<td>%(grn)s</td>"
                    "<td>%(wh)s</td>"
                    "<td>%(pol)s</td>"
                    "<td class='text-end'>%(sym)s%(cur)s</td>"
                    "<td class='text-end'>%(sym)s%(inc)s</td>"
                    "<td class='text-end fw-bold text-danger'>%(sym)s%(proj)s</td>"
                    "<td class='text-end'>%(sym)s%(thr)s</td>"
                    "</tr>"
                ) % {
                    'grn': grn_names,
                    'wh': wh_names,
                    'pol': policy.policy_number or '',
                    'sym': sym,
                    'cur': f"{b['current_value']:,.2f}",
                    'inc': f"{b['incoming_value']:,.2f}",
                    'proj': f"{b['projected_value']:,.2f}",
                    'thr': f"{b['threshold']:,.2f}",
                }
            )

        warning_html = Markup(
            "<table class='table table-sm table-bordered mb-0'>"
            "<thead><tr>"
            "<th>GRN</th>"
            "<th>Warehouse</th>"
            "<th>Policy</th>"
            "<th class='text-end'>Current Stock</th>"
            "<th class='text-end'>GRN Value</th>"
            "<th class='text-end'>Projected Stock</th>"
            "<th class='text-end'>Threshold (50%% Tol.)</th>"
            "</tr></thead>"
            "<tbody>%s</tbody>"
            "</table>"
        ) % Markup('').join(rows)

        wizard = self.env['insurance.grn.threshold.wizard'].create({
            'picking_ids': [(6, 0, self.ids)],
            'warning_message': warning_html,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Insurance Stock Threshold Warning'),
            'res_model': 'insurance.grn.threshold.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
            'context': dict(self.env.context),
        }

    def _trigger_grn_threshold_notifications(self):
        """Notify all followers of matching F&B policies after GRN validation if stock > 50% tolerance."""
        done_incoming = self.filtered(
            lambda p: p.picking_type_id.code == 'incoming' and p.state == 'done'
        )
        if not done_incoming:
            return
        breaches = done_incoming._get_grn_threshold_breaches(include_incoming=False)
        for b in breaches:
            policy = b['policy']
            for picking in b['pickings']:
                policy._send_grn_threshold_alert(
                    picking=picking,
                    stock_value=b['projected_value'],
                    threshold_amount=b['threshold'],
                )

    def _trigger_insurance_tolerance_check(self):
        """Find and evaluate tolerance for every active insurance policy whose covered
        warehouse was involved in the validated pickings.

        - Marine policies: triggered by outgoing deliveries from the covered warehouse.
        - Fire & Burglary policies: triggered by any picking (incoming or outgoing) because
          both receipts and deliveries change the inventory level and therefore the balance.
        """
        warehouse_ids = self.mapped('picking_type_id.warehouse_id').ids
        if not warehouse_ids:
            return

        InsurancePolicy = self.env['insurance.policy']

        # ── Marine: only outgoing pickings from the covered warehouse matter ────────────
        outgoing_warehouse_ids = self.filtered(
            lambda p: p.picking_type_code == 'outgoing'
        ).mapped('picking_type_id.warehouse_id').ids

        if outgoing_warehouse_ids:
            marine_policies = InsurancePolicy.search([
                ('state', '=', 'active'),
                ('is_marine', '=', True),
                ('warehouse_id', 'in', outgoing_warehouse_ids),
                ('tolerance_percent', '>', 0),
            ])
            marine_policies.action_check_tolerance()

        # ── Fire & Burglary: any picking at the covered warehouse changes inventory ────
        # Individual policies: warehouse_id must match one of the picking warehouses.
        # Floater policies: at least one covered location must match.
        fb_individual = InsurancePolicy.search([
            ('state', '=', 'active'),
            ('is_fire_burglary', '=', True),
            ('policy_type', '=', 'individual'),
            ('warehouse_id', 'in', warehouse_ids),
            ('tolerance_percent', '>', 0),
        ])
        fb_floater = InsurancePolicy.search([
            ('state', '=', 'active'),
            ('is_fire_burglary', '=', True),
            ('policy_type', '=', 'floater'),
            ('floater_location_ids', 'in', warehouse_ids),
            ('tolerance_percent', '>', 0),
        ])
        (fb_individual | fb_floater).action_check_tolerance()
