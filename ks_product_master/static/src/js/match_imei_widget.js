/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { x2ManyCommands } from "@web/core/orm_service";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { Component, useState } from "@odoo/owl";

export class MatchImeiNum extends Component {
    static template = "ks_product_master.MatchImeiNum";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.state = useState({ matching: false });
    }

    async onMatchImei() {
        if (this.state.matching) {
            return;
        }
        const moveRecord = this.props.record;
        const lines = moveRecord.data.move_line_ids;
        if (!lines) {
            return;
        }

        this.state.matching = true;
        try {
            // Commit any currently focused IMEI cell before reading line values
            await moveRecord.model._askChanges(false);
            await lines.leaveEditMode({ canAbandon: false });

            const currentIds = lines.currentIds || [];
            const linesPayload = currentIds.map((id) => {
                const rec = lines._cache[id];
                if (rec) {
                    return {
                        id: rec.resId || false,
                        virtual_id: rec._virtualId || false,
                        cache_key: id,
                        imei: (rec.data.imei || "").trim(),
                        quantity: rec.data.quantity || 0,
                    };
                }
                return {
                    id: typeof id === "number" ? id : false,
                    virtual_id: typeof id === "string" ? id : false,
                    cache_key: id,
                    from_db: true,
                };
            });

            const moveInfo = {
                product_id: moveRecord.data.product_id?.[0] || false,
                location_id: moveRecord.data.location_id?.[0] || false,
                company_id: moveRecord.data.company_id?.[0] || false,
                picking_id: moveRecord.data.picking_id?.[0] || false,
                picking_code: moveRecord.data.picking_code || false,
                state: moveRecord.data.state || false,
            };

            const result = await this.orm.call(
                "stock.move",
                "action_match_imei_lines",
                [moveRecord.resId || false, linesPayload, moveInfo],
                { context: moveRecord.context || {} }
            );

            const matchedLines = result?.matched_lines || [];
            if (!matchedLines.length) {
                return;
            }

            await lines.model.mutex.exec(async () => {
                const updateCommands = matchedLines.map((item) => [
                    x2ManyCommands.UPDATE,
                    item.cache_key,
                    item.values,
                ]);
                await lines._applyCommands(updateCommands);
                for (const item of matchedLines) {
                    const rec = lines._cache[item.cache_key];
                    if (rec) {
                        rec.dirty = true;
                    }
                }
                if (lines.editedRecord) {
                    await lines.editedRecord._switchMode("readonly");
                }
                moveRecord.dirty = true;
                await lines._onUpdate();
            });

            this.notification.add(
                _t("Matched %s IMEI line(s) successfully.", result.matched_count || matchedLines.length),
                { type: "success" }
            );
        } finally {
            this.state.matching = false;
        }
    }
}

registry.category("view_widgets").add("match_imei_num", {
    component: MatchImeiNum,
});
