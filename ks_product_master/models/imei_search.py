from odoo import models, fields, api, tools


class StockPickingInherit(models.Model):
    _inherit = 'stock.picking'

    imei_search = fields.Char("IMEI Search", compute="_compute_imei_search", store=True, index=True, tracking=True)

    @api.depends('move_line_ids.imei', 'move_line_ids.imei2', 'move_line_ids.lot_id')
    def _compute_imei_search(self):
        all_lot_ids = list(dict.fromkeys(self.mapped('move_line_ids.lot_id').ids))
        quants_by_lot = {}
        if all_lot_ids:
            quants = self.env['stock.quant'].search([('lot_id', 'in', all_lot_ids)])
            for row in quants.read(['lot_id', 'imei', 'imei2'], load=None):
                lid = row['lot_id']
                if lid:
                    bucket = quants_by_lot.setdefault(lid, set())
                    if row['imei']:
                        bucket.add(row['imei'])
                    if row['imei2']:
                        bucket.add(row['imei2'])

        for picking in self:
            imeis = set()
            for ml in picking.move_line_ids:
                if ml.imei:
                    imeis.add(ml.imei)
                if ml.imei2:
                    imeis.add(ml.imei2)
                if ml.lot_id and ml.lot_id.id in quants_by_lot:
                    imeis.update(quants_by_lot[ml.lot_id.id])
            picking.imei_search = ','.join(imeis)


class StockQuantInherit(models.Model):
    _inherit = 'stock.quant'

    imei_search = fields.Char("IMEI Search", compute="_compute_imei_search", store=True, index=True, tracking=True)

    @api.depends('imei', 'imei2')
    def _compute_imei_search(self):
        for quant in self:
            if quant.imei and quant.imei2 and quant.imei != quant.imei2:
                quant.imei_search = f"{quant.imei},{quant.imei2}"
            else:
                quant.imei_search = quant.imei or quant.imei2 or ""


class StockLotImeiIndex(models.Model):
    _inherit = 'stock.lot'

    def init(self):
        super().init()
        # stock.lot.name only has a trigram GIN index in core Odoo; add a B-tree
        # index alongside it so exact '=' lookups during IMEI/lot imports stay fast.
        if not tools.index_exists(self._cr, 'stock_lot_name_btree_idx'):
            self._cr.execute(
                "CREATE INDEX stock_lot_name_btree_idx ON stock_lot (name)"
            )
