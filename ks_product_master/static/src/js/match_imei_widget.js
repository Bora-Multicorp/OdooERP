/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { Dialog } from "@web/core/dialog/dialog";
import { x2ManyCommands } from "@web/core/orm_service";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { Component, onMounted, useRef, useState } from "@odoo/owl";

export class MatchImeiDialog extends Component {
    static template = "ks_product_master.MatchImeiDialog";
    static components = { Dialog };
    static props = {
        rows: { type: Array },
        countries: { type: Array },
        onConfirm: { type: Function },
        close: { type: Function },
    };

    setup() {
        this.title = _t("Match IMEI Num");
        this.notification = useService("notification");
        this.tableRef = useRef("tableContainer");
        this.matchBtnRef = useRef("matchBtn");
        this.state = useState({
            matchImei1: true,
            matchImei2: false,
            matchMadeIn: false,
            matching: false,
            rows: this.props.rows.map((r) => ({ ...r })),
        });

        onMounted(() => {
            const firstInput = this.tableRef.el?.querySelector("tbody input");
            if (firstInput) {
                firstInput.focus();
                firstInput.select?.();
            }
        });
    }

    onCellKeydown(ev) {
        if (ev.key === "Enter" || (ev.key === "Tab" && !ev.shiftKey)) {
            ev.preventDefault();
            ev.stopPropagation();
            const col = ev.target.dataset.col;
            const idx = Number(ev.target.dataset.rowIdx);
            const nextInput = this.tableRef.el?.querySelector(
                `input[data-col="${col}"][data-row-idx="${idx + 1}"]`
            );
            if (nextInput) {
                nextInput.focus();
                nextInput.select?.();
            } else {
                this.matchBtnRef.el?.focus();
            }
        }
    }

    async onConfirm() {
        if (this.state.matching) {
            return;
        }
        const matchImei1 = Boolean(this.state.matchImei1);
        const matchImei2 = Boolean(this.state.matchImei2);
        const matchMadeIn = Boolean(this.state.matchMadeIn);

        if (!matchImei1 && !matchImei2) {
            this.notification.add(
                _t("Please select at least one option: IMEI 1 or IMEI 2."),
                { type: "warning" }
            );
            return;
        }

        this.state.matching = true;
        try {
            const ok = await this.props.onConfirm({
                rows: this.state.rows,
                matchImei1,
                matchImei2,
                matchMadeIn,
            });
            if (ok) {
                this.props.close();
            }
        } finally {
            this.state.matching = false;
        }
    }
}

export class MatchImeiNum extends Component {
    static template = "ks_product_master.MatchImeiNum";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.notification = useService("notification");
        this.state = useState({ matching: false });
        this._countriesCache = null;
    }

    async _getCountries() {
        if (!this._countriesCache) {
            this._countriesCache = await this.orm.searchRead(
                "res.country",
                [],
                ["id", "name"],
                { order: "name asc" }
            );
        }
        return this._countriesCache;
    }

    async openMatchDialog() {
        if (this.state.matching) {
            return;
        }
        const moveRecord = this.props.record;
        const lines = moveRecord.data.move_line_ids;
        if (!lines) {
            return;
        }

        await moveRecord.model._askChanges(false);
        await lines.leaveEditMode({ canAbandon: false });

        const currentIds = lines.currentIds || [];
        if (!currentIds.length) {
            this.notification.add(
                _t("No move lines found. Please add move lines first."),
                { type: "warning" }
            );
            return;
        }

        const offPageIds = currentIds.filter(
            (id) => typeof id === "number" && !lines._cache[id]
        );
        const offPageById = {};
        if (offPageIds.length) {
            const dbRows = await this.orm.read(
                "stock.move.line",
                offPageIds,
                ["imei", "imei2", "made_in_country_id", "quantity"]
            );
            for (const r of dbRows) {
                offPageById[r.id] = r;
            }
        }

        const rows = currentIds.map((id) => {
            const rec = lines._cache[id];
            if (rec) {
                return {
                    cacheKey: id,
                    id: rec.resId || false,
                    virtualId: rec._virtualId || false,
                    imei: (rec.data.imei || "").trim(),
                    imei2: (rec.data.imei2 || "").trim(),
                    madeIn: rec.data.made_in_country_id?.[1] || "",
                    madeInCountryId: rec.data.made_in_country_id?.[0] || false,
                    quantity: rec.data.quantity || 1.0,
                };
            }
            const dbRow = offPageById[id] || {};
            return {
                cacheKey: id,
                id,
                virtualId: false,
                imei: (dbRow.imei || "").trim(),
                imei2: (dbRow.imei2 || "").trim(),
                madeIn: dbRow.made_in_country_id?.[1] || "",
                madeInCountryId: dbRow.made_in_country_id?.[0] || false,
                quantity: dbRow.quantity || 1.0,
            };
        });

        const countries = await this._getCountries();

        this.dialog.add(MatchImeiDialog, {
            rows,
            countries,
            onConfirm: (params) => this._executeMatch(params),
        });
    }

    async _executeMatch({ rows, matchImei1, matchImei2, matchMadeIn }) {
        if (this.state.matching) {
            return false;
        }
        const moveRecord = this.props.record;
        const lines = moveRecord.data.move_line_ids;
        if (!lines) {
            return false;
        }

        this.state.matching = true;
        try {
            const linesPayload = rows.map((row) => ({
                id: row.id || false,
                virtual_id: row.virtualId || false,
                cache_key: row.cacheKey,
                imei: (row.imei || "").trim(),
                imei2: (row.imei2 || "").trim(),
                made_in: (row.madeIn || "").trim(),
                made_in_country_id: row.madeInCountryId || false,
                quantity: row.quantity || 0,
            }));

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
                [
                    moveRecord.resId || false,
                    linesPayload,
                    moveInfo,
                    {
                        match_imei1: matchImei1,
                        match_imei2: matchImei2,
                        match_made_in: matchMadeIn,
                    },
                ],
                { context: moveRecord.context || {} }
            );

            const matchedLines = result?.matched_lines || [];
            if (!matchedLines.length) {
                return false;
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
            return true;
        } finally {
            this.state.matching = false;
        }
    }
}

registry.category("view_widgets").add("match_imei_num", {
    component: MatchImeiNum,
});
