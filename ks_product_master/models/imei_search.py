from odoo import models, fields, api, tools
from odoo.tools import sql


def _drop_stale_btree_index(cr, indexname, tablename):
    """Drop an existing B-tree index so it can be replaced by a trigram GIN index."""
    cr.execute("""
        SELECT am.amname
          FROM pg_index ix
          JOIN pg_class idx ON idx.oid = ix.indexrelid
          JOIN pg_class tbl ON tbl.oid = ix.indrelid
          JOIN pg_am am ON am.oid = idx.relam
         WHERE idx.relname = %s
           AND tbl.relname = %s
           AND pg_table_is_visible(tbl.oid)
    """, [indexname, tablename])
    row = cr.fetchone()
    if row and row[0] == 'btree':
        sql.drop_index(cr, indexname, tablename)


class StockPickingInherit(models.Model):
    _inherit = 'stock.picking'

    # Use trigram (GIN) instead of B-tree: a picking can hold hundreds of IMEIs,
    # exceeding PostgreSQL's 2704-byte B-tree entry limit and failing ILIKE searches.
    imei_search = fields.Char("IMEI Search", compute="_compute_imei_search", store=True, index='trigram')

    def init(self):
        super().init()
        _drop_stale_btree_index(self._cr, 'stock_picking__imei_search_index', self._table)

    @api.depends('move_line_ids.imei', 'move_line_ids.imei2', 'move_line_ids.lot_id')
    def _compute_imei_search(self):
        # Only look up quants for lot_ids on lines that do not already carry imei/imei2
        missing_lot_ids = list(dict.fromkeys(
            ml.lot_id.id
            for ml in self.mapped('move_line_ids')
            if ml.lot_id and not ml.imei and not ml.imei2
        ))
        quants_by_lot = {}
        if missing_lot_ids:
            chunk_size = 1000
            for i in range(0, len(missing_lot_ids), chunk_size):
                quants = self.env['stock.quant'].search([('lot_id', 'in', missing_lot_ids[i:i + chunk_size])])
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
                if not ml.imei and not ml.imei2 and ml.lot_id and ml.lot_id.id in quants_by_lot:
                    imeis.update(quants_by_lot[ml.lot_id.id])
            picking.imei_search = ','.join(sorted(imeis))


class StockQuantInherit(models.Model):
    _inherit = 'stock.quant'

    imei_search = fields.Char("IMEI Search", compute="_compute_imei_search", store=True, index='trigram')

    def init(self):
        super().init()
        _drop_stale_btree_index(self._cr, 'stock_quant__imei_search_index', self._table)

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
